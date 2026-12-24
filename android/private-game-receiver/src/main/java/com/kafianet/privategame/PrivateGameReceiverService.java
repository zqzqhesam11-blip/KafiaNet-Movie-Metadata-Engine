package com.kafianet.privategame;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.os.Build;
import android.os.IBinder;
import android.os.PowerManager;
import android.os.Environment;
import android.util.Log;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.File;
import java.io.FileOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Arrays;
import java.util.Comparator;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Locale;
import java.util.Set;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.atomic.AtomicBoolean;
import java.util.zip.ZipEntry;
import java.util.zip.ZipFile;

public final class PrivateGameReceiverService extends Service {
    private static final String TAG = "CNPHPrivateGame";
    public static final String ACTION_START = "com.kafianet.privategame.START";
    public static final String ACTION_STOP = "com.kafianet.privategame.STOP";
    public static final int PORT = 43862;
    private static final String META_ROOT = "com.kafianet.privategame.ROOT";
    private static final String CHANNEL_ID = "cnph_private_game_transfer";
    private static final int NOTIFICATION_ID = 43862;
    private static final long MAX_FILE_BYTES = 200L * 1024L * 1024L * 1024L;
    private static final long MAX_BATCH_BYTES = 1024L * 1024L * 1024L * 1024L;
    private static final int MAX_BATCH_FILES = 250000;
    private static final int MAX_METADATA_BYTES = 65536;
    private static final int BATCH_BUFFER_BYTES = 8 * 1024 * 1024;
    private static final int ARCHIVE_BUFFER_BYTES = 4 * 1024 * 1024;
    private static final String ARCHIVE_STAGING_DIRECTORY = "._cnph_fc27_archives";
    private static final String ARCHIVE_FORMAT = "CNPH_FC27_STORED_ARCHIVE_V1";

