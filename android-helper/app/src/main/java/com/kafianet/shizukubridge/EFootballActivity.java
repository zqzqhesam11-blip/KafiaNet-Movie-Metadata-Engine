package com.kafianet.shizukubridge;

import android.app.Activity;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.database.Cursor;
import android.net.Uri;
import android.os.Bundle;
import android.provider.DocumentsContract;
import android.provider.DocumentsContract.Document;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.EOFException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

public final class EFootballActivity extends Activity {
    private static final int REQUEST_TREE = 8107;
    private static final int SERVER_PORT = 18766;
    private static final String PREFS = "efootball_saf";
    private static final String PREF_TREE_URI = "tree_uri";
    private static final String JOB_PREFS = "efootball_saf_transfer";
    private static final String EXPECTED_PROVIDER_AUTHORITY = "com.ziru.official.MTDataFilesProvider";

    private final ExecutorService workers = Executors.newCachedThreadPool();
    private volatile ServerSocket serverSocket;
    private volatile Uri treeUri;
    private volatile boolean probePassed = false;
    private volatile String rootDisplayName = "";
    private volatile String sessionToken = "";
    private volatile String activeJob = "";
    private volatile int expectedFiles = 0;
    private volatile int copiedFiles = 0;
    private volatile int skippedFiles = 0;
    private volatile long copiedBytes = 0L;
    private volatile long totalBytesExpected = 0L;
    private volatile long currentFileBytes = 0L;
    private volatile String currentFileName = "";
    private volatile String jobError = "";
    private volatile boolean syncEnabled = false;
    private volatile boolean connectionPaused = false;

