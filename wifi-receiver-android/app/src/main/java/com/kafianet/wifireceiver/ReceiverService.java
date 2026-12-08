package com.kafianet.wifireceiver;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.SharedPreferences;
import android.net.nsd.NsdManager;
import android.net.nsd.NsdServiceInfo;
import android.os.Build;
import android.os.IBinder;
import android.os.Environment;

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
import java.net.NetworkInterface;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.util.Enumeration;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class ReceiverService extends Service {
    public static final String ACTION_START = "com.kafianet.wifireceiver.START";
    public static final String ACTION_STOP = "com.kafianet.wifireceiver.STOP";
    public static final String ACTION_STATE = "com.kafianet.wifireceiver.STATE";
    public static final String ACTION_FILE_RECEIVED = "com.kafianet.wifireceiver.FILE_RECEIVED";
    public static final String PREFS = "cnph_wifi_receiver";
    public static final int PORT = 43861;

    private static final String CHANNEL_ID = "cnph_wifi_receiver";
    private static final int NOTIFICATION_ID = 43861;
    private static final long MAX_UPLOAD_BYTES = 200L * 1024L * 1024L * 1024L;

    private final ExecutorService clients = Executors.newFixedThreadPool(3);
    private volatile boolean running;
    private volatile ServerSocket serverSocket;
    private volatile NsdManager nsdManager;
    private volatile NsdManager.RegistrationListener registrationListener;
    private volatile boolean nsdRegistered;

    @Override
    public void onCreate() {
        super.onCreate();
        createNotificationChannel();
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        String action = intent == null ? ACTION_START : intent.getAction();
        if (ACTION_STOP.equals(action)) {
            stopReceiver();
            stopForeground(STOP_FOREGROUND_REMOVE);
            stopSelf(startId);
            return START_NOT_STICKY;
        }

        startForeground(NOTIFICATION_ID, createNotification("استقبال الملفات جاهز"));
        startReceiver();
        return START_NOT_STICKY;
    }

    private synchronized void startReceiver() {
        if (running) return;

        running = true;
        updateState(true, "جاري فتح منفذ استقبال الملفات", "");

        Thread worker = new Thread(this::runServer, "CNPH-Receiver-Server");
        worker.setDaemon(true);
        worker.start();
    }

    private synchronized void stopReceiver() {
        running = false;
        ServerSocket local = serverSocket;
        serverSocket = null;
        if (local != null) {
            try { local.close(); } catch (IOException ignored) { }
        }
        unregisterNsd();
        updateState(false, "متوقف", "");
    }

    private void runServer() {
        ServerSocket local = null;
        try {
            local = new ServerSocket();
            local.setReuseAddress(true);
            local.bind(new java.net.InetSocketAddress(PORT), 12);
            serverSocket = local;

            registerNsd();
            String ip = getLanAddress();
            String ready = "جاهز لاستقبال الملفات";
            updateState(true, ready, ip);
            updateNotification(ready);

            while (running) {
                Socket client = local.accept();
                client.setSoTimeout(300000);
                clients.execute(() -> handleClient(client));
            }
        } catch (IOException error) {
            if (running) {
                running = false;
                String detail = "تعذر فتح المنفذ " + PORT + ": " + error.getMessage();
                updateState(false, detail, "");
                updateNotification(detail);
            }
        } finally {
            serverSocket = null;
            if (local != null) {
                try { local.close(); } catch (IOException ignored) { }
            }
            unregisterNsd();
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
        if (manager != null && listener != null && nsdRegistered) {
            try { manager.unregisterService(listener); } catch (RuntimeException ignored) { }
        }
        nsdRegistered = false;
    }

    private void handleClient(Socket socket) {
        File temporaryFile = null;
        boolean responseStarted = false;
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
                    writeJson(output, 501, errorJson("Chunked uploads are not supported in this test build"));
                    return;
                }

                Map<String, String> query = parseQuery(target);
                String folderName = safePathSegment(query.get("folder"), "ملفات مختارة");
                java.util.List<String> subfolders = safeRelativePathSegments(query.get("subfolder"));
                File directory = getReceiveDirectory(folderName, subfolders);
                if (contentLength > directory.getUsableSpace()) {
                    writeJson(output, 507, errorJson("Not enough free space"));
                    return;
                }

                String safeName = safeFileName(query.get("name"));
                File destination = uniqueDestination(directory, safeName);
                temporaryFile = new File(directory, destination.getName() + "." + UUID.randomUUID() + ".part");

                long copied = copyExactly(input, temporaryFile, contentLength);
                if (!temporaryFile.renameTo(destination)) {
                    throw new IOException("Could not finalize the received file");
                }
                temporaryFile = null;

                JSONObject result = new JSONObject();
                result.put("ok", true);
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
                return;
            }

            writeJson(output, 404, errorJson("Unknown endpoint"));
        } catch (Exception error) {
            if (temporaryFile != null && temporaryFile.exists()) {
                //noinspection ResultOfMethodCallIgnored
                temporaryFile.delete();
            }
            if (!responseStarted) {
                try {
                    int status = error instanceof SecurityException ? 403
                            : error instanceof IllegalArgumentException ? 400 : 500;
                    writeJson(socket.getOutputStream(), status, errorJson(error.getMessage()));
                } catch (Exception ignored) {
                }
            }
        }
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
        json.put("version", "0.4.0");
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

    private static long copyExactly(InputStream input, File outputFile, long expectedBytes)
            throws IOException {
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

    private static File uniqueDestination(File directory, String name) {
        File candidate = new File(directory, name);
        if (!candidate.exists()) return candidate;
        int dot = name.lastIndexOf('.');
        String base = dot > 0 ? name.substring(0, dot) : name;
        String extension = dot > 0 ? name.substring(dot) : "";
        int index = 2;
        do {
            candidate = new File(directory, base + " (" + index + ")" + extension);
            index++;
        } while (candidate.exists());
        return candidate;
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
        channel.setDescription("إشعار دائم أثناء تشغيل استقبال الملفات");
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager != null) manager.createNotificationChannel(channel);
    }

    private void updateNotification(String status) {
        NotificationManager manager = getSystemService(NotificationManager.class);
        if (manager != null) {
            manager.notify(NOTIFICATION_ID, createNotification(status));
        }
    }

    private Notification createNotification(String status) {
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
        stopReceiver();
        clients.shutdownNow();
        super.onDestroy();
    }
}
