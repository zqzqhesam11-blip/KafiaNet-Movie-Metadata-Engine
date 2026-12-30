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
    private volatile long totalBytes = 0L;
    private volatile String jobError = "";
    private volatile boolean syncEnabled = false;
    private volatile String lastFinishedJobId = "";
    private volatile JSONObject lastFinishResult;
    private volatile int progressPercent = 0;
    private final Map<String, UploadSession> pendingUploads = new ConcurrentHashMap<>();
    private final Map<String, Long> completedUploads = new ConcurrentHashMap<>();

    private TextView statusView;
    private TextView instructionsView;
    private TextView progressText;
    private ProgressBar progressBar;
    private Button chooseButton;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        sessionToken = UUID.randomUUID().toString().replace("-", "");
        readSession(getIntent());
        buildUi();
        startHttpServer();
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
        if (!supplied.equals(sessionToken)) {
            sessionToken = supplied;
            treeUri = null;
            rootDisplayName = "";
            probePassed = false;
            getPreferences(MODE_PRIVATE).edit().remove(PREF_TREE_URI).apply();
            pendingUploads.clear();
            completedUploads.clear();
        }
    }

    private void buildUi() {
        ScrollView scroll = new ScrollView(this);
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(28, 36, 28, 36);
        layout.setGravity(Gravity.CENTER_HORIZONTAL);

        TextView title = new TextView(this);
        title.setText("KafiaNet Assistant");
        title.setTextSize(22);
        title.setGravity(Gravity.CENTER);
        layout.addView(title);

        instructionsView = new TextView(this);
        instructionsView.setText("اختر مجلد data داخل مساحة eFootball على الهاتف.");
        instructionsView.setTextSize(16);
        instructionsView.setPadding(0, 24, 0, 24);
        layout.addView(instructionsView);

        chooseButton = new Button(this);
        chooseButton.setText("اختيار التخزين");
        chooseButton.setOnClickListener(v -> chooseTree());
        layout.addView(chooseButton);

        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setProgress(0);
        progressBar.setVisibility(View.GONE);
        LinearLayout.LayoutParams progressParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT,
                LinearLayout.LayoutParams.WRAP_CONTENT
        );
        progressParams.topMargin = 28;
        layout.addView(progressBar, progressParams);

        progressText = new TextView(this);
        progressText.setText("0%");
        progressText.setTextSize(24);
        progressText.setGravity(Gravity.CENTER);
        progressText.setVisibility(View.GONE);
        layout.addView(progressText);

        statusView = new TextView(this);
        statusView.setTextSize(16);
        statusView.setGravity(Gravity.CENTER);
        statusView.setPadding(0, 20, 0, 12);
        layout.addView(statusView);

        scroll.addView(layout);
        setContentView(scroll);
        showStatus("اختر التخزين للمتابعة.");
    }

    private void showStatus(String message) {
        runOnUiThread(() -> {
            if (statusView != null) statusView.setText(message);
        });
    }

    private void showTransferProgress(int percent) {
        int safe = Math.max(0, Math.min(100, percent));
        progressPercent = safe;
        runOnUiThread(() -> {
            if (instructionsView != null) instructionsView.setVisibility(View.GONE);
            if (chooseButton != null) chooseButton.setVisibility(View.GONE);
            if (progressBar != null) {
                progressBar.setVisibility(View.VISIBLE);
                progressBar.setProgress(safe);
            }
            if (progressText != null) {
                progressText.setVisibility(View.VISIBLE);
                progressText.setText(safe + "%");
            }
            if (statusView != null) {
                statusView.setText(safe >= 100 ? "اكتمل النقل" : "جاري نقل eFootball");
            }
        });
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
            showStatus("اختر مجلد data الخاص بـ eFootball.");
            return;
        }

        int granted = data.getFlags()
                & (Intent.FLAG_GRANT_READ_URI_PERMISSION | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
        try {
            getContentResolver().takePersistableUriPermission(selected, granted);
        } catch (Throwable failure) {
            showStatus("تعذر حفظ صلاحية التخزين. أعد الاختيار.");
            return;
        }

        treeUri = selected;
        rootDisplayName = queryDisplayName(getRootDocumentUri());
        if (!"data".equalsIgnoreCase(rootDisplayName)) {
            treeUri = null;
            rootDisplayName = "";
            probePassed = false;
            getPreferences(MODE_PRIVATE).edit().remove(PREF_TREE_URI).apply();
            showStatus("اختر مجلد data نفسه، وليس مجلد files.");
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
                showStatus("اختر مساحة eFootball مرة أخرى.");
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
                runWriteProbe();
            } else {
                treeUri = null;
                rootDisplayName = "";
                showStatus("اختر مجلد data للمتابعة.");
            }
        } catch (Throwable failure) {
            treeUri = null;
            showStatus("تعذر استعادة التخزين. أعد الاختيار.");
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
        showStatus("جارٍ التحقق من التخزين.");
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
                try (OutputStream output = getContentResolver().openOutputStream(probe, "wa")) {
                    if (output == null) throw new IllegalStateException("مزوّد الملفات لا يدعم استكمال كتابة الملفات.");
                    output.write(0x2d);
                    output.flush();
                }
                try (Cursor cursor = getContentResolver().query(
                        probe, new String[]{Document.COLUMN_SIZE}, null, null, null
                )) {
                    if (cursor == null || !cursor.moveToFirst()
                            || cursor.isNull(0) || cursor.getLong(0) != marker.length + 1L) {
                        throw new IllegalStateException("مزوّد التخزين لا يحافظ على الإضافة المتتابعة للملف.");
                    }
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
                showStatus("التخزين جاهز.");
            } catch (Throwable failure) {
                probePassed = false;
                showStatus("تعذر الكتابة إلى التخزين المحدد. اختر مجلد data الصحيح.");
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
                        .put("activeJob", activeJob)
                        .put("lastFinishedJobId", lastFinishedJobId)
                        .put("lastFinishResult", lastFinishResult)
                        .put("progress", progressPercent)
                        .put("port", SERVER_PORT);
                writeResponse(client, 200, health);
                return;
            }

            if ("POST".equals(method) && "/start".equals(path)) {
                JSONObject body = readJson(input, contentLength);
                if (treeUri == null || !probePassed
                        || !"data".equalsIgnoreCase(rootDisplayName)
                        || !EXPECTED_PROVIDER_AUTHORITY.equals(treeUri.getAuthority())) {
                    writeResponse(client, 400, new JSONObject().put("error", "storage_not_ready"));
                    return;
                }
                String requestedJob = body.optString("jobId", "");
                int fileCount = body.optInt("fileCount", 0);
                long bytes = body.optLong("totalBytes", 0L);
                if (requestedJob.isEmpty() || fileCount < 1 || bytes < 0) {
                    writeResponse(client, 400, new JSONObject().put("error", "invalid_job"));
                    return;
                }
                if (!activeJob.isEmpty() && !activeJob.equals(requestedJob)) {
                    writeResponse(client, 409, new JSONObject().put("error", "another_job_active"));
                    return;
                }
                if (!requestedJob.equals(activeJob)) {
                    activeJob = requestedJob;
                    expectedFiles = fileCount;
                    copiedFiles = 0;
                    skippedFiles = 0;
                    copiedBytes = 0L;
                    totalBytes = bytes;
                    syncEnabled = body.optBoolean("syncEnabled", false);
                    jobError = "";
                    lastFinishedJobId = "";
                    lastFinishResult = null;
                    progressPercent = 0;
                    pendingUploads.clear();
                    completedUploads.clear();
                }
                BridgeKeepAliveService.transferStarted(this, activeJob);
                showTransferProgress(progressPercent);
                BridgeKeepAliveService.updateTransferProgress(this, activeJob, progressPercent);
                writeResponse(client, 200, new JSONObject().put("accepted", true).put("state", "running"));
                return;
            }

            if ("POST".equals(method) && "/exists".equals(path)) {
                JSONObject body = readJson(input, contentLength);
                String jobId = body.optString("jobId", "");
                if (!syncEnabled || !activeJob.equals(jobId) || activeJob.isEmpty()) {
                    writeResponse(client, 400, new JSONObject().put("error", "no_matching_job"));
                    return;
                }
                String relativePath = body.optString("relativePath", "");
                long sourceSize = body.optLong("size", -1L);
                long sourceModified = body.optLong("modifiedTimeMs", -1L);
                boolean skip = isFileCurrentEnough(relativePath, sourceSize, sourceModified);
                if (skip && !completedUploads.containsKey(relativePath)) {
                    copiedFiles++;
                    skippedFiles++;
                    copiedBytes += Math.max(0L, sourceSize);
                    completedUploads.put(relativePath, sourceSize);
                    updateTransferProgress();
                }
                writeResponse(client, 200, new JSONObject()
                        .put("accepted", true)
                        .put("skip", skip));
                return;
            }

            if ("POST".equals(method) && "/file/begin".equals(path)) {
                JSONObject body = readJson(input, contentLength);
                String jobId = body.optString("jobId", "");
                String relativePath = body.optString("relativePath", "");
                long fileSize = body.optLong("size", -1L);
                if (!activeJob.equals(jobId) || activeJob.isEmpty() || fileSize < 0) {
                    writeResponse(client, 400, new JSONObject().put("error", "no_matching_job"));
                    return;
                }
                JSONObject state = beginUpload(relativePath, fileSize);
                writeResponse(client, 200, state);
                return;
            }

            if ("POST".equals(method) && "/file/state".equals(path)) {
                JSONObject body = readJson(input, contentLength);
                String jobId = body.optString("jobId", "");
                String relativePath = body.optString("relativePath", "");
                if (!activeJob.equals(jobId) || activeJob.isEmpty()) {
                    if (!jobId.isEmpty() && jobId.equals(lastFinishedJobId) && lastFinishResult != null) {
                        writeResponse(client, 200, new JSONObject()
                                .put("complete", true)
                                .put("finished", true));
                    } else {
                        writeResponse(client, 400, new JSONObject().put("error", "no_matching_job"));
                    }
                    return;
                }
                writeResponse(client, 200, getUploadState(relativePath));
                return;
            }

            if ("POST".equals(method) && "/file/chunk".equals(path)) {
                String jobId = headers.getOrDefault("x-kafia-job", "");
                String encodedPath = headers.getOrDefault("x-kafia-relative", "");
                String relativePath = URLDecoder.decode(encodedPath, "UTF-8");
                long offset = parseLong(headers.get("x-kafia-offset"), -1L);
                if (!activeJob.equals(jobId) || activeJob.isEmpty() || offset < 0
                        || contentLength > 8L * 1024L * 1024L) {
                    writeResponse(client, 400, new JSONObject().put("error", "invalid_chunk_request"));
                    return;
                }
                byte[] chunk = readExactly(input, (int) contentLength);
                writeResponse(client, 200, appendUploadChunk(relativePath, offset, chunk));
                return;
            }

            if ("POST".equals(method) && "/file/commit".equals(path)) {
                JSONObject body = readJson(input, contentLength);
                String jobId = body.optString("jobId", "");
                String relativePath = body.optString("relativePath", "");
                if (!activeJob.equals(jobId) || activeJob.isEmpty()) {
                    JSONObject done = completedUploads.containsKey(relativePath)
                            ? new JSONObject().put("accepted", true).put("complete", true)
                            : new JSONObject().put("accepted", false).put("error", "no_matching_job");
                    writeResponse(client, done.optBoolean("accepted") ? 200 : 400, done);
                    return;
                }
                writeResponse(client, 200, commitUpload(relativePath));
                return;
            }

            if ("POST".equals(method) && "/finish".equals(path)) {
                JSONObject body = readJson(input, contentLength);
                String jobId = body.optString("jobId", "");
                if (!activeJob.equals(jobId) || activeJob.isEmpty()) {
                    if (jobId.equals(lastFinishedJobId) && lastFinishResult != null) {
                        writeResponse(client, 200, new JSONObject(lastFinishResult.toString()));
                    } else {
                        writeResponse(client, 400, new JSONObject().put("error", "no_matching_job"));
                    }
                    return;
                }
                boolean incomplete = !pendingUploads.isEmpty();
                boolean complete = jobError.isEmpty() && !incomplete && copiedFiles == expectedFiles;
                String finishError = jobError;
                if (finishError.isEmpty() && incomplete) finishError = "incomplete_files";
                if (finishError.isEmpty() && copiedFiles != expectedFiles) finishError = "file_count_mismatch";
                JSONObject result = new JSONObject()
                        .put("success", complete)
                        .put("copiedFiles", copiedFiles)
                        .put("expectedFiles", expectedFiles)
                        .put("skippedFiles", skippedFiles)
                        .put("copiedBytes", copiedBytes)
                        .put("error", finishError);
                if (complete) {
                    lastFinishedJobId = jobId;
                    lastFinishResult = new JSONObject(result.toString());
                    progressPercent = 100;
                    totalBytes = 0L;
                    showTransferProgress(100);
                    BridgeKeepAliveService.updateTransferProgress(this, jobId, 100);
                    activeJob = "";
                }
                writeResponse(client, 200, result);
                if (complete) {
                    BridgeKeepAliveService.transferFinished(this, jobId);
                    runOnUiThread(() -> {
                        if (chooseButton != null) chooseButton.setVisibility(View.GONE);
                    });
                }
                return;
            }

            if ("POST".equals(method) && "/cancel".equals(path)) {
                JSONObject body = readJson(input, contentLength);
                String jobId = body.optString("jobId", "");
                if (activeJob.equals(jobId) && !activeJob.isEmpty()) {
                    for (Map.Entry<String, UploadSession> entry : pendingUploads.entrySet()) {
                        discardUpload(entry.getKey(), entry.getValue());
                    }
                    pendingUploads.clear();
                    activeJob = "";
                    BridgeKeepAliveService.transferFinished(this, jobId);
                }
                writeResponse(client, 200, new JSONObject().put("accepted", true));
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

    private static final class UploadSession {
        final Uri temporary;
        final long expectedSize;
        volatile long received;

        UploadSession(Uri temporary, long expectedSize) {
            this.temporary = temporary;
            this.expectedSize = expectedSize;
            this.received = 0L;
        }
    }

    private JSONObject beginUpload(String relativePath, long expectedSize) throws Exception {
        String[] segments = validateRelativePath(relativePath);
        Long completedSize = completedUploads.get(relativePath);
        if (completedSize != null && completedSize == expectedSize) {
            return new JSONObject().put("accepted", true).put("complete", true)
                    .put("nextOffset", expectedSize);
        }
        UploadSession current = pendingUploads.get(relativePath);
        if (current != null && current.expectedSize == expectedSize) {
            return new JSONObject().put("accepted", true).put("complete", false)
                    .put("nextOffset", current.received);
        }
        if (current != null) discardUpload(relativePath, current);

        Uri parent = getRootDocumentUri();
        for (int i = 0; i < segments.length - 1; i++) parent = ensureDirectory(parent, segments[i]);
        Uri temporary = DocumentsContract.createDocument(
                getContentResolver(), parent, "application/octet-stream",
                ".kafianet-" + UUID.randomUUID().toString().replace("-", "") + ".part"
        );
        if (temporary == null) throw new IllegalStateException("could_not_create_temporary_file");
        UploadSession created = new UploadSession(temporary, expectedSize);
        pendingUploads.put(relativePath, created);
        return new JSONObject().put("accepted", true).put("complete", false).put("nextOffset", 0L);
    }

    private JSONObject getUploadState(String relativePath) throws Exception {
        Long completedSize = completedUploads.get(relativePath);
        if (completedSize != null) {
            return new JSONObject().put("accepted", true).put("complete", true)
                    .put("nextOffset", completedSize);
        }
        UploadSession session = pendingUploads.get(relativePath);
        if (session == null) {
            return new JSONObject().put("accepted", true).put("complete", false)
                    .put("missing", true).put("nextOffset", 0L);
        }
        return new JSONObject().put("accepted", true).put("complete", false)
                .put("nextOffset", session.received);
    }

    private JSONObject appendUploadChunk(String relativePath, long offset, byte[] chunk) throws Exception {
        UploadSession session = pendingUploads.get(relativePath);
        if (session == null) {
            return new JSONObject().put("accepted", false).put("error", "upload_not_started");
        }
        if (offset != session.received || offset + chunk.length > session.expectedSize) {
            return new JSONObject().put("accepted", false).put("error", "offset_mismatch")
                    .put("nextOffset", session.received);
        }
        try (OutputStream output = getContentResolver().openOutputStream(session.temporary, "wa")) {
            if (output == null) throw new IllegalStateException("storage_append_unavailable");
            output.write(chunk);
            output.flush();
        } catch (Throwable failure) {
            // Keep the committed offset unchanged. The desktop will query state
            // after reconnect and restart this file if the provider's stream failed.
            throw failure;
        }
        session.received += chunk.length;
        updateTransferProgress();
        return new JSONObject().put("accepted", true).put("nextOffset", session.received);
    }

    private JSONObject commitUpload(String relativePath) throws Exception {
        Long completedSize = completedUploads.get(relativePath);
        if (completedSize != null) {
            return new JSONObject().put("accepted", true).put("complete", true)
                    .put("receivedBytes", completedSize);
        }
        UploadSession session = pendingUploads.get(relativePath);
        if (session == null || session.received != session.expectedSize) {
            return new JSONObject().put("accepted", false).put("error", "file_not_complete")
                    .put("nextOffset", session == null ? 0L : session.received);
        }

        String[] segments = validateRelativePath(relativePath);
        Uri parent = getRootDocumentUri();
        for (int i = 0; i < segments.length - 1; i++) parent = ensureDirectory(parent, segments[i]);
        String fileName = segments[segments.length - 1];
        Uri existing = findChild(parent, fileName);
        if (existing != null && isDirectory(existing)) {
            throw new IllegalStateException("a_directory_uses_target_file_name");
        }

        Uri backup = null;
        try {
            if (existing != null) {
                backup = DocumentsContract.renameDocument(
                        getContentResolver(), existing,
                        ".kafianet-backup-" + UUID.randomUUID().toString().replace("-", "")
                );
                if (backup == null) throw new IllegalStateException("cannot_stage_existing_file");
            }
            Uri committed = DocumentsContract.renameDocument(getContentResolver(), session.temporary, fileName);
            if (committed == null) throw new IllegalStateException("cannot_commit_completed_file");
            if (backup != null) {
                DocumentsContract.deleteDocument(getContentResolver(), backup);
                backup = null;
            }
            pendingUploads.remove(relativePath, session);
            completedUploads.put(relativePath, session.expectedSize);
            copiedFiles++;
            copiedBytes += session.expectedSize;
            updateTransferProgress();
            return new JSONObject().put("accepted", true).put("complete", true)
                    .put("receivedBytes", session.expectedSize);
        } catch (Throwable failure) {
            if (backup != null) {
                try { DocumentsContract.renameDocument(getContentResolver(), backup, fileName); }
                catch (Throwable ignored) { }
            }
            jobError = failure.toString();
            throw failure;
        }
    }

    private void discardUpload(String relativePath, UploadSession session) {
        pendingUploads.remove(relativePath, session);
        try { DocumentsContract.deleteDocument(getContentResolver(), session.temporary); }
        catch (Throwable ignored) { }
    }

    private void updateTransferProgress() {
        long current = copiedBytes;
        for (UploadSession session : pendingUploads.values()) current += Math.max(0L, session.received);
        long total = Math.max(0L, totalBytes);
        int percent = total <= 0L ? 0 : (int) Math.min(99L, current * 100L / total);
        if (copiedFiles >= expectedFiles && pendingUploads.isEmpty() && expectedFiles > 0) percent = 99;
        progressPercent = percent;
        showTransferProgress(percent);
        BridgeKeepAliveService.updateTransferProgress(this, activeJob, percent);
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
        super.onDestroy();
        BridgeKeepAliveService.stopSession(this);
        try { if (serverSocket != null) serverSocket.close(); } catch (Throwable ignored) { }
        workers.shutdownNow();
    }
}