    private TextView statusView;
    private TextView tokenView;
    private TextView instructionsView;
    private TextView progressTextView;
    private TextView progressDetailView;
    private ProgressBar progressBar;
    private Button chooseButton;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        BridgeKeepAliveService.startSession(this);
        sessionToken = UUID.randomUUID().toString().replace("-", "");
        readSession(getIntent());
        buildUi();
        restoreTransferState();
        startHttpServer();
        restoreTreeSelection();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        readSession(intent);
        if (treeUri != null && probePassed) {
            showStatus("تم ربط KAFIA NET CONTROL PRO. مساحة eFootball جاهزة للنسخ.");
        }
    }

    private void readSession(Intent intent) {
        if (intent == null) return;
        String supplied = intent.getStringExtra("token");
        if (supplied == null || !supplied.matches("[A-Za-z0-9_-]{32,128}")) return;
        sessionToken = supplied;
        if (tokenView != null) {
            tokenView.setText("اتصال الكمبيوتر: تم إنشاء جلسة آمنة لهذا النقل.");
        }
    }

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(28, 36, 28, 36);
        layout.setGravity(Gravity.CENTER_HORIZONTAL);

        TextView title = new TextView(this);
        title.setText("KafiaNet Assistant — مساحة eFootball");
        title.setTextSize(22);
        title.setGravity(Gravity.CENTER);
        layout.addView(title);

        instructionsView = new TextView(this);
        instructionsView.setText("اختر eFootball ثم مجلد data داخل مساحة Ziru_27.");
        instructionsView.setTextSize(17);
        instructionsView.setPadding(0, 24, 0, 24);
        instructionsView.setGravity(Gravity.CENTER);
        layout.addView(instructionsView);

        chooseButton = new Button(this);
        chooseButton.setText("اختيار مجلد data داخل مساحة eFootball");
        chooseButton.setOnClickListener(v -> chooseTree());
        layout.addView(chooseButton);

        tokenView = new TextView(this);
        tokenView.setVisibility(View.GONE);
        layout.addView(tokenView);

        statusView = new TextView(this);
        statusView.setTextSize(14);
        statusView.setPadding(0, 16, 0, 12);
        layout.addView(statusView);

        progressBar = new ProgressBar(
                this, null, android.R.attr.progressBarStyleHorizontal
        );
        progressBar.setMax(100);
        progressBar.setProgress(0);
        progressBar.setVisibility(View.GONE);
        LinearLayout.LayoutParams progressParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 18
        );
        progressParams.topMargin = 30;
        layout.addView(progressBar, progressParams);

        progressTextView = new TextView(this);
        progressTextView.setTextSize(24);
        progressTextView.setGravity(Gravity.CENTER);
        progressTextView.setVisibility(View.GONE);
        layout.addView(progressTextView);

        progressDetailView = new TextView(this);
        progressDetailView.setTextSize(14);
        progressDetailView.setGravity(Gravity.CENTER);
        progressDetailView.setVisibility(View.GONE);
        layout.addView(progressDetailView);

        scroll.addView(layout);
        setContentView(scroll);
        tokenView.setText("");
        showStatus("اختر مجلد data على الهاتف.");
    }

    private void showStatus(String message) {
        runOnUiThread(() -> {
            if (statusView != null && statusView.getVisibility() == View.VISIBLE) {
                statusView.setText(message);
            }
        });
    }

    private void showTransferUi() {
        runOnUiThread(() -> {
            if (instructionsView != null) instructionsView.setVisibility(View.GONE);
            if (chooseButton != null) chooseButton.setVisibility(View.GONE);
            if (tokenView != null) tokenView.setVisibility(View.GONE);
            if (statusView != null) statusView.setVisibility(View.GONE);
            if (progressBar != null) progressBar.setVisibility(View.VISIBLE);
            if (progressTextView != null) progressTextView.setVisibility(View.VISIBLE);
            if (progressDetailView != null) progressDetailView.setVisibility(View.VISIBLE);
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            updateProgressUi();
        });
    }

    private String formatBytes(long value) {
        double amount = Math.max(0L, value);
        if (amount >= 1024.0 * 1024.0 * 1024.0) {
            return String.format(Locale.ROOT, "%.1f GB", amount / (1024.0 * 1024.0 * 1024.0));
        }
        if (amount >= 1024.0 * 1024.0) {
            return String.format(Locale.ROOT, "%.1f MB", amount / (1024.0 * 1024.0));
        }
        return String.format(Locale.ROOT, "%.0f KB", amount / 1024.0);
    }

    private JSONObject progressSnapshot() throws Exception {
        long total = Math.max(0L, totalBytesExpected);
        long received = Math.min(total, Math.max(0L, copiedBytes + currentFileBytes));
        int percent = total > 0 ? (int) Math.min(100L, received * 100L / total)
                : (expectedFiles > 0 ? copiedFiles * 100 / expectedFiles : 0);
        return new JSONObject()
                .put("jobId", activeJob)
                .put("copiedFiles", copiedFiles)
                .put("expectedFiles", expectedFiles)
                .put("committedBytes", copiedBytes)
                .put("currentFileBytes", currentFileBytes)
                .put("completedBytes", received)
                .put("totalBytes", total)
                .put("currentFile", currentFileName)
                .put("connectionPaused", connectionPaused)
                .put("percent", percent)
                .put("jobError", jobError);
    }

    private void updateProgressUi() {
        final long total = Math.max(0L, totalBytesExpected);
        final long received = Math.min(total, Math.max(0L, copiedBytes + currentFileBytes));
        final int percent = total > 0
                ? (int) Math.min(100L, received * 100L / total)
                : (expectedFiles > 0 ? Math.min(100, copiedFiles * 100 / expectedFiles) : 0);
        final int filesDone = copiedFiles;
        final int filesTotal = expectedFiles;
        final String detail = connectionPaused
                ? "بانتظار عودة اتصال الهاتف"
                : (filesDone + " / " + filesTotal + " ملف  •  "
                    + formatBytes(received) + " / " + formatBytes(total));
        runOnUiThread(() -> {
            if (progressBar != null) progressBar.setProgress(percent);
            if (progressTextView != null) {
                progressTextView.setText(percent + "%");
            }
            if (progressDetailView != null) {
                progressDetailView.setText(detail);
            }
        });
    }

    private void restoreTransferState() {
        SharedPreferences prefs = getSharedPreferences(JOB_PREFS, MODE_PRIVATE);
        activeJob = prefs.getString("active_job", "");
        expectedFiles = prefs.getInt("expected_files", 0);
        copiedFiles = prefs.getInt("copied_files", 0);
        skippedFiles = prefs.getInt("skipped_files", 0);
        copiedBytes = prefs.getLong("copied_bytes", 0L);
        totalBytesExpected = prefs.getLong("total_bytes", 0L);
        syncEnabled = prefs.getBoolean("sync_enabled", false);
        jobError = prefs.getString("job_error", "");
        currentFileBytes = 0L;
        currentFileName = "";
        connectionPaused = !activeJob.isEmpty();
        if (!activeJob.isEmpty()) {
            BridgeKeepAliveService.transferStarted(this, activeJob);
            showTransferUi();
        }
    }

    private void persistTransferState() {
        getSharedPreferences(JOB_PREFS, MODE_PRIVATE).edit()
                .putString("active_job", activeJob)
                .putInt("expected_files", expectedFiles)
                .putInt("copied_files", copiedFiles)
                .putInt("skipped_files", skippedFiles)
                .putLong("copied_bytes", copiedBytes)
                .putLong("total_bytes", totalBytesExpected)
                .putBoolean("sync_enabled", syncEnabled)
                .putString("job_error", jobError)
                .apply();
    }

    private void clearTransferState() {
        getSharedPreferences(JOB_PREFS, MODE_PRIVATE).edit().clear().apply();
        currentFileBytes = 0L;
        currentFileName = "";
        connectionPaused = false;
        runOnUiThread(() ->
                getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        );
    }

    private void chooseTree() {
        Intent intent = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
        intent.addFlags(
                Intent.FLAG_GRANT_READ_URI_PERMISSION
                | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
                | Intent.FLAG_GRANT_PREFIX_URI_PERMISSION
        );
        startActivityForResult(intent, REQUEST_TREE);
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode != REQUEST_TREE || resultCode != RESULT_OK || data == null) return;

        Uri selected = data.getData();
        if (selected == null) {
            showStatus("لم يتم اختيار مجلد.");
            return;
        }

        if (!EXPECTED_PROVIDER_AUTHORITY.equals(selected.getAuthority())) {
            treeUri = null;
            rootDisplayName = "";
            probePassed = false;
            getPreferences(MODE_PRIVATE).edit().remove(PREF_TREE_URI).apply();
            showStatus("المزوّد المختار ليس مساحة eFootball الخاصة بـ Ziru_27. اختر eFootball من القائمة الجانبية.");
            return;
        }

        int granted = data.getFlags()
                & (Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
        try {
            getContentResolver().takePersistableUriPermission(selected, granted);
        } catch (Throwable failure) {
            showStatus("تعذر حفظ صلاحية SAF بشكل دائم: " + failure);
            return;
        }

        treeUri = selected;
        rootDisplayName = queryDisplayName(getRootDocumentUri());
        if (!"data".equalsIgnoreCase(rootDisplayName)) {
            treeUri = null;
            rootDisplayName = "";
            probePassed = false;
            getPreferences(MODE_PRIVATE).edit().remove(PREF_TREE_URI).apply();
            showStatus(
                    "المجلد المختار اسمه: " + queryDisplayName(selected) + ". "
                    + "ارجع إلى مساحة eFootball واختر المجلد data نفسه، وليس files."
            );
            return;
        }

        getPreferences(MODE_PRIVATE).edit().putString(PREF_TREE_URI, selected.toString()).apply();
        runWriteProbe();
    }

    private void restoreTreeSelection() {
        String saved = getPreferences(MODE_PRIVATE).getString(PREF_TREE_URI, "");
        if (saved == null || saved.isEmpty()) return;
        try {
            treeUri = Uri.parse(saved);
            if (!EXPECTED_PROVIDER_AUTHORITY.equals(treeUri.getAuthority())) {
                treeUri = null;
                getPreferences(MODE_PRIVATE).edit().remove(PREF_TREE_URI).apply();
                showStatus("صلاحية التخزين المحفوظة لا تخص مزوّد Ziru_27؛ أعد اختيار مساحة eFootball.");
                return;
            }
            rootDisplayName = queryDisplayName(getRootDocumentUri());
            boolean persisted = false;
            for (android.content.UriPermission permission :
                    getContentResolver().getPersistedUriPermissions()) {
                if (permission.getUri().equals(treeUri) && permission.isWritePermission()) {
                    persisted = true;
                    break;
                }
            }
            if (persisted && "data".equalsIgnoreCase(rootDisplayName)) {
                if (!activeJob.isEmpty()) {
                    // The transfer job was restored after a reconnect. Its saved SAF grant
                    // was already validated before the transfer began; do not interrupt it
                    // with another write-probe file while resuming the current file.
                    probePassed = true;
                    return;
                }
                runWriteProbe();
            } else {
                treeUri = null;
                rootDisplayName = "";
                showStatus("صلاحية المجلد السابقة غير متاحة. أعد اختيار مجلد data.");
            }
        } catch (Throwable failure) {
            treeUri = null;
            showStatus("تعذر استعادة صلاحية المجلد: " + failure);
        }
    }

    private Uri getRootDocumentUri() {
        Uri selected = treeUri;
        if (selected == null) return null;
        String documentId = DocumentsContract.getTreeDocumentId(selected);
        return DocumentsContract.buildDocumentUriUsingTree(selected, documentId);
    }

    private String queryDisplayName(Uri documentUri) {
        if (documentUri == null) return "";
        try (Cursor cursor = getContentResolver().query(
                documentUri,
                new String[]{Document.COLUMN_DISPLAY_NAME},
                null, null, null
        )) {
            if (cursor != null && cursor.moveToFirst()) {
                return cursor.getString(0);
            }
        } catch (Throwable ignored) {
        }
        return "";
    }

    private int queryFlags(Uri documentUri) {
        if (documentUri == null) return 0;
        try (Cursor cursor = getContentResolver().query(
                documentUri,
                new String[]{Document.COLUMN_FLAGS},
                null, null, null
        )) {
            if (cursor != null && cursor.moveToFirst()) return cursor.getInt(0);
        } catch (Throwable ignored) {
        }
        return 0;
    }

    private void runWriteProbe() {
        probePassed = false;
        showStatus("تم اختيار data. يجري اختبار إنشاء وكتابة وإعادة تسمية ملف مؤقت...");
        workers.execute(() -> {
            Uri probe = null;
            try {
                Uri root = getRootDocumentUri();
                int flags = queryFlags(root);
                if ((flags & Document.FLAG_DIR_SUPPORTS_CREATE) == 0) {
                    throw new IllegalStateException("المزوّد لا يعلن دعم إنشاء الملفات داخل مجلد data.");
                }

                String suffix = UUID.randomUUID().toString().replace("-", "");
                String firstName = ".kafianet-saf-probe-" + suffix + ".tmp";
                probe = DocumentsContract.createDocument(
                        getContentResolver(), root, "application/octet-stream", firstName
                );
                if (probe == null) throw new IllegalStateException("تعذر إنشاء ملف الاختبار المؤقت.");

                byte[] marker = "KAFIANET_SAF_WRITE_PROBE".getBytes(StandardCharsets.UTF_8);
                try (OutputStream output = getContentResolver().openOutputStream(probe, "w")) {
                    if (output == null) throw new IllegalStateException("مزوّد الملفات لم يفتح تدفق الكتابة.");
                    output.write(marker);
                    output.flush();
                }

                Uri renamed = DocumentsContract.renameDocument(
                        getContentResolver(), probe, ".kafianet-saf-probe-" + suffix + ".renamed"
                );
                if (renamed == null) {
                    throw new IllegalStateException("الكتابة نجحت لكن إعادة تسمية الملف غير مدعومة.");
                }
                probe = renamed;

                if (!DocumentsContract.deleteDocument(getContentResolver(), probe)) {
                    throw new IllegalStateException("تعذر حذف ملف الاختبار المؤقت بعد نجاح الكتابة.");
                }
                probe = null;
                probePassed = true;
                showStatus("تم اختيار مساحة eFootball/data بنجاح.");
            } catch (Throwable failure) {
                probePassed = false;
                showStatus("فشل اختبار صلاحية الكتابة في مساحة eFootball: " + failure);
            } finally {
                if (probe != null) {
                    try { DocumentsContract.deleteDocument(getContentResolver(), probe); }
                    catch (Throwable ignored) { }
                }
            }
        });
    }

    private void startHttpServer() {
        workers.execute(() -> {
            try {
                serverSocket = new ServerSocket(
                        SERVER_PORT, 12, InetAddress.getByName("127.0.0.1")
                );
                while (!serverSocket.isClosed()) {
                    Socket client = serverSocket.accept();
                    workers.execute(() -> handleClient(client));
                }
            } catch (Throwable failure) {
                showStatus("تعذر تشغيل خادم الاختبار المحلي: " + failure);
            }
        });
    }

    private void handleClient(Socket socket) {
        try (Socket client = socket) {
            client.setSoTimeout(6 * 60 * 60 * 1000);
            InputStream input = client.getInputStream();
            String headerText = readHeaders(input);
            String[] lines = headerText.split("\\r\\n");
            if (lines.length == 0) {
                writeResponse(client, 400, new JSONObject().put("error", "missing request"));
                return;
            }

            String[] request = lines[0].split(" ");
            if (request.length < 2) {
                writeResponse(client, 400, new JSONObject().put("error", "invalid request line"));
                return;
            }
            String method = request[0].toUpperCase(Locale.ROOT);
            String path = request[1].split("\\?", 2)[0];
            Map<String, String> headers = new ConcurrentHashMap<>();
            for (String line : lines) {
                int split = line.indexOf(':');
                if (split > 0) {
                    headers.put(
                            line.substring(0, split).trim().toLowerCase(Locale.ROOT),
                            line.substring(split + 1).trim()
                    );
                }
            }

            if (!sessionToken.equals(headers.getOrDefault("x-kafia-token", ""))) {
                writeResponse(client, 403, new JSONObject().put("error", "invalid session token"));
                return;
            }

            long contentLength = parseLong(headers.get("content-length"), 0L);
            if (contentLength < 0) {
                writeResponse(client, 400, new JSONObject().put("error", "invalid content length"));
                return;
            }

            if ("GET".equals(method) && "/health".equals(path)) {
                JSONObject health = new JSONObject()
                        .put("ready", treeUri != null && probePassed)
                        .put("rootName", rootDisplayName)
                        .put("authority", treeUri == null ? "" : treeUri.getAuthority())
                        .put("writeProbe", probePassed)
                        .put("port", SERVER_PORT);
                writeResponse(client, 200, health);
                return;
            }

            if ("GET".equals(method) && "/progress".equals(path)) {
                writeResponse(client, 200, progressSnapshot());
                return;
            }

            if ("POST".equals(method) && "/start".equals(path)) {
                JSONObject body = readJson(input, contentLength);
                if (treeUri == null || !probePassed
                        || !"data".equalsIgnoreCase(rootDisplayName)
                        || !EXPECTED_PROVIDER_AUTHORITY.equals(treeUri.getAuthority())) {
                    writeResponse(client, 400, new JSONObject().put("error", "eFootball data folder is not selected or writable"));
                    return;
                }
                String requestedJob = body.optString("jobId", "");
                int requestedFiles = body.optInt("fileCount", 0);
                long requestedBytes = body.optLong("totalBytes", 0L);
                if (requestedJob.isEmpty() || requestedFiles < 1 || requestedBytes < 0L) {
                    writeResponse(client, 400, new JSONObject().put("error", "invalid job metadata"));
                    return;
                }

                boolean resume = requestedJob.equals(activeJob) && !activeJob.isEmpty();
                if (resume) {
                    if (expectedFiles != requestedFiles || totalBytesExpected != requestedBytes) {
                        writeResponse(client, 400, new JSONObject().put("error", "resume metadata mismatch"));
                        return;
                    }
                    currentFileBytes = 0L;
                    currentFileName = "";
                    connectionPaused = false;
                } else {
                    activeJob = requestedJob;
                    expectedFiles = requestedFiles;
                    totalBytesExpected = requestedBytes;
                    copiedFiles = 0;
                    skippedFiles = 0;
                    copiedBytes = 0L;
                    currentFileBytes = 0L;
                    currentFileName = "";
                    syncEnabled = body.optBoolean("syncEnabled", false);
                    jobError = "";
                    connectionPaused = false;
                }
                persistTransferState();
                BridgeKeepAliveService.transferStarted(this, activeJob);
                showTransferUi();
                updateProgressUi();
                writeResponse(client, 200, new JSONObject()
                        .put("accepted", true)
                        .put("state", "running")
                        .put("resumed", resume));
                return;
            }

            if ("POST".equals(method) && "/exists".equals(path)) {
                JSONObject body = readJson(input, contentLength);
                String jobId = body.optString("jobId", "");
                if (!syncEnabled || !activeJob.equals(jobId) || activeJob.isEmpty()) {
                    writeResponse(client, 400, new JSONObject().put("error", "no matching sync job"));
                    return;
                }
                String relativePath = body.optString("relativePath", "");
                long sourceSize = body.optLong("size", -1L);
                long sourceModified = body.optLong("modifiedTimeMs", -1L);
                boolean skip = isFileCurrentEnough(relativePath, sourceSize, sourceModified);
                if (skip) {
                    copiedFiles++;
                    skippedFiles++;
                    copiedBytes += Math.max(0L, sourceSize);
                    currentFileBytes = 0L;
                    persistTransferState();
                    updateProgressUi();
                }
                writeResponse(client, 200, new JSONObject()
                        .put("accepted", true)
                        .put("skip", skip));
                return;
            }

            if ("POST".equals(method) && "/file".equals(path)) {
                String jobId = headers.getOrDefault("x-kafia-job", "");
                String encodedPath = headers.getOrDefault("x-kafia-relative", "");
                String relativePath = URLDecoder.decode(encodedPath, "UTF-8");
                if (!activeJob.equals(jobId) || activeJob.isEmpty()) {
                    writeResponse(client, 400, new JSONObject().put("error", "no matching active job"));
                    return;
                }
                currentFileName = relativePath;
                connectionPaused = false;
                updateProgressUi();
                JSONObject result = receiveFile(input, relativePath, contentLength);
                writeResponse(client, result.optBoolean("accepted", false) ? 200 : 400, result);
                return;
            }

            if ("POST".equals(method) && "/finish".equals(path)) {
                JSONObject body = readJson(input, contentLength);
                String jobId = body.optString("jobId", "");
                if (!activeJob.equals(jobId) || activeJob.isEmpty()) {
                    writeResponse(client, 400, new JSONObject().put("error", "no matching active job"));
                    return;
                }
                boolean complete = jobError.isEmpty() && copiedFiles == expectedFiles;
                String finishError = jobError;
                if (finishError.isEmpty() && copiedFiles != expectedFiles) {
                    finishError = "File count mismatch: " + copiedFiles + "/" + expectedFiles;
                }
                JSONObject result = new JSONObject()
                        .put("success", complete)
                        .put("copiedFiles", copiedFiles)
                        .put("expectedFiles", expectedFiles)
                        .put("skippedFiles", skippedFiles)
                        .put("copiedBytes", copiedBytes)
                        .put("error", finishError);
                activeJob = "";
                clearTransferState();
                if (complete && progressBar != null) {
                    runOnUiThread(() -> {
                        if (progressBar != null) progressBar.setProgress(100);
                        if (progressTextView != null) progressTextView.setText("100%");
                    });
                }
                writeResponse(client, 200, result);
                BridgeKeepAliveService.transferFinished(this, jobId);
                BridgeKeepAliveService.stopSession(this);
                return;
            }

            writeResponse(client, 404, new JSONObject().put("error", "not found"));
        } catch (Throwable failure) {
            android.util.Log.e("KafiaNetEFootballSaf", "HTTP request failed", failure);
            try {
                if (!socket.isClosed()) {
                    writeResponse(socket, 400, new JSONObject().put("error", failure.toString()));
                }
            } catch (Throwable ignored) {
            }
        }
    }

    private boolean isFileCurrentEnough(
            String relativePath, long sourceSize, long sourceModifiedMs
    ) throws Exception {
        if (sourceSize < 0 || sourceModifiedMs < 0) return false;
        String[] segments = validateRelativePath(relativePath);
        Uri parent = getRootDocumentUri();
        for (int i = 0; i < segments.length - 1; i++) {
            parent = findChild(parent, segments[i]);
            if (parent == null || !isDirectory(parent)) return false;
        }
        Uri existing = findChild(parent, segments[segments.length - 1]);
        if (existing == null || isDirectory(existing)) return false;

        String[] projection = {
                Document.COLUMN_SIZE,
                Document.COLUMN_LAST_MODIFIED,
                Document.COLUMN_MIME_TYPE
        };
        try (Cursor cursor = getContentResolver().query(
                existing, projection, null, null, null
        )) {
            if (cursor == null || !cursor.moveToFirst()) return false;
            int sizeIndex = cursor.getColumnIndex(Document.COLUMN_SIZE);
            int modifiedIndex = cursor.getColumnIndex(Document.COLUMN_LAST_MODIFIED);
            int mimeIndex = cursor.getColumnIndex(Document.COLUMN_MIME_TYPE);
            if (sizeIndex < 0 || modifiedIndex < 0 || mimeIndex < 0) return false;
            if (Document.MIME_TYPE_DIR.equals(cursor.getString(mimeIndex))) return false;
            if (cursor.isNull(sizeIndex) || cursor.isNull(modifiedIndex)) return false;
            long existingSize = cursor.getLong(sizeIndex);
            long existingModified = cursor.getLong(modifiedIndex);
            return existingSize == sourceSize && existingModified >= sourceModifiedMs;
        }
    }

    private JSONObject receiveFile(InputStream input, String relativePath, long contentLength) throws Exception {
        Uri temporary = null;
        Uri backup = null;
        try {
            if (contentLength < 0 || contentLength > (1L << 40)) {
                throw new IllegalArgumentException("invalid file content length");
            }
            String[] segments = validateRelativePath(relativePath);
            Uri parent = getRootDocumentUri();
            for (int i = 0; i < segments.length - 1; i++) {
                parent = ensureDirectory(parent, segments[i]);
            }
            String fileName = segments[segments.length - 1];
            Uri existing = findChild(parent, fileName);
            if (existing != null && isDirectory(existing)) {
                throw new IllegalStateException("a directory already uses the target file name");
            }

            String suffix = UUID.randomUUID().toString().replace("-", "");
            temporary = DocumentsContract.createDocument(
                    getContentResolver(), parent, "application/octet-stream",
                    ".kafianet-" + suffix + ".part"
            );
            if (temporary == null) throw new IllegalStateException("could not create temporary SAF document");

            long remaining = contentLength;
            long received = 0L;
            currentFileBytes = 0L;
            connectionPaused = false;
            byte[] buffer = new byte[1024 * 1024];
            try (OutputStream output = getContentResolver().openOutputStream(temporary, "w")) {
                if (output == null) throw new IllegalStateException("SAF provider returned no output stream");
                while (remaining > 0) {
                    int requested = (int) Math.min((long) buffer.length, remaining);
                    int count;
                    try {
                        count = input.read(buffer, 0, requested);
                    } catch (EOFException | java.net.SocketException | java.net.SocketTimeoutException disconnected) {
                        throw new RetryableTransferConnectionException(disconnected);
                    }
                    if (count < 0) {
                        throw new RetryableTransferConnectionException(
                                new EOFException("network stream ended before the file was received")
                        );
                    }
                    if (count == 0) continue;
                    output.write(buffer, 0, count);
                    received += count;
                    remaining -= count;
                    currentFileBytes = received;
                    updateProgressUi();
                }
                output.flush();
            }

            if (existing != null) {
                backup = DocumentsContract.renameDocument(
                        getContentResolver(), existing, ".kafianet-backup-" + suffix
                );
                if (backup == null) {
                    throw new IllegalStateException("provider cannot safely stage the existing file for replacement");
                }
            }

            Uri completed = DocumentsContract.renameDocument(
                    getContentResolver(), temporary, fileName
            );
            if (completed == null) {
                if (backup != null) {
                    Uri restored = DocumentsContract.renameDocument(
                            getContentResolver(), backup, fileName
                    );
                    backup = null;
                }
                throw new IllegalStateException("provider could not commit the completed temporary file");
            }
            temporary = null;

            if (backup != null) {
                DocumentsContract.deleteDocument(getContentResolver(), backup);
                backup = null;
            }

            copiedFiles++;
            copiedBytes += received;
            currentFileBytes = 0L;
            currentFileName = "";
            connectionPaused = false;
            persistTransferState();
            updateProgressUi();
            return new JSONObject()
                    .put("accepted", true)
                    .put("relativePath", relativePath)
                    .put("receivedBytes", received);
        } catch (Throwable failure) {
            boolean retryable = failure instanceof RetryableTransferConnectionException;
            currentFileBytes = 0L;
            if (retryable) {
                connectionPaused = true;
            } else {
                jobError = failure.toString();
            }
            if (temporary != null) {
                try { DocumentsContract.deleteDocument(getContentResolver(), temporary); }
                catch (Throwable ignored) { }
            }
            if (backup != null) {
                try {
                    String originalName = relativePath.substring(relativePath.lastIndexOf('/') + 1);
                    DocumentsContract.renameDocument(getContentResolver(), backup, originalName);
                } catch (Throwable ignored) {
                }
            }
            persistTransferState();
            updateProgressUi();
            android.util.Log.e("KafiaNetEFootballSaf", "SAF file write failed: " + relativePath, failure);
            return new JSONObject()
                    .put("accepted", false)
                    .put("retryable", retryable)
                    .put("relativePath", relativePath)
                    .put("error", failure.toString());
        }
    }

    private static final class RetryableTransferConnectionException extends Exception {
        RetryableTransferConnectionException(Throwable cause) {
            super("بانتظار إعادة اتصال الهاتف لإكمال الملف.", cause);
        }
    }

    private String[] validateRelativePath(String relativePath) {
        if (relativePath == null || relativePath.trim().isEmpty()) {
            throw new IllegalArgumentException("relative file path is empty");
        }
        String normalized = relativePath.replace('\\', '/');
        if (normalized.startsWith("/") || normalized.contains(":") || normalized.indexOf('\0') >= 0) {
            throw new SecurityException("absolute or invalid destination path rejected");
        }
        String[] segments = normalized.split("/", -1);
        for (String segment : segments) {
            if (segment.isEmpty() || ".".equals(segment) || "..".equals(segment)) {
                throw new SecurityException("unsafe relative path segment rejected");
            }
        }
        return segments;
    }

    private Uri ensureDirectory(Uri parent, String name) throws Exception {
        Uri existing = findChild(parent, name);
        if (existing != null) {
            if (!isDirectory(existing)) {
                throw new IllegalStateException("a file blocks destination directory: " + name);
            }
            return existing;
        }
        Uri created = DocumentsContract.createDocument(
                getContentResolver(), parent, Document.MIME_TYPE_DIR, name
        );
        if (created == null) throw new IllegalStateException("could not create destination directory: " + name);
        return created;
    }

    private Uri findChild(Uri parent, String name) throws Exception {
        String parentId = DocumentsContract.getDocumentId(parent);
        Uri children = DocumentsContract.buildChildDocumentsUriUsingTree(treeUri, parentId);
        String[] projection = {
                Document.COLUMN_DOCUMENT_ID,
                Document.COLUMN_DISPLAY_NAME,
                Document.COLUMN_MIME_TYPE
        };
        try (Cursor cursor = getContentResolver().query(children, projection, null, null, null)) {
            if (cursor == null) throw new IllegalStateException("SAF provider returned no child listing");
            int idColumn = cursor.getColumnIndexOrThrow(Document.COLUMN_DOCUMENT_ID);
            int nameColumn = cursor.getColumnIndexOrThrow(Document.COLUMN_DISPLAY_NAME);
            while (cursor.moveToNext()) {
                if (name.equals(cursor.getString(nameColumn))) {
                    String id = cursor.getString(idColumn);
                    return DocumentsContract.buildDocumentUriUsingTree(treeUri, id);
                }
            }
        }
        return null;
    }

    private boolean isDirectory(Uri documentUri) {
        try (Cursor cursor = getContentResolver().query(
                documentUri, new String[]{Document.COLUMN_MIME_TYPE}, null, null, null
        )) {
            return cursor != null && cursor.moveToFirst()
                    && Document.MIME_TYPE_DIR.equals(cursor.getString(0));
        } catch (Throwable ignored) {
            return false;
        }
    }

    private JSONObject readJson(InputStream input, long length) throws Exception {
        if (length > 1024 * 1024) throw new IllegalArgumentException("JSON request body is too large");
        byte[] body = readExactly(input, (int) length);
        return new JSONObject(new String(body, StandardCharsets.UTF_8));
    }

    private byte[] readExactly(InputStream input, int length) throws Exception {
        byte[] result = new byte[length];
        int offset = 0;
        while (offset < length) {
            int count = input.read(result, offset, length - offset);
            if (count < 0) throw new EOFException("incomplete HTTP request body");
            if (count == 0) continue;
            offset += count;
        }
        return result;
    }

    private String readHeaders(InputStream input) throws Exception {
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        int state = 0;
        while (output.size() < 65536) {
            int value = input.read();
            if (value < 0) throw new EOFException("connection closed before HTTP headers");
            output.write(value);
            if ((state == 0 || state == 2) && value == '\r') state++;
            else if ((state == 1 || state == 3) && value == '\n') state++;
            else state = value == '\r' ? 1 : 0;
            if (state == 4) return output.toString("ISO-8859-1");
        }
        throw new IllegalArgumentException("HTTP headers are too large");
    }

    private long parseLong(String value, long fallback) {
        try { return Long.parseLong(value == null ? "" : value); }
        catch (NumberFormatException ignored) { return fallback; }
    }

    private void writeResponse(Socket socket, int code, JSONObject body) throws Exception {
        byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
        String reason = code == 200 ? "OK" : (code == 403 ? "Forbidden" : "Error");
        String headers = "HTTP/1.1 " + code + " " + reason + "\r\n"
                + "Content-Type: application/json; charset=utf-8\r\n"
                + "Content-Length: " + bytes.length + "\r\n"
                + "Connection: close\r\n\r\n";
        OutputStream output = socket.getOutputStream();
        output.write(headers.getBytes(StandardCharsets.ISO_8859_1));
        output.write(bytes);
        output.flush();
    }

    @Override
    protected void onDestroy() {
        // Keep the transfer session registered while the activity is recreated
        // after an ADB reconnect. The desktop sends the same job ID on resume.
        if (!activeJob.isEmpty()) {
            persistTransferState();
        } else {
            BridgeKeepAliveService.stopSession(this);
        }
        super.onDestroy();
        try { if (serverSocket != null) serverSocket.close(); } catch (Throwable ignored) { }
        workers.shutdownNow();
    }
}
