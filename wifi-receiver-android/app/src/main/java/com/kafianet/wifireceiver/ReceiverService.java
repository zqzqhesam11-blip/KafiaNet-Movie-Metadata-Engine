package com.kafianet.wifireceiver;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.SharedPreferences;
import android.media.MediaScannerConnection;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.Environment;
import android.os.PowerManager;
import android.os.SystemClock;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.DatagramPacket;
import java.net.DatagramSocket;
import java.net.SocketTimeoutException;
import java.net.NetworkInterface;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.util.Enumeration;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class ReceiverService extends Service {
    public static final String ACTION_CONTROL_START = "com.kafianet.wifireceiver.CONTROL_START";
    public static final String ACTION_START = "com.kafianet.wifireceiver.START";
    public static final String ACTION_STOP = "com.kafianet.wifireceiver.STOP";
    public static final String ACTION_SERVICE_STOP = "com.kafianet.wifireceiver.SERVICE_STOP";
    public static final String ACTION_STATE = "com.kafianet.wifireceiver.STATE";
    public static final String ACTION_FILE_RECEIVED = "com.kafianet.wifireceiver.FILE_RECEIVED";
    public static final String ACTION_TRANSFER_PROGRESS = "com.kafianet.wifireceiver.TRANSFER_PROGRESS";
    public static final String ACTION_TRANSFER_FINISHED = "com.kafianet.wifireceiver.TRANSFER_FINISHED";
    public static final String PREFS = "cnph_wifi_receiver";
    public static final int PORT = 43861;
    public static final int CONTROL_PORT = 43860;
    private static final String CONTROL_SERVICE_TYPE = "_cnphwake._udp.";
    private static final long DESKTOP_LEASE_MS = 30000L;

    private static final String CHANNEL_ID = "cnph_wifi_receiver";
    private static final int NOTIFICATION_ID = 43861;
    private static final long MAX_UPLOAD_BYTES = 200L * 1024L * 1024L * 1024L;

    private final ExecutorService clients = Executors.newFixedThreadPool(3);
    private volatile boolean running;
    private volatile boolean controlRunning;
    private volatile boolean stopWhenIdle;
    private volatile boolean foregroundActive;
    private volatile boolean fallbackNotificationActive;
    private volatile boolean serviceStopping;
    private volatile Thread receiverWorker;
    private int activeHttpClients;
    private volatile ServerSocket serverSocket;
    private volatile DatagramSocket controlSocket;
    private volatile Thread controlWorker;
    private volatile long lastDesktopHeartbeatMs;
    private volatile NsdManager nsdManager;
    private volatile NsdManager.RegistrationListener registrationListener;
    private volatile NsdManager.RegistrationListener controlRegistrationListener;
    private volatile boolean nsdRegistered;
    private volatile boolean controlNsdRegistered;
    private final Object transferLock = new Object();
    private final Map<String, TransferProgress> activeTransfers = new HashMap<>();
    private PowerManager.WakeLock transferWakeLock;

    private static final class TransferProgress {
        String id;
        String name;
        String folder;
        String subfolder;
        long totalBytes;
        long completedBytes;
        long receivedBytes;
        int fileIndex;
        int fileCount;
        long lastBroadcastMs;
    }

    private interface UploadProgressListener {
        void onProgress(long receivedBytes);
    }

    @Override
    public void onCreate() {
        super.onCreate();
        createNotificationChannel();
        resetStaleTransferState();
        removeTransferNotification();
        updateState(false, "في انتظار تشغيل CN PlayHub", "");
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? ACTION_CONTROL_START : intent.getAction();

        if (ACTION_SERVICE_STOP.equals(action)) {
            shutdownService();
            return START_NOT_STICKY;
        }
        if (ACTION_STOP.equals(action)) {
            requestStopReceiverWhenIdle();
            return START_NOT_STICKY;
        }

        if (serviceStopping) return START_NOT_STICKY;
        startControlListener();
        if (ACTION_START.equals(action)) {
            // Backward compatibility for explicit/manual start commands.
            lastDesktopHeartbeatMs = SystemClock.elapsedRealtime();
            startReceiver();
        }
        // The idle control listener is deliberately a normal started service.
        // Promote to foreground only while an actual upload is active.
        return START_NOT_STICKY;
    }

    private synchronized void startReceiver() {
        if (serviceStopping || running) return;
        stopWhenIdle = false;
        running = true;
        updateState(true, "جاري فتح منفذ استقبال الملفات", "");

        Thread worker = new Thread(this::runServer, "CNPH-Receiver-Server");
        worker.setDaemon(true);
        receiverWorker = worker;
        worker.start();
    }

    private synchronized void stopReceiver() {
        running = false;
        receiverWorker = null;
        ServerSocket local = serverSocket;
        serverSocket = null;
        if (local != null) {
            try { local.close(); } catch (IOException ignored) { }
        }
        unregisterNsd();
        updateState(false, "في انتظار تشغيل CN PlayHub", "");
    }

    private void requestStopReceiverWhenIdle() {
        stopWhenIdle = true;
        stopReceiver();

        boolean noActiveClients;
        synchronized (transferLock) {
            noActiveClients = activeHttpClients == 0;
        }
        if (noActiveClients) {
            finishPendingTransfersAfterDesktopStop();
        }
    }

    private void resetStaleTransferState() {
        synchronized (transferLock) {
            activeTransfers.clear();
            activeHttpClients = 0;
            if (transferWakeLock != null && transferWakeLock.isHeld()) {
                try { transferWakeLock.release(); } catch (RuntimeException ignored) { }
            }
        }
        clearPersistedTransferState();
    }

    private void clearPersistedTransferState() {
        getSharedPreferences(PREFS, MODE_PRIVATE).edit()
                .putBoolean("transfer_active", false)
                .putInt("transfer_percent", 0)
                .putString("transfer_file", "")
                .putString("transfer_folder", "")
                .putString("transfer_subfolder", "")
                .putLong("transfer_received", 0L)
                .putLong("transfer_total", 0L)
                .putInt("transfer_file_index", 0)
                .putInt("transfer_file_count", 0)
                .remove("transfer_result")
                .apply();
    }

    private synchronized void startForegroundForTransfer() {
        if (foregroundActive || fallbackNotificationActive || serviceStopping) return;
        Notification notification = createNotification("جاري استقبال الملفات", 0);
        try {
            startForeground(NOTIFICATION_ID, notification);
            foregroundActive = true;
            fallbackNotificationActive = false;
        } catch (RuntimeException error) {
            // Android can restrict foreground promotion after the Activity is
            // backgrounded. Keep the transfer alive and use a normal progress
            // notification where notification permission allows it.
            android.util.Log.w("CNPH-Receiver", "Foreground promotion was rejected", error);
            NotificationManager manager = getSystemService(NotificationManager.class);
            if (manager != null) {
                try {
                    manager.notify(NOTIFICATION_ID, notification);
                    fallbackNotificationActive = true;
                } catch (RuntimeException notificationError) {
                    android.util.Log.w("CNPH-Receiver", "Progress notification unavailable", notificationError);
                }
            }
        }
    }

    private synchronized void removeTransferNotification() {
        if (foregroundActive) {
            try { stopForeground(STOP_FOREGROUND_REMOVE); } catch (RuntimeException ignored) { }
        }
        foregroundActive = false;
        fallbackNotificationActive = false;
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager != null) {
            try { manager.cancel(NOTIFICATION_ID); } catch (RuntimeException ignored) { }
        }
    }

    private void onHttpClientFinished() {
        boolean shouldFinalize;
        synchronized (transferLock) {
            if (activeHttpClients > 0) activeHttpClients--;
            shouldFinalize = stopWhenIdle && activeHttpClients == 0;
        }
        if (shouldFinalize) finishPendingTransfersAfterDesktopStop();
    }

    private void finishPendingTransfersAfterDesktopStop() {
        List<String> pendingIds;
        synchronized (transferLock) {
            if (activeHttpClients != 0) return;
            pendingIds = new ArrayList<>(activeTransfers.keySet());
        }
        if (pendingIds.isEmpty()) {
            finishDesktopSessionIdle();
            return;
        }
        for (String id : pendingIds) {
            finishTransfer(id, false, "أوقف الكمبيوتر جلسة الاستقبال قبل اكتمال المجموعة.");
        }
        finishDesktopSessionIdle();
    }

    private synchronized void finishDesktopSessionIdle() {
        if (serviceStopping) return;
        stopWhenIdle = false;
        lastDesktopHeartbeatMs = 0L;
        stopReceiver();
        clearPersistedTransferState();
        removeTransferNotification();
        updateState(false, "في انتظار تشغيل CN PlayHub", "");
        // Keep only the lightweight UDP control channel so the next desktop
        // session can wake the TCP upload listener without an idle notification.
    }

    private synchronized void shutdownService() {
        if (serviceStopping) return;
        serviceStopping = true;
        stopReceiver();
        stopControlListener();
        clearPersistedTransferState();
        removeTransferNotification();
        updateState(false, "في انتظار تشغيل CN PlayHub", "");
        stopSelf();
    }

    private synchronized void startControlListener() {
        if (controlRunning) return;
        controlRunning = true;
        Thread worker = new Thread(this::runControlListener, "CNPH-Receiver-Control");
        worker.setDaemon(true);
        controlWorker = worker;
        worker.start();
    }

    private void runControlListener() {
        DatagramSocket local = null;
        try {
            local = new DatagramSocket(null);
            local.setReuseAddress(true);
            local.bind(new java.net.InetSocketAddress(CONTROL_PORT));
            local.setSoTimeout(1000);
            synchronized (this) {
                if (!controlRunning || controlWorker != Thread.currentThread() || serviceStopping) {
                    local.close();
                    return;
                }
                controlSocket = local;
            }
            registerControlNsd();
            synchronized (this) {
                if (!controlRunning || controlWorker != Thread.currentThread() || serviceStopping) {
                    unregisterControlNsd();
                    local.close();
                    return;
                }
            }

            byte[] buffer = new byte[128];
            while (controlRunning) {
                try {
                    DatagramPacket packet = new DatagramPacket(buffer, buffer.length);
                    local.receive(packet);
                    String command = new String(
                            packet.getData(), packet.getOffset(), packet.getLength(),
                            java.nio.charset.StandardCharsets.US_ASCII
                    ).trim();
                    if (!command.startsWith("CNPH/1 ")) continue;
                    String value = command.substring("CNPH/1 ".length()).trim();
                    if ("START".equals(value)) {
                        lastDesktopHeartbeatMs = SystemClock.elapsedRealtime();
                        stopWhenIdle = false;
                        if (!running) startReceiver();
                    } else if ("HEARTBEAT".equals(value)) {
                        if (!stopWhenIdle && !serviceStopping) {
                            lastDesktopHeartbeatMs = SystemClock.elapsedRealtime();
                        }
                    } else if ("STOP".equals(value)) {
                        lastDesktopHeartbeatMs = 0L;
                        requestStopReceiverWhenIdle();
                    }
                } catch (SocketTimeoutException timeout) {
                    // Periodically expire an abandoned desktop lease.
                }

                long heartbeat = lastDesktopHeartbeatMs;
                if (running && heartbeat > 0L
                        && SystemClock.elapsedRealtime() - heartbeat > DESKTOP_LEASE_MS) {
                    lastDesktopHeartbeatMs = 0L;
                    requestStopReceiverWhenIdle();
                }
            }
        } catch (IOException error) {
            if (controlRunning) {
                updateNotification("قناة تحكم Wi-Fi غير متاحة: " + error.getMessage());
            }
        } finally {
            boolean ownsWorker;
            synchronized (this) {
                ownsWorker = controlWorker == Thread.currentThread();
                if (ownsWorker) {
                    controlSocket = null;
                    controlRunning = false;
                    controlWorker = null;
                }
            }
            if (local != null) local.close();
            if (ownsWorker) unregisterControlNsd();
        }
    }

    private synchronized void stopControlListener() {
        controlRunning = false;
        controlWorker = null;
        DatagramSocket local = controlSocket;
        controlSocket = null;
        if (local != null) local.close();
        unregisterControlNsd();
    }

    private void runServer() {
        ServerSocket local = null;
        try {
            local = new ServerSocket();
            local.setReuseAddress(true);
            local.bind(new java.net.InetSocketAddress(PORT), 12);
            synchronized (this) {
                if (!running || receiverWorker != Thread.currentThread() || serviceStopping) {
                    local.close();
                    return;
                }
                serverSocket = local;
            }

            registerNsd();
            synchronized (this) {
                if (!running || receiverWorker != Thread.currentThread() || serviceStopping) {
                    unregisterNsd();
                    local.close();
                    return;
                }
            }
            String ip = getLanAddress();
            String ready = "جاهز لاستقبال الملفات";
            updateState(true, ready, ip);

            while (running && receiverWorker == Thread.currentThread()) {
                Socket client = local.accept();
                client.setSoTimeout(300000);
                synchronized (transferLock) {
                    activeHttpClients++;
                }
                try {
                    clients.execute(() -> handleClient(client));
                } catch (RuntimeException rejected) {
                    try { client.close(); } catch (IOException ignored) { }
                    onHttpClientFinished();
                }
            }
        } catch (IOException error) {
            boolean ownsWorker;
            synchronized (this) {
                ownsWorker = receiverWorker == Thread.currentThread();
            }
            if (ownsWorker && running && !stopWhenIdle) {
                running = false;
                String detail = "تعذر فتح المنفذ " + PORT + ": " + error.getMessage();
                updateState(false, detail, "");
                updateNotification(detail);
            } else if (ownsWorker && stopWhenIdle) {
                running = false;
            }
        } finally {
            boolean ownsWorker;
            synchronized (this) {
                ownsWorker = receiverWorker == Thread.currentThread();
                if (ownsWorker) {
                    serverSocket = null;
                    receiverWorker = null;
                }
            }
            if (local != null) {
                try { local.close(); } catch (IOException ignored) { }
            }
            if (ownsWorker) unregisterNsd();
            if (ownsWorker && stopWhenIdle) {
                updateState(false, "في انتظار تشغيل CN PlayHub", "");
            }
        }
    }

    private void registerNsd() {
        try {
            nsdManager = (NsdManager) getSystemService(NSD_SERVICE);
            if (nsdManager == null) return;

            NsdServiceInfo info = new NsdServiceInfo();
            info.setServiceName("CNPH-RX");
            info.setServiceType("_cnphrx._tcp.");
            info.setPort(PORT);
            info.setAttribute("v", "1");

            registrationListener = new NsdManager.RegistrationListener() {
                @Override public void onServiceRegistered(NsdServiceInfo serviceInfo) {
                    nsdRegistered = true;
                    broadcastState();
                }
                @Override public void onRegistrationFailed(NsdServiceInfo serviceInfo, int errorCode) {
                    nsdRegistered = false;
                    broadcastState();
                }
                @Override public void onServiceUnregistered(NsdServiceInfo serviceInfo) {
                    nsdRegistered = false;
                }
                @Override public void onUnregistrationFailed(NsdServiceInfo serviceInfo, int errorCode) {
                    nsdRegistered = false;
                }
            };
            nsdManager.registerService(info, NsdManager.PROTOCOL_DNS_SD, registrationListener);
        } catch (RuntimeException ignored) {
            nsdRegistered = false;
        }
    }

    private synchronized void unregisterNsd() {
        NsdManager manager = nsdManager;
        NsdManager.RegistrationListener listener = registrationListener;
        registrationListener = null;
        if (manager != null && listener != null) {
            try { manager.unregisterService(listener); } catch (RuntimeException ignored) { }
        }
        nsdRegistered = false;
    }

    private void registerControlNsd() {
        try {
            nsdManager = (NsdManager) getSystemService(NSD_SERVICE);
            if (nsdManager == null) return;
            NsdServiceInfo info = new NsdServiceInfo();
            info.setServiceName("CNPH-CTRL");
            info.setServiceType(CONTROL_SERVICE_TYPE);
            info.setPort(CONTROL_PORT);
            info.setAttribute("v", "1");
            controlRegistrationListener = new NsdManager.RegistrationListener() {
                @Override public void onServiceRegistered(NsdServiceInfo serviceInfo) {
                    controlNsdRegistered = true;
                    broadcastState();
                }
                @Override public void onRegistrationFailed(NsdServiceInfo serviceInfo, int errorCode) {
                    controlNsdRegistered = false;
                    broadcastState();
                }
                @Override public void onServiceUnregistered(NsdServiceInfo serviceInfo) {
                    controlNsdRegistered = false;
                }
                @Override public void onUnregistrationFailed(NsdServiceInfo serviceInfo, int errorCode) {
                    controlNsdRegistered = false;
                }
            };
            nsdManager.registerService(
                    info, NsdManager.PROTOCOL_DNS_SD, controlRegistrationListener
            );
        } catch (RuntimeException ignored) {
            controlNsdRegistered = false;
        }
    }

    private synchronized void unregisterControlNsd() {
        NsdManager manager = nsdManager;
        NsdManager.RegistrationListener listener = controlRegistrationListener;
        controlRegistrationListener = null;
        if (manager != null && listener != null) {
            try { manager.unregisterService(listener); } catch (RuntimeException ignored) { }
        }
        controlNsdRegistered = false;
    }

    private PowerManager.WakeLock getTransferWakeLock() {
        if (transferWakeLock == null) {
            PowerManager power = (PowerManager) getSystemService(POWER_SERVICE);
            if (power != null) {
                transferWakeLock = power.newWakeLock(
                        PowerManager.SCREEN_DIM_WAKE_LOCK | PowerManager.ACQUIRE_CAUSES_WAKEUP,
                        "CNPlayHub:WiFiReceive"
                );
                transferWakeLock.setReferenceCounted(false);
            }
        }
        return transferWakeLock;
    }

    private void beginTransfer(
            String id, String name, String folder, String subfolder,
            long totalBytes, long completedBytes, int fileIndex, int fileCount) {
        startForegroundForTransfer();
        synchronized (transferLock) {
            TransferProgress progress = activeTransfers.get(id);
            if (progress == null) {
                progress = new TransferProgress();
                progress.id = id;
                activeTransfers.put(id, progress);
            }
            progress.name = name;
            progress.folder = folder;
            progress.subfolder = subfolder;
            progress.totalBytes = Math.max(0L, totalBytes);
            progress.completedBytes = Math.max(0L, completedBytes);
            progress.receivedBytes = 0L;
            progress.fileIndex = fileIndex;
            progress.fileCount = fileCount;
            PowerManager.WakeLock lock = getTransferWakeLock();
            if (lock != null && !lock.isHeld()) {
                try { lock.acquire(); } catch (RuntimeException ignored) { }
            }
        }
        publishTransferProgress(id, 0L, true);
    }

    private void publishTransferProgress(String id, long receivedBytes, boolean force) {
        TransferProgress progress;
        int percent;
        long current;
        synchronized (transferLock) {
            progress = activeTransfers.get(id);
            if (progress == null) return;
            long now = SystemClock.elapsedRealtime();
            if (!force && now - progress.lastBroadcastMs < 250L) return;
            progress.lastBroadcastMs = now;
            progress.receivedBytes = Math.max(0L, receivedBytes);
            current = Math.min(
                    progress.totalBytes,
                    progress.completedBytes + progress.receivedBytes
            );
            percent = progress.totalBytes > 0L
                    ? (int) Math.min(99L, current * 100L / progress.totalBytes)
                    : 0;
        }
        android.content.SharedPreferences.Editor edit =
                getSharedPreferences(PREFS, MODE_PRIVATE).edit();
        edit.putBoolean("transfer_active", true);
        edit.putInt("transfer_percent", percent);
        edit.putString("transfer_file", progress.name == null ? "" : progress.name);
        edit.putString("transfer_folder", progress.folder == null ? "" : progress.folder);
        edit.putString("transfer_subfolder", progress.subfolder == null ? "" : progress.subfolder);
        edit.putLong("transfer_received", current);
        edit.putLong("transfer_total", progress.totalBytes);
        edit.putInt("transfer_file_index", progress.fileIndex);
        edit.putInt("transfer_file_count", progress.fileCount);
        edit.apply();

        Intent event = new Intent(ACTION_TRANSFER_PROGRESS);
        event.setPackage(getPackageName());
        event.putExtra("percent", percent);
        event.putExtra("file", progress.name);
        event.putExtra("folder", progress.folder);
        event.putExtra("subfolder", progress.subfolder);
        event.putExtra("received", current);
        event.putExtra("total", progress.totalBytes);
        event.putExtra("file_index", progress.fileIndex);
        event.putExtra("file_count", progress.fileCount);
        sendBroadcast(event);
        updateNotification(
                "استقبال " + percent + "% — " + (progress.name == null ? "ملف" : progress.name),
                percent
        );
    }

    private void finishTransfer(String id, boolean success, String detail) {
        TransferProgress progress;
        boolean allIdle;
        int percent;
        long received;
        synchronized (transferLock) {
            progress = activeTransfers.remove(id);
            if (progress == null) return;
            allIdle = activeTransfers.isEmpty();
            received = Math.min(
                    progress.totalBytes,
                    progress.completedBytes + progress.receivedBytes
            );
            percent = success ? 100 : (progress.totalBytes > 0
                    ? (int) Math.min(99L, received * 100L / progress.totalBytes) : 0);
            if (allIdle && transferWakeLock != null && transferWakeLock.isHeld()) {
                try { transferWakeLock.release(); } catch (RuntimeException ignored) { }
            }
        }

        if (allIdle) {
            clearPersistedTransferState();
            removeTransferNotification();
        }

        Intent event = new Intent(ACTION_TRANSFER_FINISHED);
        event.setPackage(getPackageName());
        event.putExtra("success", success);
        event.putExtra("file", progress.name);
        event.putExtra("detail", detail == null ? "" : detail);
        event.putExtra("percent", percent);
        sendBroadcast(event);

        // The HTTP worker decrements activeHttpClients in its finally block.
        // A pending desktop STOP is finalized only after that count reaches zero.
    }

    private void handleClient(Socket socket) {
        File temporaryFile = null;
        boolean responseStarted = false;
        boolean transferStarted = false;
        boolean transferFinished = false;
        String transferId = "";
        try (Socket client = socket) {
            InputStream input = client.getInputStream();
            OutputStream output = client.getOutputStream();

            String requestLine = readLine(input);
            if (requestLine == null || requestLine.trim().isEmpty()) {
                writeJson(output, 400, errorJson("Empty request"));
                return;
            }
            String[] requestParts = requestLine.trim().split("\\s+");
            if (requestParts.length < 2) {
                writeJson(output, 400, errorJson("Bad request line"));
                return;
            }

            String method = requestParts[0].toUpperCase(Locale.ROOT);
            String target = requestParts[1];
            Map<String, String> headers = readHeaders(input);
            String path = target.split("\\?", 2)[0];

            if ("GET".equals(method) && "/health".equals(path)) {
                writeJson(output, 200, healthJson());
                return;
            }

            if ("GET".equals(method) && "/upload/check".equals(path)) {
                Map<String, String> query = parseQuery(target);
                String folderName = safePathSegment(query.get("folder"), "ملفات مختارة");
                java.util.List<String> subfolders = safeRelativePathSegments(query.get("subfolder"));
                File directory = getReceiveDirectory(folderName, subfolders);
                String safeName = safeFileName(query.get("name"));
                File destination = new File(directory, safeName);
                JSONObject result = new JSONObject();
                result.put("ok", true);
                result.put("exists", destination.exists());
                result.put("name", safeName);
                result.put("path", destination.getAbsolutePath());
                result.put("free_bytes", directory.getUsableSpace());
                writeJson(output, 200, result);
                return;
            }

            if ("GET".equals(method) && "/files".equals(path)) {
                writeJson(output, 200, filesJson());
                return;
            }

            if ("POST".equals(method) && "/upload".equals(path)) {
                String lengthHeader = headers.get("content-length");
                if (lengthHeader == null) {
                    writeJson(output, 411, errorJson("Content-Length is required"));
                    return;
                }

                long contentLength;
                try {
                    contentLength = Long.parseLong(lengthHeader.trim());
                } catch (NumberFormatException invalidLength) {
                    writeJson(output, 400, errorJson("Invalid Content-Length"));
                    return;
                }

                if (contentLength < 0 || contentLength > MAX_UPLOAD_BYTES) {
                    writeJson(output, 413, errorJson("File size is outside the allowed range"));
                    return;
                }
                if ("chunked".equalsIgnoreCase(headers.get("transfer-encoding"))) {
                    writeJson(output, 501, errorJson("Chunked uploads are not supported"));
                    return;
                }

                Map<String, String> query = parseQuery(target);
                String folderName = safePathSegment(query.get("folder"), "ملفات مختارة");
                java.util.List<String> subfolders = safeRelativePathSegments(query.get("subfolder"));
                File directory = getReceiveDirectory(folderName, subfolders);
                String safeName = safeFileName(query.get("name"));
                File destination = new File(directory, safeName);

                // Serialize writes so two simultaneous requests cannot overwrite a
                // completed file after independently passing the preflight check.
                synchronized (this) {
                    if (destination.exists()) {
                        drainExactly(input, contentLength);
                        String requestedId = headers.get("x-cnph-transfer-id");
                        transferId = requestedId == null ? "" : requestedId.replaceAll("[^A-Za-z0-9_-]", "");
                        if (transferId.isEmpty()) transferId = UUID.randomUUID().toString();
                        long totalBytes = parsePositiveLong(
                                headers.get("x-cnph-transfer-total-bytes"), 0L
                        );
                        long completedBytes = parsePositiveLong(
                                headers.get("x-cnph-transfer-completed-bytes"), 0L
                        );
                        completedBytes = Math.min(completedBytes, totalBytes);
                        int fileIndex = parsePositiveInt(headers.get("x-cnph-transfer-file-index"), 1);
                        int fileCount = parsePositiveInt(headers.get("x-cnph-transfer-file-count"), 1);
                        fileIndex = Math.min(fileIndex, fileCount);
                        beginTransfer(
                                transferId, safeName, folderName,
                                android.text.TextUtils.join("/", subfolders),
                                totalBytes, completedBytes, fileIndex, fileCount
                        );
                        transferStarted = true;
                        // A previously received video may predate media indexing.
                        // Re-scan it even when the upload is correctly skipped.
                        scanReceivedVideo(destination);
                        JSONObject skipped = new JSONObject();
                        skipped.put("ok", true);
                        skipped.put("skipped", true);
                        skipped.put("name", safeName);
                        skipped.put("bytes", 0);
                        skipped.put("path", destination.getAbsolutePath());
                        skipped.put("folder", folderName);
                        skipped.put("relative_subfolder", android.text.TextUtils.join("/", subfolders));
                        writeJson(output, 200, skipped);
                        responseStarted = true;
                        publishTransferProgress(transferId, 0L, true);
                        if (fileIndex >= fileCount) {
                            finishTransfer(transferId, true, "");
                            transferFinished = true;
                        }
                        return;
                    }
                    if (contentLength > directory.getUsableSpace()) {
                        writeJson(output, 507, insufficientStorageJson("Not enough free space"));
                        responseStarted = true;
                        return;
                    }

                    String requestedId = headers.get("x-cnph-transfer-id");
                    transferId = requestedId == null ? "" : requestedId.replaceAll("[^A-Za-z0-9_-]", "");
                    if (transferId.isEmpty()) transferId = UUID.randomUUID().toString();
                    long totalBytes = parsePositiveLong(
                            headers.get("x-cnph-transfer-total-bytes"), contentLength
                    );
                    long completedBytes = parsePositiveLong(
                            headers.get("x-cnph-transfer-completed-bytes"), 0L
                    );
                    completedBytes = Math.min(completedBytes, totalBytes);
                    int fileIndex = parsePositiveInt(headers.get("x-cnph-transfer-file-index"), 1);
                    int fileCount = parsePositiveInt(headers.get("x-cnph-transfer-file-count"), 1);
                    fileIndex = Math.min(fileIndex, fileCount);
                    beginTransfer(
                            transferId, safeName, folderName,
                            android.text.TextUtils.join("/", subfolders),
                            totalBytes, completedBytes, fileIndex, fileCount
                    );
                    transferStarted = true;

                    temporaryFile = new File(
                            directory, "." + safeName + "." + UUID.randomUUID() + ".part"
                    );
                    final String progressId = transferId;
                    long copied = copyExactly(input, temporaryFile, contentLength,
                            received -> publishTransferProgress(progressId, received, false));
                    if (!temporaryFile.renameTo(destination)) {
                        throw new IOException("Could not finalize the received file");
                    }
                    temporaryFile = null;
                    // Index only after the temporary file has been closed and renamed.
                    scanReceivedVideo(destination);

                    JSONObject result = new JSONObject();
                    result.put("ok", true);
                    result.put("skipped", false);
                    result.put("name", destination.getName());
                    result.put("bytes", copied);
                    result.put("path", destination.getAbsolutePath());
                    result.put("folder", folderName);
                    result.put("relative_subfolder", android.text.TextUtils.join("/", subfolders));
                    writeJson(output, 201, result);
                    responseStarted = true;

                    Intent event = new Intent(ACTION_FILE_RECEIVED);
                    event.setPackage(getPackageName());
                    event.putExtra("name", destination.getName());
                    event.putExtra("bytes", copied);
                    sendBroadcast(event);

                    publishTransferProgress(transferId, copied, true);
                    boolean isLastFile = fileIndex >= fileCount;
                    if (isLastFile) {
                        finishTransfer(transferId, true, "");
                        transferFinished = true;
                    }
                    return;
                }
            }

            writeJson(output, 404, errorJson("Unknown endpoint"));
        } catch (Exception error) {
            if (temporaryFile != null && temporaryFile.exists()) {
                //noinspection ResultOfMethodCallIgnored
                temporaryFile.delete();
            }
            if (transferStarted && !transferFinished) {
                finishTransfer(transferId, false, error.getMessage());
            }
            if (!responseStarted) {
                try {
                    int status = isInsufficientStorageError(error) ? 507
                            : error instanceof SecurityException ? 403
                            : error instanceof IllegalArgumentException ? 400 : 500;
                    JSONObject failure = status == 507
                            ? insufficientStorageJson(error.getMessage())
                            : errorJson(error.getMessage());
                    writeJson(socket.getOutputStream(), status, failure);
                } catch (Exception ignored) {
                }
            }
        } finally {
            onHttpClientFinished();
        }
    }

    private void scanReceivedVideo(File file) {
        if (file == null || !file.isFile()) return;
        String name = file.getName().toLowerCase(Locale.ROOT);
        if (!(name.endsWith(".mp4") || name.endsWith(".m4v")
                || name.endsWith(".mkv") || name.endsWith(".mov")
                || name.endsWith(".avi") || name.endsWith(".webm")
                || name.endsWith(".3gp") || name.endsWith(".ts")
                || name.endsWith(".mpeg") || name.endsWith(".mpg")
                || name.endsWith(".wmv") || name.endsWith(".flv"))) {
            return;
        }

        MediaScannerConnection.scanFile(
                getApplicationContext(),
                new String[] { file.getAbsolutePath() },
                null,
                (scannedPath, contentUri) -> {
                    if (contentUri == null) {
                        android.util.Log.w(
                                "CNPH-Receiver",
                                "Video was not indexed by MediaStore: " + scannedPath
                        );
                    } else {
                        android.util.Log.i(
                                "CNPH-Receiver",
                                "Indexed received video: " + contentUri
                        );
                    }
                }
        );
    }

    private JSONObject healthJson() throws Exception {
        JSONObject json = new JSONObject();
        json.put("ok", true);
        json.put("service", "CN PlayHub WiFi Receiver");
        json.put("protocol", 1);
        json.put("device", Build.MODEL == null ? "Android" : Build.MODEL);
        json.put("manufacturer", Build.MANUFACTURER == null ? "" : Build.MANUFACTURER);
        json.put("android_sdk", Build.VERSION.SDK_INT);
        json.put("port", PORT);
        json.put("mdns", "_cnphrx._tcp.");
        json.put("version", "0.7.0");
        json.put("destination", "/storage/emulated/0/كافية نت");
        json.put("storage_ready", hasStorageAccess());
        json.put("auth_required", false);
        return json;
    }

    private JSONObject filesJson() throws Exception {
        JSONArray files = new JSONArray();
        File directory = getReceiveDirectory();
        File[] entries = directory.listFiles();
        if (entries != null) {
            for (File file : entries) {
                if (!file.isFile() || file.getName().endsWith(".part")) continue;
                JSONObject item = new JSONObject();
                item.put("name", file.getName());
                item.put("bytes", file.length());
                files.put(item);
            }
        }
        JSONObject result = new JSONObject();
        result.put("ok", true);
        result.put("files", files);
        return result;
    }

    private boolean hasStorageAccess() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            return Environment.isExternalStorageManager();
        }
        return checkSelfPermission(android.Manifest.permission.WRITE_EXTERNAL_STORAGE)
                == PackageManager.PERMISSION_GRANTED;
    }

    private File getReceiveDirectory() {
        return new File(Environment.getExternalStorageDirectory(), "كافية نت");
    }

    private File getReceiveDirectory(String folderName, java.util.List<String> subfolders)
            throws IOException {
        if (!hasStorageAccess()) {
            throw new SecurityException(
                    "يجب السماح لتطبيق CN PlayHub WiFi Receiver بإدارة الملفات حتى يحفظ داخل مجلد كافية نت."
            );
        }
        if (!Environment.MEDIA_MOUNTED.equals(Environment.getExternalStorageState())) {
            throw new IOException("مساحة التخزين المشتركة غير متاحة.");
        }
        File root = getReceiveDirectory();
        File destination = new File(root, safePathSegment(folderName, "ملفات مختارة"));
        for (String part : subfolders) {
            destination = new File(destination, safePathSegment(part, ""));
        }
        String rootPath = root.getCanonicalPath();
        String destinationPath = destination.getCanonicalPath();
        if (!destinationPath.startsWith(rootPath + File.separator)) {
            throw new IllegalArgumentException("مسار الاستقبال خرج عن مجلد كافية نت.");
        }
        if (!destination.exists() && !destination.mkdirs()) {
            throw new IOException("تعذر إنشاء مجلد الاستقبال: " + destination.getAbsolutePath());
        }
        if (!destination.isDirectory()) {
            throw new IOException("مسار الاستقبال موجود لكنه ليس مجلدًا.");
        }
        return destination;
    }

    private static String safePathSegment(String raw, String fallback) {
        String name = raw == null ? "" : raw.trim();
        if (name.isEmpty()) name = fallback;
        if (name.isEmpty() || ".".equals(name) || "..".equals(name) || name.length() > 120) {
            throw new IllegalArgumentException("اسم مجلد الاستقبال غير صالح.");
        }
        if (name.endsWith(" ") || name.endsWith(".")) {
            throw new IllegalArgumentException("اسم مجلد الاستقبال لا ينتهي بمسافة أو نقطة.");
        }
        String forbidden = "/\\<>:\"|?*";
        for (int i = 0; i < name.length(); i++) {
            char ch = name.charAt(i);
            if (Character.isISOControl(ch) || forbidden.indexOf(ch) >= 0) {
                throw new IllegalArgumentException("اسم مجلد الاستقبال يحتوي على رمز غير مسموح.");
            }
        }
        return name;
    }

    private static java.util.List<String> safeRelativePathSegments(String raw) {
        java.util.List<String> result = new java.util.ArrayList<>();
        String value = raw == null ? "" : raw.replace('\\', '/');
        if (value.isEmpty()) return result;
        for (String part : value.split("/")) {
            if (part.isEmpty()) continue;
            result.add(safePathSegment(part, ""));
        }
        return result;
    }

    private static Map<String, String> readHeaders(InputStream input) throws IOException {
        Map<String, String> headers = new HashMap<>();
        int count = 0;
        while (true) {
            String line = readLine(input);
            if (line == null || line.isEmpty()) break;
            int colon = line.indexOf(':');
            if (colon <= 0) continue;
            String name = line.substring(0, colon).trim().toLowerCase(Locale.ROOT);
            String value = line.substring(colon + 1).trim();
            headers.put(name, value);
            count++;
            if (count > 64) throw new IOException("Too many HTTP headers");
        }
        return headers;
    }

    private static String readLine(InputStream input) throws IOException {
        ByteArrayOutputStream line = new ByteArrayOutputStream();
        int value;
        while ((value = input.read()) != -1) {
            if (value == '\n') break;
            if (value != '\r') line.write(value);
            if (line.size() > 8192) throw new IOException("HTTP header line too long");
        }
        if (value == -1 && line.size() == 0) return null;
        return line.toString("ISO-8859-1");
    }

    private static void drainExactly(InputStream input, long expectedBytes) throws IOException {
        byte[] buffer = new byte[64 * 1024];
        long remaining = expectedBytes;
        while (remaining > 0) {
            int read = input.read(buffer, 0, (int) Math.min(buffer.length, remaining));
            if (read < 0) {
                throw new IOException("Upload ended before Content-Length bytes arrived");
            }
            if (read == 0) continue;
            remaining -= read;
        }
    }

    private static boolean isInsufficientStorageError(Throwable error) {
        Throwable current = error;
        while (current != null) {
            String message = current.getMessage();
            if (message != null) {
                String lowered = message.toLowerCase(Locale.ROOT);
                if (lowered.contains("no space left on device")
                        || lowered.contains("not enough free space")
                        || lowered.contains("not enough space")
                        || lowered.contains("enospc")
                        || lowered.contains("errno 28")) {
                    return true;
                }
            }
            current = current.getCause();
        }
        return false;
    }

    private static JSONObject insufficientStorageJson(String message) {
        JSONObject json = errorJson(message == null ? "Not enough free space" : message);
        try {
            json.put("code", "INSUFFICIENT_STORAGE");
        } catch (Exception ignored) {
        }
        return json;
    }

    private static long parsePositiveLong(String raw, long fallback) {
        try {
            long value = Long.parseLong(raw == null ? "" : raw.trim());
            return value >= 0L ? value : fallback;
        } catch (NumberFormatException ignored) {
            return fallback;
        }
    }

    private static int parsePositiveInt(String raw, int fallback) {
        try {
            int value = Integer.parseInt(raw == null ? "" : raw.trim());
            return value > 0 ? value : fallback;
        } catch (NumberFormatException ignored) {
            return fallback;
        }
    }

    private static long copyExactly(
            InputStream input, File outputFile, long expectedBytes,
            UploadProgressListener progressListener) throws IOException {
        byte[] buffer = new byte[1024 * 1024];
        long remaining = expectedBytes;
        long total = 0;
        try (FileOutputStream output = new FileOutputStream(outputFile, false)) {
            while (remaining > 0) {
                int request = (int) Math.min(buffer.length, remaining);
                int read = input.read(buffer, 0, request);
                if (read < 0) throw new IOException("Upload ended before Content-Length bytes arrived");
                if (read == 0) continue;
                output.write(buffer, 0, read);
                total += read;
                remaining -= read;
                if (progressListener != null) progressListener.onProgress(total);
            }
            output.flush();
            output.getFD().sync();
        }
        return total;
    }

    private static Map<String, String> parseQuery(String target) {
        Map<String, String> values = new HashMap<>();
        int question = target.indexOf('?');
        if (question < 0 || question == target.length() - 1) return values;
        String[] pairs = target.substring(question + 1).split("&");
        for (String pair : pairs) {
            String[] parts = pair.split("=", 2);
            try {
                String key = URLDecoder.decode(parts[0], "UTF-8");
                String value = parts.length > 1 ? URLDecoder.decode(parts[1], "UTF-8") : "";
                values.put(key, value);
            } catch (Exception ignored) {
            }
        }
        return values;
    }

    private static String safeFileName(String requested) {
        String name = requested == null ? "received.bin" : requested.replace('\\', '/');
        int slash = name.lastIndexOf('/');
        if (slash >= 0) name = name.substring(slash + 1);
        name = name.replaceAll("[\\p{Cntrl}<>:\"|?*]", "_").trim();
        if (name.isEmpty() || ".".equals(name) || "..".equals(name)) name = "received.bin";
        if (name.length() > 180) name = name.substring(name.length() - 180);
        return name;
    }

    private static void writeJson(OutputStream output, int status, JSONObject body) throws IOException {
        byte[] bytes = body.toString().getBytes(java.nio.charset.StandardCharsets.UTF_8);
        String reason = status == 200 ? "OK" :
                status == 201 ? "Created" :
                status == 400 ? "Bad Request" :
                status == 401 ? "Unauthorized" :
                status == 404 ? "Not Found" :
                status == 411 ? "Length Required" :
                status == 403 ? "Forbidden" :
                status == 413 ? "Payload Too Large" :
                status == 501 ? "Not Implemented" :
                status == 507 ? "Insufficient Storage" : "Internal Server Error";
        String headers = "HTTP/1.1 " + status + " " + reason + "\r\n"
                + "Content-Type: application/json; charset=utf-8\r\n"
                + "Content-Length: " + bytes.length + "\r\n"
                + "Cache-Control: no-store\r\n"
                + "Connection: close\r\n\r\n";
        output.write(headers.getBytes(java.nio.charset.StandardCharsets.ISO_8859_1));
        output.write(bytes);
        output.flush();
    }

    private static JSONObject errorJson(String message) {
        JSONObject json = new JSONObject();
        try {
            json.put("ok", false);
            json.put("error", message == null ? "Unknown error" : message);
        } catch (Exception ignored) {
        }
        return json;
    }

    private String getLanAddress() {
        try {
            Enumeration<NetworkInterface> interfaces = NetworkInterface.getNetworkInterfaces();
            while (interfaces != null && interfaces.hasMoreElements()) {
                NetworkInterface network = interfaces.nextElement();
                String name = network.getName() == null ? "" :
                        network.getName().toLowerCase(Locale.ROOT);
                if (name.startsWith("lo") || name.startsWith("tun")
                        || name.startsWith("ppp") || name.startsWith("rmnet")) continue;
                if (!network.isUp() || network.isLoopback()) continue;
                Enumeration<InetAddress> addresses = network.getInetAddresses();
                while (addresses.hasMoreElements()) {
                    InetAddress address = addresses.nextElement();
                    if (address instanceof Inet4Address && address.isSiteLocalAddress()
                            && !address.isLoopbackAddress()) {
                        return address.getHostAddress();
                    }
                }
            }
        } catch (Exception ignored) {
        }
        return "";
    }

    private void updateState(boolean active, String detail, String ip) {
        SharedPreferences.Editor edit = getSharedPreferences(PREFS, MODE_PRIVATE).edit();
        edit.putBoolean("running", active);
        edit.putString("detail", detail == null ? "" : detail);
        edit.putString("ip", ip == null ? "" : ip);
        edit.remove("token");
        edit.remove("auto_start_enabled");
        edit.putInt("port", PORT);
        edit.apply();
        broadcastState();
    }

    private void broadcastState() {
        Intent event = new Intent(ACTION_STATE);
        event.setPackage(getPackageName());
        event.putExtra("running", running);
        event.putExtra("mdns", nsdRegistered);
        sendBroadcast(event);
    }

    private void createNotificationChannel() {
        if (Build.VERSION.SDK_INT < 26) return;
        NotificationChannel channel = new NotificationChannel(CHANNEL_ID,
                "CN PlayHub WiFi Receiver", NotificationManager.IMPORTANCE_LOW);
        channel.setDescription("يظهر الإشعار أثناء نقل الملفات فقط");
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager != null) manager.createNotificationChannel(channel);
    }

    private void updateNotification(String status) {
        updateNotification(status, -1);
    }

    private void updateNotification(String status, int percent) {
        if (!foregroundActive && !fallbackNotificationActive) return;
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager != null) {
            manager.notify(NOTIFICATION_ID, createNotification(status, percent));
        }
    }

    private Notification createNotification(String status) {
        return createNotification(status, -1);
    }

    private Notification createNotification(String status, int percent) {
        Intent open = new Intent(this, MainActivity.class);
        PendingIntent pending = PendingIntent.getActivity(this, 0, open,
                PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification.Builder builder = Build.VERSION.SDK_INT >= 26
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        return builder
                .setSmallIcon(R.drawable.ic_notification)
                .setContentTitle("CN PlayHub Receiver")
                .setContentText(status + " — المنفذ " + PORT)
                .setContentIntent(pending)
                .setProgress(100, Math.max(0, percent), percent < 0)
                .setOngoing(true)
                .setOnlyAlertOnce(true)
                .build();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onDestroy() {
        serviceStopping = true;
        stopReceiver();
        stopControlListener();
        synchronized (transferLock) {
            activeTransfers.clear();
            activeHttpClients = 0;
            if (transferWakeLock != null && transferWakeLock.isHeld()) {
                try { transferWakeLock.release(); } catch (RuntimeException ignored) { }
            }
        }
        clearPersistedTransferState();
        removeTransferNotification();
        clients.shutdownNow();
        super.onDestroy();
    }
}