    private final ExecutorService clients = Executors.newFixedThreadPool(2);
    private final ExecutorService archiveWorker = Executors.newSingleThreadExecutor();
    private final AtomicBoolean archiveUnpackRunning = new AtomicBoolean(false);
    private final Map<String, Integer> batchProgress = new ConcurrentHashMap<>();
    private volatile boolean running;
    private volatile ServerSocket serverSocket;
    private volatile Thread serverThread;
    private volatile String sessionToken = "";
    private volatile PowerManager.WakeLock wakeLock;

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
            stopSelfResult(startId);
            return START_NOT_STICKY;
        }

        String token = intent == null ? "" : intent.getStringExtra("token");
        if (token == null || token.length() < 24 || token.length() > 160) {
            stopSelfResult(startId);
            return START_NOT_STICKY;
        }

        sessionToken = token;
        startForeground(NOTIFICATION_ID, notification("تهيئة قناة النقل الخاصة..."));
        acquireWakeLock();
        synchronized (this) {
            if (running && serverThread != null && serverThread.isAlive()) {
                updateNotification("قناة النقل الخاصة جاهزة");
                return START_NOT_STICKY;
            }
            running = true;
            Thread worker = new Thread(new Runnable() {
                @Override
                public void run() {
                    runServer();
                }
            }, "CNPH-Private-Game-Receiver");
            worker.setDaemon(true);
            serverThread = worker;
            worker.start();
        }
        return START_NOT_STICKY;
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    @Override
    public void onDestroy() {
        stopReceiver();
        clients.shutdownNow();
        archiveWorker.shutdownNow();
        super.onDestroy();
    }

    private void runServer() {
        ServerSocket local = null;
        try {
            local = new ServerSocket();
            local.setReuseAddress(true);
            local.bind(new InetSocketAddress(
                    InetAddress.getByName("127.0.0.1"), PORT
            ), 8);
            synchronized (this) {
                if (!running || serverThread != Thread.currentThread()) {
                    local.close();
                    return;
                }
                serverSocket = local;
            }
            updateNotification("قناة النقل الخاصة جاهزة");
            while (running && serverThread == Thread.currentThread()) {
                Socket socket = local.accept();
                try {
                    socket.setReceiveBufferSize(BATCH_BUFFER_BYTES);
                    socket.setTcpNoDelay(true);
                } catch (IOException tuningError) {
                    Log.w(TAG, "Could not tune receiver socket buffers: "
                            + safeMessage(tuningError));
                }
                socket.setSoTimeout(4 * 60 * 60 * 1000);
                try {
                    clients.execute(new Runnable() {
                        @Override
                        public void run() {
                            handleClient(socket);
                        }
                    });
                } catch (RuntimeException rejected) {
                    try { socket.close(); } catch (IOException ignored) { }
                }
            }
        } catch (IOException error) {
            Log.e(TAG, "Receiver server socket failed: " + safeMessage(error), error);
            if (running) updateNotification("تعذر فتح قناة النقل: " + safeMessage(error));
        } finally {
            synchronized (this) {
                if (serverThread == Thread.currentThread()) {
                    serverThread = null;
                    serverSocket = null;
                    running = false;
                }
            }
            if (local != null) {
                try { local.close(); } catch (IOException ignored) { }
            }
        }
    }

    private void handleClient(Socket socket) {
        File partial = null;
        OutputStream responseOutput = null;
        try {
            InputStream input = socket.getInputStream();
            OutputStream output = socket.getOutputStream();
            responseOutput = output;
            String requestLine = readLine(input);
            if (requestLine == null) {
                respond(output, 400, error("Empty request"));
                return;
            }
            String[] request = requestLine.trim().split("\\s+");
            if (request.length != 3) {
                respond(output, 400, error("Bad request"));
                return;
            }
            String method = request[0].toUpperCase(Locale.ROOT);
            String target = request[1];
            Map<String, String> headers = readHeaders(input);
            if (!authorised(headers.get("x-cnph-token"))) {
                respond(output, 403, error("Private receiver authentication failed"));
                return;
            }

            String route = target.split("\\?", 2)[0];
            if ("GET".equals(method) && "/health".equals(route)) {
                respond(output, 200, health().toString());
                return;
            }
            if ("GET".equals(method) && "/batch/status".equals(route)) {
                Map<String, String> statusQuery = parseQuery(target);
                String transferId = statusQuery.get("transfer_id");
                if (transferId == null || transferId.trim().isEmpty()) {
                    respond(output, 400, error("Missing transfer ID for batch status"));
                    return;
                }
                JSONObject checkpoint = new JSONObject();
                checkpoint.put("ok", true);
                Integer lastCompleted = batchProgress.get(transferId);
                checkpoint.put("last_completed_file_index",
                        lastCompleted == null ? 0 : lastCompleted);
                respond(output, 200, checkpoint.toString());
                return;
            }
            if ("POST".equals(method) && "/batch".equals(route)) {
                handleBatch(input, output, headers);
                return;
            }
            if ("POST".equals(method) && "/archives/unpack/start".equals(route)) {
                Map<String, String> archiveQuery = parseQuery(target);
                String archiveId = archiveQuery.get("id");
                if (archiveId == null || !archiveId.matches("[0-9a-f]{24}")) {
                    respond(output, 400, error("Invalid FIFA archive transfer ID"));
                    return;
                }
                File root = receiverRoot();
                File archiveFolder = getArchiveFolder(root, archiveId);
                File[] pendingArchives = listPendingArchives(archiveFolder);
                if (pendingArchives.length == 0) {
                    respond(output, 404, error("No FIFA archives are ready to unpack"));
                    return;
                }
                if (!archiveUnpackRunning.compareAndSet(false, true)) {
                    respond(output, 409, error("FIFA archive unpack is already running"));
                    return;
                }
                JSONObject accepted = new JSONObject();
                accepted.put("ok", true);
                accepted.put("started", true);
                accepted.put("archives", pendingArchives.length);
                accepted.put("root", root.getAbsolutePath());
                archiveWorker.execute(new Runnable() {
                    @Override
                    public void run() {
                        unpackFifaArchives(archiveFolder, root, archiveId);
                    }
                });
                respond(output, 202, accepted.toString());
                return;
            }
            Map<String, String> query = parseQuery(target);
            String relativePath = query.get("path");
            if (relativePath == null || relativePath.isEmpty()) {
                respond(output, 400, error("Missing relative path"));
                return;
            }
            File destination = resolveDestination(relativePath);
            if (destination == null) {
                respond(output, 400, error("Unsafe destination path"));
                return;
            }

            if ("GET".equals(method) && "/tree/summary".equals(route)) {
                if (!destination.isDirectory()) {
                    respond(output, 404, error("Private game directory does not exist"));
                    return;
                }
                long[] totals = new long[] {0L, 0L};
                summarizeTree(destination, totals);
                JSONObject summary = new JSONObject();
                summary.put("ok", true);
                summary.put("files", totals[0]);
                summary.put("bytes", totals[1]);
                summary.put("path", destination.getAbsolutePath());
                respond(output, 200, summary.toString());
                return;
            }

            if ("DELETE".equals(method) && "/file".equals(route)) {
                boolean deleted = !destination.exists() || (destination.isFile() && destination.delete());
                JSONObject result = new JSONObject();
                result.put("ok", deleted);
                result.put("deleted", deleted && !destination.exists());
                result.put("path", destination.getAbsolutePath());
                if (!deleted) result.put("error", "Could not delete private game input file");
                respond(output, deleted ? 200 : 500, result.toString());
                return;
            }

            if ("GET".equals(method) && "/upload/check".equals(route)) {
                File parent = destination.getParentFile();
                if (parent != null && !parent.exists() && !parent.mkdirs()) {
                    respond(output, 500, error("Cannot create destination directory"));
                    return;
                }
                JSONObject payload = new JSONObject();
                payload.put("ok", true);
                payload.put("exists", destination.isFile());
                payload.put("size", destination.isFile() ? destination.length() : 0L);
                payload.put("last_modified_ms", destination.isFile() ? destination.lastModified() : 0L);
                payload.put("free_bytes", parent == null ? 0L : parent.getUsableSpace());
                payload.put("path", destination.getAbsolutePath());
                respond(output, 200, payload.toString());
                return;
            }

            if (!"POST".equals(method) || !"/upload".equals(route)) {
                respond(output, 404, error("Unknown endpoint"));
                return;
            }

            long length = parseLength(headers.get("content-length"));
            if (length < 0 || length > MAX_FILE_BYTES) {
                respond(output, 413, error("File size is outside the allowed range"));
                return;
            }
            if ("chunked".equalsIgnoreCase(headers.get("transfer-encoding"))) {
                respond(output, 501, error("Chunked uploads are not supported"));
                return;
            }

            File parent = destination.getParentFile();
            if (parent == null || (!parent.exists() && !parent.mkdirs())) {
                respond(output, 500, error("Cannot create destination directory"));
                return;
            }
            if (destination.exists() && !destination.isFile()) {
                respond(output, 409, error("A directory already exists at the destination file path."));
                return;
            }
            if (parent.getUsableSpace() < length) {
                JSONObject noSpace = new JSONObject();
                noSpace.put("ok", false);
                noSpace.put("code", "INSUFFICIENT_STORAGE");
                noSpace.put("error", "Not enough free space");
                respond(output, 507, noSpace.toString());
                return;
            }

            String fileIndex = headers.get("x-cnph-transfer-file-index");
            String fileCount = headers.get("x-cnph-transfer-file-count");
            updateNotification("استقبال " + destination.getName()
                    + (fileIndex == null ? "" : " (" + fileIndex + "/" + fileCount + ")"));

            partial = new File(parent,
                    "." + destination.getName() + "." + UUID.randomUUID() + ".cnph-part");
            long copied;
            try (FileOutputStream file = new FileOutputStream(partial, false)) {
                copied = copyExactly(input, file, length);
                // Closing the stream flushes userspace buffers; no per-file fsync.
            }
            boolean replaced = destination.exists();
            if (!replaceFile(partial, destination)) {
                throw new IOException("Could not atomically replace received game file");
            }
            partial = null;

            JSONObject accepted = new JSONObject();
            accepted.put("ok", true);
            accepted.put("skipped", false);
            accepted.put("replaced", replaced);
            accepted.put("name", destination.getName());
            accepted.put("bytes", copied);
            accepted.put("size", destination.length());
            accepted.put("path", destination.getAbsolutePath());
            respond(output, 201, accepted.toString());
            updateNotification("اكتمل استقبال " + destination.getName());
        } catch (Exception error) {
            Log.e(TAG, "Receiver request failed: " + error.getClass().getSimpleName()
                    + ": " + safeMessage(error), error);
            if (partial != null && partial.exists()) {
                //noinspection ResultOfMethodCallIgnored
                partial.delete();
            }
            try {
                if (responseOutput != null) {
                    respond(responseOutput, error instanceof SecurityException ? 403
                            : error instanceof IllegalArgumentException ? 400 : 500,
                            error(safeMessage(error)));
                }
            } catch (Exception ignored) { }
        } finally {
            try { socket.close(); } catch (IOException ignored) { }
        }
    }


    private void handleBatch(InputStream input, OutputStream output,
                             Map<String, String> headers) throws Exception {
        if ("chunked".equalsIgnoreCase(headers.get("transfer-encoding"))) {
            respond(output, 501, error("Chunked batch uploads are not supported"));
            return;
        }
        long bodyLength = parseLength(headers.get("content-length"));
        long fileCountValue = parseLength(headers.get("x-cnph-batch-file-count"));
        long overallFileCount = parseLength(headers.get("x-cnph-transfer-file-count"));
        long totalFileBytes = parseLength(headers.get("x-cnph-transfer-total-bytes"));
        long batchFileBytes = parseLength(headers.get("x-cnph-batch-bytes"));
        if (bodyLength < 1L || bodyLength > MAX_BATCH_BYTES
                || fileCountValue < 1L || fileCountValue > MAX_BATCH_FILES
                || totalFileBytes < 0L || batchFileBytes < 0L) {
            respond(output, 413, error("Batch size or file count is outside the allowed range"));
            return;
        }

        if (overallFileCount < 1L) overallFileCount = fileCountValue;
        int fileCount = (int) fileCountValue;
        String transferId = headers.get("x-cnph-transfer-id");
        if (transferId == null || transferId.trim().isEmpty()) {
            respond(output, 400, error("Missing transfer ID for batch checkpoint"));
            return;
        }
        File root = receiverRoot();
        Set<String> preparedParentPaths = new HashSet<>();
        byte[] copyBuffer = new byte[BATCH_BUFFER_BYTES];
        long consumed = 0L;
        long copiedBytes = 0L;
        int replacedFiles = 0;
        long batchStartedAtNanos = System.nanoTime();

        for (int index = 1; index <= fileCount; index++) {
            int pathLength = readInt32(input);
            long fileLength = readInt64(input);
            int displayIndex = readInt32(input);
            consumed += 16L;
            if (pathLength < 1 || pathLength > MAX_METADATA_BYTES
                    || consumed + pathLength > bodyLength) {
                throw new IOException("Invalid private game batch path header");
            }
            byte[] pathBytes = new byte[pathLength];
            readExactly(input, pathBytes, pathLength);
            consumed += pathLength;
            String relativePath = new String(pathBytes, StandardCharsets.UTF_8);
            if (fileLength < 0L || fileLength > MAX_FILE_BYTES
                    || consumed + fileLength > bodyLength) {
                respond(output, 413, error("A batch file size is outside the allowed range"));
                return;
            }

            File destination = resolveDestination(relativePath, root);
            if (destination == null) {
                respond(output, 400, error("Unsafe destination path in batch"));
                return;
            }
            File parent = destination.getParentFile();
            if (parent == null) {
                respond(output, 500, error("Cannot create batch destination directory"));
                return;
            }
            String parentPath = parent.getPath();
            if (!preparedParentPaths.contains(parentPath)) {
                if ((!parent.exists() && !parent.mkdirs()) || !parent.isDirectory()) {
                    respond(output, 500, error("Cannot create batch destination directory"));
                    return;
                }
                preparedParentPaths.add(parentPath);
            }
            boolean replacing = destination.exists();
            if (replacing && !destination.isFile()) {
                respond(output, 409, error("A directory already exists at a batch file destination"));
                return;
            }
            String displayName = destination.getName();
            if (index == 1 || index % 1000 == 0 || index == fileCount) {
                updateNotification("استقبال " + displayName
                        + " (" + displayIndex + "/" + overallFileCount + ")");
            }

            File partial = new File(parent,
                    "." + destination.getName() + "." + UUID.randomUUID() + ".cnph-part");
            boolean completed = false;
            try {
                long copied;
                try (FileOutputStream file = new FileOutputStream(partial, false)) {
                    copied = copyExactly(input, file, fileLength, copyBuffer);
                }
                consumed += copied;
                copiedBytes += copied;
                if (!replaceFile(partial, destination)) {
                    throw new IOException("Could not atomically replace batch file: " + destination.getName());
                }
                if (replacing) replacedFiles++;
                Integer previousIndex = batchProgress.get(transferId);
                if (previousIndex == null || displayIndex > previousIndex) {
                    batchProgress.put(transferId, displayIndex);
                }
                completed = true;
            } finally {
                if (!completed && partial.exists()) {
                    //noinspection ResultOfMethodCallIgnored
                    partial.delete();
                }
            }
        }

        if (consumed != bodyLength || copiedBytes != batchFileBytes
                || copiedBytes > totalFileBytes) {
            throw new IOException("Private game batch framing or byte totals did not match");
        }
        JSONObject accepted = new JSONObject();
        accepted.put("ok", true);
        accepted.put("files", fileCount);
        accepted.put("bytes", copiedBytes);
        accepted.put("replaced", replacedFiles);
        accepted.put("path", root.getAbsolutePath());
        respond(output, 201, accepted.toString());
        updateNotification("اكتمل استقبال " + fileCount + " ملف");
        long elapsedNanos = Math.max(1L, System.nanoTime() - batchStartedAtNanos);
        long elapsedMillis = elapsedNanos / 1_000_000L;
        double averageMiBPerSecond = copiedBytes * 1_000_000_000.0
                / elapsedNanos / (1024.0 * 1024.0);
        Log.i(TAG, "Batch accepted transfer=" + transferId + " files=" + fileCount
                + " bytes=" + copiedBytes + " elapsed_ms=" + elapsedMillis
                + " avg_MiB_s=" + String.format(Locale.ROOT, "%.2f", averageMiBPerSecond)
                + " replaced=" + replacedFiles + " root=" + root.getAbsolutePath());
    }



    private File getArchiveFolder(File root, String archiveId) throws IOException {
        File staging = new File(root, ARCHIVE_STAGING_DIRECTORY).getCanonicalFile();
        File folder = new File(staging, archiveId).getCanonicalFile();
        String prefix = staging.getPath() + File.separator;
        if (!folder.getPath().startsWith(prefix)) {
            throw new SecurityException("FIFA archive folder escaped its staging root");
        }
        return folder;
    }

    private static File[] listPendingArchives(File folder) throws IOException {
        if (!folder.isDirectory()) return new File[0];
        File[] archives = folder.listFiles(new java.io.FilenameFilter() {
            @Override
            public boolean accept(File directory, String name) {
                return name.matches("archive-[0-9]{6}\\.zip");
            }
        });
        if (archives == null) throw new IOException("Cannot enumerate FIFA archive inbox");
        Arrays.sort(archives, new Comparator<File>() {
            @Override
            public int compare(File left, File right) {
                return left.getName().compareTo(right.getName());
            }
        });
        return archives;
    }

    private void unpackFifaArchives(File folder, File root, String archiveId) {
        try {
            File[] archives = listPendingArchives(folder);
            if (archives.length == 0) throw new IOException("No FIFA archives remain in the inbox");
            for (int index = 0; index < archives.length; index++) {
                File archive = archives[index];
                updateNotification("فك أرشيف FIFA " + (index + 1) + "/" + archives.length);
                extractOneFifaArchive(archive, root);
                if (!archive.delete()) {
                    throw new IOException("Could not delete completed FIFA archive: " + archive.getName());
                }
                updateNotification("اكتمل فك وحذف أرشيف FIFA " + (index + 1) + "/" + archives.length);
            }

            File[] remaining = folder.listFiles();
            if (remaining != null && remaining.length == 0) {
                //noinspection ResultOfMethodCallIgnored
                folder.delete();
                File staging = folder.getParentFile();
                if (staging != null) {
                    File[] stagedTransfers = staging.listFiles();
                    if (stagedTransfers != null && stagedTransfers.length == 0) {
                        //noinspection ResultOfMethodCallIgnored
                        staging.delete();
                    }
                }
            }
            Log.i(TAG, "FIFA archive unpack complete id=" + archiveId
                    + " root=" + root.getAbsolutePath());
            updateNotification("اكتمل فك جميع أرشيفات FIFA وحذفها. يمكنك فصل الهاتف وفتح اللعبة.");
            archiveUnpackRunning.set(false);
            stopReceiver();
            stopSelf();
        } catch (Exception error) {
            archiveUnpackRunning.set(false);
            Log.e(TAG, "FIFA archive unpack failed id=" + archiveId + ": "
                    + safeMessage(error), error);
            updateNotification("توقف فك FIFA؛ بقي الأرشيف غير المكتمل ولم يُحذف: "
                    + safeMessage(error));
        }
    }

    private void extractOneFifaArchive(File archiveFile, File root) throws Exception {
        try (ZipFile archive = new ZipFile(archiveFile)) {
            ZipEntry manifestEntry = archive.getEntry("manifest.json");
            if (manifestEntry == null) {
                throw new IOException("FIFA archive has no manifest.json: " + archiveFile.getName());
            }
            JSONObject manifest;
            try (InputStream manifestInput = archive.getInputStream(manifestEntry);
                 ByteArrayOutputStream manifestBytes = new ByteArrayOutputStream()) {
                byte[] metadataBuffer = new byte[64 * 1024];
                int read;
                while ((read = manifestInput.read(metadataBuffer)) != -1) {
                    manifestBytes.write(metadataBuffer, 0, read);
                    if (manifestBytes.size() > 8 * 1024 * 1024) {
                        throw new IOException("FIFA archive manifest is unexpectedly large");
                    }
                }
                manifest = new JSONObject(new String(
                        manifestBytes.toByteArray(), StandardCharsets.UTF_8));
            }
            if (!ARCHIVE_FORMAT.equals(manifest.optString("format"))) {
                throw new IOException("Unsupported FIFA archive format: " + archiveFile.getName());
            }

            JSONArray entries = manifest.getJSONArray("entries");
            byte[] buffer = new byte[ARCHIVE_BUFFER_BYTES];
            for (int index = 0; index < entries.length(); index++) {
                JSONObject item = entries.getJSONObject(index);
                String relativePath = item.getString("path");
                String payloadName = item.getString("payload");
                File destination = resolveDestination(relativePath, root);
                if (destination == null) {
                    throw new SecurityException("Unsafe FIFA archive destination: " + relativePath);
                }
                File parent = destination.getParentFile();
                if (parent == null || (!parent.exists() && !parent.mkdirs())) {
                    throw new IOException("Cannot create FIFA destination folder: " + relativePath);
                }
                ZipEntry payloadEntry = archive.getEntry(payloadName);
                if (payloadEntry == null) {
                    throw new IOException("FIFA archive payload is missing: " + payloadName);
                }

                // Direct overwrite: no destination scan, no hash pass, no temp file, no comparison.
                try (InputStream input = archive.getInputStream(payloadEntry);
                     FileOutputStream output = new FileOutputStream(destination, false)) {
                    int count;
                    while ((count = input.read(buffer)) != -1) {
                        output.write(buffer, 0, count);
                    }
                }
            }
        }
    }

    private static boolean replaceFile(File partial, File destination) {
        if (!destination.exists()) return partial.renameTo(destination);
        if (!destination.isFile()) return false;
        if (partial.renameTo(destination)) return true;

        File backup = new File(destination.getParentFile(),
                "." + destination.getName() + "." + UUID.randomUUID() + ".cnph-backup");
        if (!destination.renameTo(backup)) return false;
        if (partial.renameTo(destination)) {
            //noinspection ResultOfMethodCallIgnored
            backup.delete();
            return true;
        }
        //noinspection ResultOfMethodCallIgnored
        backup.renameTo(destination);
        return false;
    }

    private JSONObject health() throws Exception {
        File root = receiverRoot();
        JSONObject payload = new JSONObject();
        payload.put("ok", true);
        payload.put("service", "CN PlayHub Private Game Receiver");
        payload.put("protocol", 1);
        payload.put("package", getPackageName());
        payload.put("root", root.getAbsolutePath());
        payload.put("port", PORT);
        payload.put("storage_ready", root.isDirectory() && root.canWrite());
        return payload;
    }

    private File receiverRoot() throws Exception {
        ApplicationInfo info = getPackageManager().getApplicationInfo(
                getPackageName(), PackageManager.GET_META_DATA
        );
        String configured = info.metaData == null ? null
                : info.metaData.getString(META_ROOT);
        if ("shared:AndUnpr".equals(configured)) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.M
                    && checkSelfPermission("android.permission.WRITE_EXTERNAL_STORAGE")
                    != PackageManager.PERMISSION_GRANTED) {
                throw new SecurityException("WRITE_EXTERNAL_STORAGE is not granted");
            }
            if (!Environment.MEDIA_MOUNTED.equals(Environment.getExternalStorageState())) {
                throw new IOException("Shared external storage is not mounted");
            }
            File externalRoot = Environment.getExternalStorageDirectory().getCanonicalFile();
            File root = new File(externalRoot, "AndUnpr").getCanonicalFile();
            String expected = externalRoot.getPath() + File.separator + "AndUnpr";
            if (!root.getPath().equals(expected)
                    || !"/storage/emulated/0/AndUnpr".equals(root.getPath())) {
                throw new SecurityException("FIFA shared receiver root is not the original AndUnpr path");
            }
            if (!root.exists() && !root.mkdirs()) {
                throw new IOException("Cannot create AndUnpr receiver root");
            }
            if (!root.isDirectory() || !root.canWrite()) {
                throw new IOException("AndUnpr receiver root is not writable");
            }
            return root;
        }

        if (configured == null || configured.trim().isEmpty()
                || configured.startsWith("/") || configured.contains("\\")
                || configured.contains("..")) {
            throw new SecurityException("Private receiver root is not configured safely");
        }
        File root = new File(getFilesDir(), configured).getCanonicalFile();
        String base = getFilesDir().getCanonicalPath() + File.separator;
        if (!root.getPath().startsWith(base) || root.getPath().equals(getFilesDir().getCanonicalPath())) {
            throw new SecurityException("Private receiver root escaped app storage");
        }
        if (!root.exists() && !root.mkdirs()) {
            throw new IOException("Cannot create private receiver root");
        }
        if (!root.isDirectory()) throw new IOException("Private receiver root is not a directory");
        return root;
    }

    private File resolveDestination(String value) {
        try {
            return resolveDestination(value, receiverRoot());
        } catch (Exception error) {
            return null;
        }
    }

    private File resolveDestination(String value, File root) {
        try {
            String normalized = value.replace('\\', '/');
            if (root == null || normalized.startsWith("/") || normalized.indexOf('\0') >= 0) {
                return null;
            }
            String[] segments = normalized.split("/");
            for (String part : segments) {
                if (part.isEmpty() || ".".equals(part) || "..".equals(part)
                        || part.indexOf(':') >= 0) return null;
            }
            File destination = new File(root, normalized).getCanonicalFile();
            // receiverRoot() already returned a canonical root; avoid canonicalizing it per file.
            String prefix = root.getPath() + File.separator;
            if (!destination.getPath().startsWith(prefix)) return null;
            return destination;
        } catch (Exception error) {
            return null;
        }
    }


    private static void summarizeTree(File directory, long[] totals) throws IOException {
        File[] entries = directory.listFiles();
        if (entries == null) throw new IOException("Cannot enumerate private game directory");
        for (File entry : entries) {
            if (entry.isDirectory()) {
                summarizeTree(entry, totals);
            } else if (entry.isFile() && !entry.getName().endsWith(".cnph-part")) {
                totals[0]++;
                totals[1] += entry.length();
            }
        }
    }

    private boolean authorised(String supplied) {
        if (supplied == null) return false;
        byte[] expected = sessionToken.getBytes(StandardCharsets.UTF_8);
        byte[] actual = supplied.getBytes(StandardCharsets.UTF_8);
        return expected.length >= 24 && MessageDigest.isEqual(expected, actual);
    }

    private static Map<String, String> parseQuery(String target) throws Exception {
        Map<String, String> values = new HashMap<>();
        int mark = target.indexOf('?');
        if (mark < 0 || mark + 1 >= target.length()) return values;
        for (String pair : target.substring(mark + 1).split("&")) {
            int equals = pair.indexOf('=');
            String key = URLDecoder.decode(equals < 0 ? pair : pair.substring(0, equals), "UTF-8");
            String value = URLDecoder.decode(equals < 0 ? "" : pair.substring(equals + 1), "UTF-8");
            values.put(key, value);
        }
        return values;
    }


    private static Map<String, String> readHeaders(InputStream input) throws IOException {
        Map<String, String> headers = new HashMap<>();
        for (int count = 0; count < 100; count++) {
            String line = readLine(input);
            if (line == null || line.isEmpty()) break;
            int colon = line.indexOf(':');
            if (colon <= 0) continue;
            headers.put(line.substring(0, colon).trim().toLowerCase(Locale.ROOT),
                    line.substring(colon + 1).trim());
        }
        return headers;
    }

    private static String readLine(InputStream input) throws IOException {
        ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        int value;
        boolean carriage = false;
        while ((value = input.read()) != -1) {
            if (value == '\n') break;
            if (value != '\r') bytes.write(value);
            if (bytes.size() > 16384) throw new IOException("HTTP header line too long");
            carriage = value == '\r';
        }
        if (value == -1 && bytes.size() == 0 && !carriage) return null;
        return new String(bytes.toByteArray(), StandardCharsets.US_ASCII).trim();
    }

    private static long parseLength(String value) {
        if (value == null) return -1L;
        try {
            long parsed = Long.parseLong(value.trim());
            return parsed < 0 ? -1L : parsed;
        } catch (NumberFormatException invalid) {
            return -1L;
        }
    }

    private static int readInt32(InputStream input) throws IOException {
        int a = input.read();
        int b = input.read();
        int c = input.read();
        int d = input.read();
        if ((a | b | c | d) < 0) throw new IOException("Connection closed inside batch frame header");
        return ((a & 0xff) << 24) | ((b & 0xff) << 16)
                | ((c & 0xff) << 8) | (d & 0xff);
    }


    private static long readInt64(InputStream input) throws IOException {
        long high = ((long) readInt32(input)) & 0xffffffffL;
        long low = ((long) readInt32(input)) & 0xffffffffL;
        return (high << 32) | low;
    }

    private static void readExactly(InputStream input, byte[] buffer, int length)
            throws IOException {
        int offset = 0;
        while (offset < length) {
            int count = input.read(buffer, offset, length - offset);
            if (count < 0) throw new IOException("Connection closed inside batch metadata");
            if (count == 0) continue;
            offset += count;
        }
    }

    private static long copyExactly(InputStream input, OutputStream output, long length)
            throws IOException {
        return copyExactly(input, output, length, new byte[1024 * 1024]);
    }

    private static long copyExactly(InputStream input, OutputStream output, long length,
                                    byte[] buffer) throws IOException {
        long remaining = length;
        while (remaining > 0) {
            int count = input.read(buffer, 0, (int) Math.min(buffer.length, remaining));
            if (count < 0) throw new IOException("Connection closed before file was complete");
            if (count == 0) continue;
            output.write(buffer, 0, count);
            remaining -= count;
        }
        return length;
    }

    private static void drainExactly(InputStream input, long length) throws IOException {
        byte[] buffer = new byte[64 * 1024];
        long remaining = length;
        while (remaining > 0) {
            int count = input.read(buffer, 0, (int) Math.min(buffer.length, remaining));
            if (count < 0) throw new IOException("Connection closed while skipping existing file");
            if (count == 0) continue;
            remaining -= count;
        }
    }

    private static void respond(OutputStream output, int status, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        String reason = status == 200 ? "OK" : status == 201 ? "Created"
                : status == 202 ? "Accepted"
                : status == 400 ? "Bad Request" : status == 403 ? "Forbidden"
                : status == 404 ? "Not Found" : status == 409 ? "Conflict"
                : status == 413 ? "Payload Too Large" : status == 501 ? "Not Implemented"
                : status == 507 ? "Insufficient Storage" : "Internal Server Error";
        String headers = "HTTP/1.1 " + status + " " + reason + "\r\n"
                + "Content-Type: application/json; charset=utf-8\r\n"
                + "Content-Length: " + bytes.length + "\r\n"
                + "Connection: close\r\n\r\n";
        output.write(headers.getBytes(StandardCharsets.US_ASCII));
        output.write(bytes);
        output.flush();
    }

    private static String error(String message) {
        JSONObject payload = new JSONObject();
        try {
            payload.put("ok", false);
            payload.put("error", message == null ? "Unknown error" : message);
        } catch (Exception ignored) { }
        return payload.toString();
    }

    private static String safeMessage(Throwable error) {
        String value = error == null ? "" : error.getMessage();
        return value == null || value.trim().isEmpty()
                ? (error == null ? "Unknown error" : error.getClass().getSimpleName())
                : value;
    }

    private void createNotificationChannel() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        NotificationManager manager = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager == null) return;
        NotificationChannel channel = new NotificationChannel(
                CHANNEL_ID, "Private game file transfer",
                NotificationManager.IMPORTANCE_LOW
        );
        channel.setDescription("File transfer directly into protected game storage");
        manager.createNotificationChannel(channel);
    }

    private Notification notification(String detail) {
        Notification.Builder builder = Build.VERSION.SDK_INT >= Build.VERSION_CODES.O
                ? new Notification.Builder(this, CHANNEL_ID)
                : new Notification.Builder(this);
        builder.setSmallIcon(android.R.drawable.stat_sys_download)
                .setContentTitle("CN PlayHub")
                .setContentText(detail)
                .setOngoing(true)
                .setOnlyAlertOnce(true);
        return builder.build();
    }

    private void updateNotification(String detail) {
        NotificationManager manager = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager != null) {
            manager.notify(NOTIFICATION_ID, notification(detail));
        }
    }

    private void acquireWakeLock() {
        try {
            PowerManager manager = (PowerManager) getSystemService(Context.POWER_SERVICE);
            if (manager == null) return;
            PowerManager.WakeLock lock = manager.newWakeLock(
                    PowerManager.PARTIAL_WAKE_LOCK,
                    getPackageName() + ":CNPHPrivateGameTransfer"
            );
            lock.acquire(8L * 60L * 60L * 1000L);
            wakeLock = lock;
        } catch (RuntimeException ignored) { }
    }

    private synchronized void stopReceiver() {
        running = false;
        ServerSocket local = serverSocket;
        serverSocket = null;
        if (local != null) {
            try { local.close(); } catch (IOException ignored) { }
        }
        sessionToken = "";
        PowerManager.WakeLock lock = wakeLock;
        wakeLock = null;
        if (lock != null && lock.isHeld()) {
            try { lock.release(); } catch (RuntimeException ignored) { }
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.N) {
            stopForeground(STOP_FOREGROUND_REMOVE);
        } else {
            stopForeground(true);
        }
        // Explicitly cancel the fixed notification ID as a defensive cleanup
        // for Android versions that briefly retain an ongoing FGS notification.
        NotificationManager manager = (NotificationManager) getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager != null) {
            manager.cancel(NOTIFICATION_ID);
        }
    }
}