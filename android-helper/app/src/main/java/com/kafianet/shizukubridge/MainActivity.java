package com.kafianet.shizukubridge;

import android.app.Activity;
import android.content.ComponentName;
import android.content.Intent;
import android.content.ServiceConnection;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.provider.DocumentsContract;
import android.content.UriPermission;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.ParcelFileDescriptor;
import android.os.SystemClock;
import android.view.Gravity;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.TextView;


import org.json.JSONArray;
import org.json.JSONObject;

import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.Locale;
import java.util.UUID;
import java.util.ArrayList;
import java.util.Map;
import java.util.Collections;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

import rikka.shizuku.Shizuku;

public final class MainActivity extends Activity {
    private static final int REQUEST_SHIZUKU = 7301;
    private static final int REQUEST_LOCAL_TREE = 7302;
    private static final int REQUEST_SOURCE_READ_PERMISSION = 7303;
    private static final int REQUEST_PUBG_FLASH_TREE = 7304;
    private static final String FLASH_PREFS = "kafianet_pubg_otg_flash";
    private static final String EXTRA_KAFIANET_ACTION = "kafianet_action";
    private static final String ACTION_REQUEST_LOCAL_FINALIZE = "request_local_finalize";
    private static final String TREE_PREFS = "kafianet_storage_permissions";
    private static final String SOURCE_ROOT_EXTRA = "source_root";
    private static final String TARGET_RELATIVE_EXTRA = "target_relative";
    private static final String GAME_EXTRA = "game";
    private static final int SERVER_PORT = 18765;
    private static final long SHIZUKU_PERMISSION_WAIT_TIMEOUT_MS = 15L * 60L * 1000L;

    private final Handler main = new Handler(Looper.getMainLooper());
    private final ExecutorService workers = Executors.newCachedThreadPool();
    private final Map<String, JSONObject> jobs = new ConcurrentHashMap<>();
    private final Map<String, String> directStreamDestinations = new ConcurrentHashMap<>();
    private final Set<String> cancelledJobs = Collections.newSetFromMap(new ConcurrentHashMap<>());
    private final Set<String> pausedJobs = Collections.newSetFromMap(new ConcurrentHashMap<>());

    private volatile String state = "starting";
    private volatile String error = "";
    private volatile String sessionToken = "";
    private volatile String targetPackage = "";
    private volatile ITransferUserService userService;
    private volatile ServerSocket serverSocket;
    private volatile TextView messageView;
    private volatile ProgressBar progressBar;
    private volatile TextView progressSummaryView;
    private volatile TextView progressDetailView;
    private volatile String monitorJobId = "";
    private volatile String monitorGame = "";
    private volatile JSONObject monitorStatus = new JSONObject();
    private volatile boolean bindingService = false;
    private volatile boolean serviceBound = false;
    private volatile boolean permissionRequestInFlight = false;
    private volatile long permissionRequestStartedAt = 0L;
    private String pendingSourceRoot = "";
    private String pendingTargetRelative = "";
    private String pendingGame = "PUBG Mobile";
    private String pendingWorkflow = "";
    private String flashJobId = "";
    private String flashSourceSize = "Saved";
    private String flashDestination = "";
    private boolean flashSyncEnabled = false;
    private volatile boolean flashWorkerStarted = false;
    private boolean shizukuListenersRegistered = false;
    private boolean httpServerStarted = false;

    // Poll permission state if the first-run Shizuku result callback is delayed.
    // This resumes the current transfer as soon as the user grants permission.
    private final Runnable permissionGrantMonitor = new Runnable() {
        @Override
        public void run() {
            if (!permissionRequestInFlight || isFinishing()) return;
            try {
                if (Shizuku.pingBinder()
                        && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED) {
                    permissionRequestInFlight = false;
                    permissionRequestStartedAt = 0L;
                    main.removeCallbacks(this);
                    android.util.Log.i("KafiaNetBridge",
                            "Shizuku permission detected while waiting; continuing setup.");
                    bindTransferService();
                    return;
                }
            } catch (Throwable ignored) {
                // Wait while Shizuku starts or its permission UI is open.
            }

            // The permission result and this monitor are serialized on the main
            // thread. Recheck in-flight state before reading the timeout clock.
            if (!permissionRequestInFlight || isFinishing()) return;
            long startedAt = permissionRequestStartedAt;
            if (startedAt <= 0L) return;
            long elapsed = SystemClock.elapsedRealtime() - startedAt;
            if (elapsed >= SHIZUKU_PERMISSION_WAIT_TIMEOUT_MS) {
                permissionRequestInFlight = false;
                permissionRequestStartedAt = 0L;
                fail("انتهت مهلة انتظار صلاحية Shizuku. امنح التطبيق الإذن ثم أعد المحاولة.");
                return;
            }
            main.postDelayed(this, 500L);
        }
    };


    private final Shizuku.OnBinderReceivedListener binderReceived = this::initializeShizuku;
    private final Shizuku.OnBinderDeadListener binderDead = () -> {
        userService = null;
        bindingService = false;
        serviceBound = false;
        permissionRequestInFlight = false;
        permissionRequestStartedAt = 0L;
        main.removeCallbacks(permissionGrantMonitor);
        state = "waiting_shizuku";
        showMessage("انقطع اتصال Shizuku. عند إعادة تشغيله سيعيد KafiaNet ربط خدمة النقل.");
    };
    private final Shizuku.OnRequestPermissionResultListener permissionResult =
            (requestCode, grantResult) -> {
                if (requestCode != REQUEST_SHIZUKU) return;
                final int result = grantResult;

                // Shizuku can invoke this listener from its binder callback path.
                // Keep permission state/timer updates on the same main thread as
                // permissionGrantMonitor so the first grant cannot race its timeout.
                main.post(() -> {
                    if (isFinishing()) return;
                    boolean granted = result == PackageManager.PERMISSION_GRANTED;
                    if (!granted) {
                        try {
                            granted = Shizuku.pingBinder()
                                    && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED;
                        } catch (Throwable ignored) {
                        }
                    }

                    main.removeCallbacks(permissionGrantMonitor);
                    if (granted) {
                        // A grant callback may arrive just before checkSelfPermission()
                        // reflects the new permission. Keep this same copy request alive
                        // until the binder reports the granted state, then bind once.
                        permissionRequestInFlight = true;
                        permissionRequestStartedAt = SystemClock.elapsedRealtime();
                        state = "permission_required";
                        showMessage("تم قبول إذن Shizuku؛ جاري تأكيد الصلاحية وربط خدمة النقل...");
                        android.util.Log.i("KafiaNetBridge",
                                "Shizuku permission result granted; waiting for permission state confirmation.");
                        main.postDelayed(permissionGrantMonitor, 100L);
                    } else {
                        permissionRequestInFlight = false;
                        permissionRequestStartedAt = 0L;
                        fail("لم يمنح الهاتف تطبيق KafiaNet إذن Shizuku.");
                    }
                });
            };

    private final ServiceConnection serviceConnection = new ServiceConnection() {
        @Override
        public void onServiceConnected(ComponentName name, IBinder binder) {
            bindingService = false;
            if (binder == null) {
                serviceBound = false;
                fail("KAFIANET_SHIZUKU_USER_SERVICE_BIND_FAILED: وصل Shizuku إلى KafiaNet دون Binder صالح لخدمة النقل.");
                return;
            }
            serviceBound = true;
            userService = ITransferUserService.Stub.asInterface(binder);
            main.post(() -> {
                try {
                    ITransferUserService connected = userService;
                    if (connected == null) {
                        throw new IllegalStateException("Shizuku connected without a usable file service.");
                    }
                    String identity = connected.ping();
                    if (!identity.contains("uid=2000") && !identity.contains("uid=0")) {
                        fail("Shizuku لم يعمل بهوية ADB Shell أو Root (المتوقع UID 2000 أو UID 0): " + identity);
                        return;
                    }
                    prepareDestinationAccess();
                } catch (Throwable failure) {
                    fail("KAFIANET_SHIZUKU_USER_SERVICE_INIT_FAILED: تعذر تهيئة خدمة نقل Shizuku: " + failure);
                }
            });
        }

        @Override
        public void onServiceDisconnected(ComponentName name) {
            bindingService = false;
            serviceBound = false;
            userService = null;
            state = "service_disconnected";
            error = "KAFIANET_SHIZUKU_USER_SERVICE_DISCONNECTED: انقطع اتصال خدمة Shizuku.";
            showMessage(error + " سيحاول KafiaNet إعادة الربط عند عودة الخادم.");
        }
    };

    private final Shizuku.UserServiceArgs serviceArgs =
            new Shizuku.UserServiceArgs(new ComponentName(
                    BuildConfig.APPLICATION_ID,
                    TransferUserService.class.getName()))
                    .daemon(false)
                    .processNameSuffix("transfer")
                    .debuggable(false)
                    .version(14)
                    .tag("kafianet-file-transfer");

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        setContentView(createContent());
        readSession(getIntent());
        if (isLocalFinalizeRequest(getIntent())) {
            requestLocalFinalizeTreeAccess();
        } else if ("pubg_otg_flash".equals(pendingWorkflow)) {
            activateFlashPickerMode();
        } else if (isTransferMonitorWorkflow()) {
            activateTransferMonitorMode();
        } else {
            activateBridgeMode();
        }
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        readSession(intent);
        if (isLocalFinalizeRequest(intent)) {
            requestLocalFinalizeTreeAccess();
            return;
        }
        if ("pubg_otg_flash".equals(pendingWorkflow)) {
            flashWorkerStarted = false;
            activateFlashPickerMode();
            return;
        }
        if (isTransferMonitorWorkflow() && !intent.hasExtra("destination")
                && !intent.hasExtra(SOURCE_ROOT_EXTRA)) {
            activateTransferMonitorMode();
            return;
        }
        activateBridgeMode();
        if (userService != null && Shizuku.pingBinder()) {
            prepareDestinationAccess();
        } else {
            initializeShizuku();
        }
    }

    private boolean isLocalFinalizeRequest(Intent intent) {
        return intent != null
                && ACTION_REQUEST_LOCAL_FINALIZE.equals(
                        intent.getStringExtra(EXTRA_KAFIANET_ACTION)
                );
    }

    private void activateFlashPickerMode() {
        main.removeCallbacks(progressRefresh);
        main.post(progressRefresh);
        if (!httpServerStarted) {
            httpServerStarted = true;
            startHttpServer();
        }
        jobs.put(flashJobId, flashStatus("awaiting_folder", false, "بانتظار اختيار مجلد games من فلاشة OTG.", 0, 0));
        showMessage("وصل الفلاشة بالهاتف عبر OTG ثم اختر مجلد games من الفلاشة.");
        main.post(this::openPubgFlashTreePicker);
    }

    private boolean isPubgFlashWorkflow() {
        return "pubg_otg_flash".equals(pendingWorkflow)
                || "pubg_otg_flash_shizuku".equals(pendingWorkflow);
    }

    private boolean isTransferMonitorWorkflow() {
        return "desktop_transfer_monitor".equals(pendingWorkflow);
    }

    private void activateTransferMonitorMode() {
        if (monitorJobId == null || monitorJobId.isEmpty()) {
            showMessage("بيانات جلسة عرض تقدم النقل غير مكتملة؛ أعد بدء النسخ من الكمبيوتر.");
            return;
        }
        BridgeKeepAliveService.startSession(this);
        if (!httpServerStarted) { httpServerStarted = true; startHttpServer(); }
        try {
            if (monitorStatus == null || monitorStatus.length() == 0) monitorStatus = new JSONObject();
            monitorStatus.put("jobId", monitorJobId).put("game", monitorGame)
                    .put("state", "preparing").put("percent", 0)
                    .put("status", "مساعد KafiaNet جاهز؛ بانتظار تقدم النقل من الكمبيوتر.")
                    .put("operation", "تجهيز شاشة النقل");
            jobs.put(monitorJobId, monitorStatus);
        } catch (Exception ignored) { }
        BridgeKeepAliveService.transferStarted(this, monitorJobId);
        showMessage("مساعد KafiaNet نشط. ستظهر هنا سرعة النقل ونسبته واسم الملف الجاري نقله.");
        main.removeCallbacks(progressRefresh);
        main.post(progressRefresh);
        main.post(() -> updateProgressView(monitorStatus));
    }

    private void activateBridgeMode() {
        BridgeKeepAliveService.startSession(this);
        if (!httpServerStarted) {
            httpServerStarted = true;
            startHttpServer();
        }
        if (!shizukuListenersRegistered) {
            shizukuListenersRegistered = true;
            // Register the result/death callbacks before the sticky binder listener:
            // the sticky callback may run synchronously when Shizuku is already connected.
            Shizuku.addRequestPermissionResultListener(permissionResult);
            Shizuku.addBinderDeadListener(binderDead);
            Shizuku.addBinderReceivedListenerSticky(binderReceived);
        }
    }

    private void requestLocalFinalizeTreeAccess() {
        targetPackage = getIntent().getStringExtra("package");
        if (targetPackage == null || !targetPackage.matches("[A-Za-z0-9_]+(\\.[A-Za-z0-9_]+)+")) {
            showMessage("معرّف حزمة اللعبة غير صالح؛ لم نفتح منتقي الملفات.");
            return;
        }
        pendingSourceRoot = getIntent().getStringExtra(SOURCE_ROOT_EXTRA);
        pendingTargetRelative = getIntent().getStringExtra(TARGET_RELATIVE_EXTRA);
        pendingGame = getIntent().getStringExtra(GAME_EXTRA);
        if (pendingSourceRoot == null || pendingTargetRelative == null
                || pendingSourceRoot.trim().isEmpty()) {
            showMessage("بيانات النقل المحلي غير مكتملة. أعد تشغيل العملية من تطبيق الكمبيوتر.");
            return;
        }
        if (pendingGame == null || pendingGame.trim().isEmpty()) pendingGame = targetPackage;

        if (Build.VERSION.SDK_INT >= 23
                && checkSelfPermission(android.Manifest.permission.READ_EXTERNAL_STORAGE)
                        != PackageManager.PERMISSION_GRANTED) {
            showMessage("اسمح للمساعد بقراءة مجلد النسخة الموجودة في الجذر أولاً.");
            requestPermissions(
                    new String[]{android.Manifest.permission.READ_EXTERNAL_STORAGE},
                    REQUEST_SOURCE_READ_PERMISSION
            );
            return;
        }
        Uri savedTree = getPersistedTreeForPackage(targetPackage);
        if (savedTree != null) {
            showMessage("صلاحية مجلد " + targetPackage + " محفوظة. يجري بدء النقل المحلي...");
            startLocalFinalizeService(savedTree);
            return;
        }
        openLocalFinalizeTreePicker();
    }

    private void openLocalFinalizeTreePicker() {
        try {
            Uri initialUri = DocumentsContract.buildDocumentUri(
                    "com.android.externalstorage.documents",
                    "primary:Android/data/" + targetPackage
            );
            Intent picker = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
            // EXTRA_INITIAL_URI was added in API 26. On API 24-25 open the
            // picker normally and let the user navigate to the PUBG directory.
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                picker.putExtra(DocumentsContract.EXTRA_INITIAL_URI, initialUri);
            }
            picker.addFlags(
                    Intent.FLAG_GRANT_READ_URI_PERMISSION
                            | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
                            | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION
                            | Intent.FLAG_GRANT_PREFIX_URI_PERMISSION
            );
            showMessage("اختر مجلد " + targetPackage
                    + " داخل Android/data ثم اضغط «استخدام هذا المجلد». بعد الموافقة يبدأ المساعد النقل محلياً.");
            startActivityForResult(picker, REQUEST_LOCAL_TREE);
        } catch (Throwable failure) {
            android.util.Log.e("KafiaNetBridge", "Could not open Android/data SAF tree picker", failure);
            showMessage("تعذر فتح نافذة مجلد اللعبة: " + failure.getMessage());
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == REQUEST_PUBG_FLASH_TREE) {
            handlePubgFlashTreeResult(resultCode, data);
            return;
        }
        if (requestCode != REQUEST_LOCAL_TREE) return;

        if (resultCode != Activity.RESULT_OK || data == null || data.getData() == null) {
            showMessage("تم إلغاء الإذن. بقيت ملفات الجذر كما هي ولم يبدأ النقل المحلي.");
            return;
        }

        Uri selectedTree = data.getData();
        try {
            if (!DocumentsContract.isTreeUri(selectedTree)) {
                showMessage("الاختيار غير صالح: لم يُرجع النظام صلاحية مجلد كاملة.");
                return;
            }

            String selectedDocumentId = DocumentsContract.getTreeDocumentId(selectedTree);
            String expectedDocumentId = "primary:Android/data/" + targetPackage;
            if (!"com.android.externalstorage.documents".equals(selectedTree.getAuthority())
                    || !expectedDocumentId.equals(selectedDocumentId)) {
                showMessage(
                        "لم يتم حفظ الإذن. اختر مجلد " + targetPackage + " نفسه، وليس Android/data أو مجلداً آخر."
                );
                return;
            }

            int grantFlags = data.getFlags() & (
                    Intent.FLAG_GRANT_READ_URI_PERMISSION
                            | Intent.FLAG_GRANT_WRITE_URI_PERMISSION
            );
            if ((grantFlags & Intent.FLAG_GRANT_READ_URI_PERMISSION) == 0
                    || (grantFlags & Intent.FLAG_GRANT_WRITE_URI_PERMISSION) == 0) {
                showMessage("النظام لم يمنح صلاحية القراءة والكتابة معاً؛ لم يتم اعتماد هذا الاختيار.");
                return;
            }

            getContentResolver().takePersistableUriPermission(selectedTree, grantFlags);

            boolean persisted = false;
            for (UriPermission permission : getContentResolver().getPersistedUriPermissions()) {
                if (selectedTree.equals(permission.getUri())
                        && permission.isReadPermission()
                        && permission.isWritePermission()) {
                    persisted = true;
                    break;
                }
            }
            if (!persisted) {
                showMessage("لم يستطع النظام حفظ صلاحية مجلد PUBG بشكل دائم. أعد المحاولة.");
                return;
            }

            getSharedPreferences(TREE_PREFS, MODE_PRIVATE)
                    .edit()
                    .putString(treeUriKey(targetPackage), selectedTree.toString())
                    .apply();

            showMessage("تم حفظ إذن مجلد " + targetPackage
                    + ". يجري الآن تشغيل النقل داخل الهاتف...");
            startLocalFinalizeService(selectedTree);
            android.util.Log.i("KafiaNetBridge", "Persisted local SAF tree grant: " + selectedTree);
        } catch (Throwable failure) {
            android.util.Log.e("KafiaNetBridge", "Could not persist PUBG SAF tree grant", failure);
            showMessage("تعذر حفظ إذن مجلد PUBG: " + failure.getMessage());
        }
    }

    private String treeUriKey(String packageName) {
        return "tree_uri_" + packageName;
    }

    @Override
    public void onRequestPermissionsResult(
            int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != REQUEST_SOURCE_READ_PERMISSION) return;
        if (grantResults.length > 0
                && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
            openLocalFinalizeTreePicker();
        } else {
            showMessage("لم تُمنح صلاحية قراءة مجلد الجذر. بقيت الملفات كما هي ولم يبدأ النقل.");
        }
    }

    private void startLocalFinalizeService(Uri selectedTree) {
        try {
            getSharedPreferences(PubgOfflineFinalizeService.PREFS, MODE_PRIVATE)
                    .edit()
                    .putString(PubgOfflineFinalizeService.KEY_SOURCE_ROOT, pendingSourceRoot)
                    .putString(PubgOfflineFinalizeService.KEY_TARGET_PACKAGE, targetPackage)
                    .putString(PubgOfflineFinalizeService.KEY_TARGET_RELATIVE, pendingTargetRelative)
                    .putString(PubgOfflineFinalizeService.KEY_GAME, pendingGame)
                    .apply();

            Intent service = new Intent(this, PubgOfflineFinalizeService.class);
            service.setAction(PubgOfflineFinalizeService.ACTION_START);
            service.putExtra(PubgOfflineFinalizeService.EXTRA_SOURCE_ROOT, pendingSourceRoot);
            service.putExtra(PubgOfflineFinalizeService.EXTRA_TARGET_PACKAGE, targetPackage);
            service.putExtra(PubgOfflineFinalizeService.EXTRA_TARGET_RELATIVE, pendingTargetRelative);
            service.putExtra(PubgOfflineFinalizeService.EXTRA_GAME, pendingGame);
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(service);
            } else {
                startService(service);
            }
            showMessage("بدأ النقل المحلي على الهاتف. انتظر ظهور النسبة قبل فصل كابل USB.");
            Intent home = new Intent(this, HomeActivity.class);
            home.addFlags(Intent.FLAG_ACTIVITY_CLEAR_TOP);
            startActivity(home);
            finish();
            android.util.Log.i("KafiaNetBridge",
                    "Started phone-local SAF copy for " + targetPackage + " using " + selectedTree);
        } catch (Throwable failure) {
            android.util.Log.e("KafiaNetBridge", "Could not start local SAF copy service", failure);
            showMessage("تم حفظ الإذن، لكن تعذر بدء خدمة النقل المحلي: " + failure.getMessage()
                    + "\nنسخة الجذر ما زالت محفوظة.");
        }
    }

    private Uri getPersistedTreeForPackage(String packageName) {
        if (packageName == null || packageName.isEmpty()) return null;
        String stored = getSharedPreferences(TREE_PREFS, MODE_PRIVATE)
                .getString(treeUriKey(packageName), "");
        if (stored == null || stored.isEmpty()) return null;
        Uri expectedUri = Uri.parse(stored);
        String expectedId = "primary:Android/data/" + packageName;
        if (!DocumentsContract.isTreeUri(expectedUri)
                || !"com.android.externalstorage.documents".equals(expectedUri.getAuthority())
                || !expectedId.equals(DocumentsContract.getTreeDocumentId(expectedUri))) {
            return null;
        }
        for (UriPermission permission : getContentResolver().getPersistedUriPermissions()) {
            if (expectedUri.equals(permission.getUri())
                    && permission.isReadPermission()
                    && permission.isWritePermission()) {
                return expectedUri;
            }
        }
        return null;
    }

    private boolean hasPersistedPubgTreePermission() {
        return getPersistedTreeForPackage(targetPackage) != null;
    }

    private void readSession(Intent intent) {
        if (intent == null) return;
        String newToken = intent.getStringExtra("token");
        String newPackage = intent.getStringExtra("package");
        String newWorkflow = intent.getStringExtra("workflow");
        if (newToken != null && !newToken.isEmpty()) sessionToken = newToken;
        if (newPackage != null) targetPackage = newPackage;
        if (targetPackage.isEmpty()) targetPackage = "com.tencent.ig";

        if (newWorkflow != null && !newWorkflow.isEmpty()) {
            pendingWorkflow = newWorkflow;
        }
        if (isTransferMonitorWorkflow()) {
            String requestedJob = intent.getStringExtra("monitor_job_id");
            if (requestedJob != null && !requestedJob.isEmpty()) monitorJobId = requestedJob;
            String requestedGame = intent.getStringExtra("game");
            if (requestedGame != null && !requestedGame.isEmpty()) monitorGame = requestedGame;
            try {
                monitorStatus = new JSONObject().put("jobId", monitorJobId).put("game", monitorGame)
                        .put("state", "preparing").put("success", false).put("percent", 0)
                        .put("speed", "--").put("eta", "--")
                        .put("status", "جاري تهيئة شاشة تقدم النقل...")
                        .put("operation", "تجهيز المساعد").put("currentFile", "").put("error", "");
            } catch (Exception ignored) { }
        }
        if (isPubgFlashWorkflow()) {
            android.content.SharedPreferences prefs = getSharedPreferences(FLASH_PREFS, MODE_PRIVATE);
            String savedToken = prefs.getString("token", "");
            if (newToken == null && !savedToken.isEmpty()) sessionToken = savedToken;
            flashJobId = intent.getStringExtra("job_id") != null
                    ? intent.getStringExtra("job_id") : prefs.getString("job_id", flashJobId);
            flashSourceSize = intent.getStringExtra("source_size") != null
                    ? intent.getStringExtra("source_size") : prefs.getString("source_size", "Saved");
            flashSyncEnabled = intent.hasExtra("sync_enabled")
                    ? intent.getBooleanExtra("sync_enabled", false)
                    : prefs.getBoolean("sync_enabled", false);
            flashDestination = intent.getStringExtra("destination") != null
                    ? intent.getStringExtra("destination") : prefs.getString("destination", "");
            prefs.edit().putString("token", sessionToken)
                    .putString("job_id", flashJobId)
                    .putString("source_size", flashSourceSize)
                    .putBoolean("sync_enabled", flashSyncEnabled)
                    .putString("destination", flashDestination)
                    .putString("workflow", pendingWorkflow)
                    .apply();
        }
        showMessage("يجري تجهيز صلاحية نقل ملفات اللعبة على هذا الهاتف فقط...");
    }

    private JSONObject flashStatus(String jobState, boolean success, String message,
                                   int percent, long copiedBytes) {
        JSONObject result = new JSONObject();
        try {
            result.put("state", jobState);
            result.put("success", success);
            result.put("error", message == null ? "" : message);
            result.put("percent", percent);
            result.put("copiedBytes", copiedBytes);
        } catch (Exception ignored) {
        }
        return result;
    }

    private void openPubgFlashTreePicker() {
        try {
            Intent picker = new Intent(Intent.ACTION_OPEN_DOCUMENT_TREE);
            picker.addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION
                    | Intent.FLAG_GRANT_PERSISTABLE_URI_PERMISSION);
            showMessage("اختر مجلد games الموجود في فلاشة OTG ثم اضغط «استخدام هذا المجلد».");
            startActivityForResult(picker, REQUEST_PUBG_FLASH_TREE);
        } catch (Throwable failure) {
            failPubgFlash("تعذر فتح نافذة اختيار فلاشة OTG: " + failure);
        }
    }

    private void handlePubgFlashTreeResult(int resultCode, Intent data) {
        if (cancelledJobs.contains(flashJobId)) {
            failPubgFlash("تم إلغاء نقل PUBG من الفلاشة؛ لن يبدأ النقل بعد اختيار المجلد.");
            return;
        }
        if (resultCode != Activity.RESULT_OK || data == null || data.getData() == null) {
            failPubgFlash("تم إلغاء اختيار مجلد games؛ لم يبدأ نقل PUBG.");
            return;
        }
        Uri tree = data.getData();
        try {
            if (!DocumentsContract.isTreeUri(tree)
                    || !"com.android.externalstorage.documents".equals(tree.getAuthority())) {
                throw new SecurityException("المصدر المختار ليس مجلدًا من وحدة تخزين خارجية.");
            }
            String documentId = DocumentsContract.getTreeDocumentId(tree);
            int separator = documentId == null ? -1 : documentId.indexOf(':');
            if (separator <= 0 || separator == documentId.length() - 1
                    || "primary".equalsIgnoreCase(documentId.substring(0, separator))
                    || !"games".equalsIgnoreCase(documentId.substring(separator + 1).replace('\\', '/'))) {
                throw new SecurityException("اختر مجلد games نفسه من فلاشة OTG، وليس الذاكرة الداخلية.");
            }
            int flags = data.getFlags() & (Intent.FLAG_GRANT_READ_URI_PERMISSION
                    | Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
            if ((flags & Intent.FLAG_GRANT_READ_URI_PERMISSION) == 0)
                throw new SecurityException("لم يمنح Android إذن قراءة الفلاشة.");
            getContentResolver().takePersistableUriPermission(tree, flags);
            boolean persisted = false;
            for (UriPermission permission : getContentResolver().getPersistedUriPermissions()) {
                if (tree.equals(permission.getUri()) && permission.isReadPermission()) {
                    persisted = true;
                    break;
                }
            }
            if (!persisted) throw new SecurityException("لم يستطع Android حفظ إذن قراءة الفلاشة.");
            getSharedPreferences(FLASH_PREFS, MODE_PRIVATE).edit()
                    .putString("tree_uri", tree.toString())
                    .putString("workflow", pendingWorkflow)
                    .putString("token", sessionToken)
                    .putString("job_id", flashJobId)
                    .putString("source_size", flashSourceSize)
                    .putBoolean("sync_enabled", flashSyncEnabled)
                    .putString("destination", flashDestination)
                    .apply();
            startPubgFlashCopy(false);
        } catch (Throwable failure) {
            failPubgFlash("تعذر اعتماد مجلد games من الفلاشة: " + failure.getMessage());
        }
    }

    private Uri getPubgFlashTree() {
        String value = getSharedPreferences(FLASH_PREFS, MODE_PRIVATE).getString("tree_uri", "");
        if (value == null || value.isEmpty()) return null;
        Uri uri = Uri.parse(value);
        for (UriPermission permission : getContentResolver().getPersistedUriPermissions()) {
            if (uri.equals(permission.getUri()) && permission.isReadPermission()) return uri;
        }
        return null;
    }

    private void startPubgFlashCopy(boolean useShizuku) {
        if (flashWorkerStarted) return;
        if (!"com.tencent.ig".equals(targetPackage)
                || flashDestination.isEmpty() || flashJobId.isEmpty()) {
            failPubgFlash("بيانات جلسة PUBG FLASH غير مكتملة أو غير صحيحة.");
            return;
        }
        Uri tree = getPubgFlashTree();
        if (tree == null) {
            failPubgFlash("انتهى إذن قراءة الفلاشة. أعد اختيار مجلد games.");
            return;
        }
        if (useShizuku && (userService == null || !state.startsWith("ready_"))) {
            failPubgFlash("Shizuku لم يصبح جاهزًا؛ لم يبدأ نقل الملفات.");
            return;
        }

        flashWorkerStarted = true;
        main.removeCallbacks(progressRefresh);
        main.post(progressRefresh);
        cancelledJobs.remove(flashJobId);
        jobs.put(flashJobId, flashStatus("scanning", false, "جاري فحص ملفات PUBG على الفلاشة...", 0, 0));
        BridgeKeepAliveService.startSession(this);
        BridgeKeepAliveService.transferStarted(this, flashJobId);
        workers.execute(() -> {
            try {
                JSONObject result = PubgOtgFlashTransfer.run(
                        getApplicationContext(), tree, flashSourceSize, flashSyncEnabled,
                        flashDestination, flashJobId, useShizuku ? userService : null,
                        () -> cancelledJobs.contains(flashJobId),
                        () -> pausedJobs.contains(flashJobId),
                        status -> jobs.put(flashJobId, status)
                );
                jobs.put(flashJobId, result);
                showMessage("اكتمل نقل PUBG من الفلاشة إلى مجلد Saved على الهاتف.");
            } catch (PubgOtgFlashTransfer.NeedsShizukuException denied) {
                jobs.put(flashJobId, flashStatus("needs_shizuku", false,
                        "رفض Android الكتابة إلى Android/data. جهّز Shizuku للمتابعة.", 0, 0));
                showMessage("الهاتف رفض صلاحية الكتابة إلى PUBG Saved. سيجهز CN PlayHub تطبيق Shizuku ثم يستأنف النقل من الفلاشة.");
            } catch (Throwable failure) {
                String message = cancelledJobs.contains(flashJobId)
                        ? "تم إلغاء نقل PUBG من الفلاشة."
                        : "فشل نقل PUBG من الفلاشة: " + failure.getMessage();
                jobs.put(flashJobId, flashStatus(
                        cancelledJobs.contains(flashJobId) ? "cancelled" : "failed",
                        false, message, 0, 0));
                showMessage(message);
                android.util.Log.e("KafiaNetBridge", "PUBG OTG FLASH transfer failed", failure);
            } finally {
                flashWorkerStarted = false;
                BridgeKeepAliveService.transferFinished(this, flashJobId);
            }
        });
    }

    private void failPubgFlash(String message) {
        error = message == null ? "Unknown FLASH error" : message;
        jobs.put(flashJobId, flashStatus("failed", false, error, 0, 0));
        showMessage(error);
    }

    private LinearLayout createContent() {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setGravity(Gravity.CENTER);
        layout.setPadding(36, 36, 36, 36);
        messageView = new TextView(this);
        messageView.setTextSize(18);
        messageView.setGravity(Gravity.CENTER);
        messageView.setText("KafiaNet — جاري تهيئة المساعد");
        layout.addView(messageView, new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT));
        progressBar = new ProgressBar(this, null, android.R.attr.progressBarStyleHorizontal);
        progressBar.setMax(100);
        progressBar.setProgress(0);
        LinearLayout.LayoutParams progressParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, 20);
        progressParams.topMargin = 34;
        layout.addView(progressBar, progressParams);
        progressSummaryView = new TextView(this);
        progressSummaryView.setTextSize(16);
        progressSummaryView.setGravity(Gravity.CENTER);
        progressSummaryView.setText("0%  |  بانتظار بدء النقل");
        LinearLayout.LayoutParams summaryParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        summaryParams.topMargin = 16;
        layout.addView(progressSummaryView, summaryParams);
        progressDetailView = new TextView(this);
        progressDetailView.setTextSize(14);
        progressDetailView.setGravity(Gravity.CENTER);
        progressDetailView.setText("ستظهر تفاصيل المصدر والملف الجاري نقله هنا.");
        LinearLayout.LayoutParams detailParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        detailParams.topMargin = 14;
        layout.addView(progressDetailView, detailParams);
        return layout;
    }

    private void updateProgressView(JSONObject status) {
        if (status == null) return;
        int percent = Math.max(0, Math.min(100, status.optInt("percent", 0)));
        String speed = status.optString("speed", "--");
        String eta = status.optString("eta", "--");
        String stateText = status.optString("status", "جاري النقل");
        String operationText = status.optString("operation", "");
        String currentFile = status.optString("currentFile", "");
        String errorText = status.optString("error", "");
        if (progressBar != null) progressBar.setProgress(percent);
        if (progressSummaryView != null) progressSummaryView.setText(percent + "%  |  " + speed + "  |  المتبقي: " + eta);
        if (progressDetailView != null) {
            String details = stateText;
            if (!operationText.isEmpty() && !operationText.equals(stateText)) details += "\\n" + operationText;
            if (!currentFile.isEmpty()) details += "\\nالملف: " + currentFile;
            if (!errorText.isEmpty()) details += "\\n" + errorText;
            progressDetailView.setText(details);
        }
    }

    private final Runnable progressRefresh = new Runnable() {
        @Override public void run() {
            if (isFinishing() || isDestroyed()) return;
            try {
                if (isTransferMonitorWorkflow()) updateProgressView(monitorStatus);
                else if (isPubgFlashWorkflow() && !flashJobId.isEmpty()) updateProgressView(jobs.get(flashJobId));
            } catch (Throwable failure) {
                android.util.Log.w("KafiaNetBridge", "Progress UI refresh failed", failure);
            }
            main.postDelayed(this, 450L);
        }
    };

    private void showMessage(String message) {
        main.post(() -> {
            if (messageView != null) messageView.setText(message);
        });
    }

    private void fail(String reason) {
        permissionRequestInFlight = false;
        permissionRequestStartedAt = 0L;
        main.removeCallbacks(permissionGrantMonitor);
        state = "failed";
        error = reason == null ? "Unknown error" : reason;
        showMessage("تعذر تجهيز النسخ إلى مجلد اللعبة.\n" + error);
    }

    private void initializeShizuku() {
        try {
            if (!Shizuku.pingBinder()) {
                state = "waiting_shizuku";
                showMessage("بانتظار خادم Shizuku. افتح تطبيق Shizuku وشغّل الخدمة ثم أعد المحاولة.");
                return;
            }
            if (Shizuku.isPreV11()) {
                fail("إصدار Android قديم ولا يدعم واجهة Shizuku المطلوبة.");
                return;
            }
            if (userService != null) {
                prepareDestinationAccess();
                return;
            }
            if (bindingService || serviceBound) {
                return;
            }
            if (Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED) {
                bindTransferService();
            } else {
                if (permissionRequestInFlight) return;
                state = "permission_required";
                permissionRequestInFlight = true;
                permissionRequestStartedAt = SystemClock.elapsedRealtime();
                showMessage("بانتظار موافقتك على صلاحية Shizuku على الهاتف...");
                main.removeCallbacks(permissionGrantMonitor);
                main.postDelayed(permissionGrantMonitor, 500L);
                Shizuku.requestPermission(REQUEST_SHIZUKU);
            }
        } catch (Throwable failure) {
            permissionRequestInFlight = false;
            permissionRequestStartedAt = 0L;
            main.removeCallbacks(permissionGrantMonitor);
            fail("KAFIANET_SHIZUKU_PERMISSION_OR_BINDER_ERROR: تعذر الاتصال بخدمة Shizuku أو التحقق من الإذن: " + failure);
        }
    }

    private void bindTransferService() {
        try {
            if (!Shizuku.pingBinder()) {
                state = "waiting_shizuku";
                showMessage("خادم Shizuku غير متصل؛ لم يبدأ النقل.");
                return;
            }
            if (userService != null) {
                prepareDestinationAccess();
                return;
            }
            if (bindingService || serviceBound) return;

            bindingService = true;
            state = "binding_service";
            showMessage("تم منح إذن Shizuku. جاري ربط محرك النقل...");
            Shizuku.bindUserService(serviceArgs, serviceConnection);
        } catch (Throwable failure) {
            bindingService = false;
            serviceBound = false;
            fail("KAFIANET_SHIZUKU_USER_SERVICE_BIND_FAILED: تعذر ربط محرك النقل داخل Shizuku: " + failure);
        }
    }

    private void prepareDestinationAccess() {
        if (userService == null) return;
        try {
            if ("pubg_otg_flash_shizuku".equals(pendingWorkflow)) {
                state = "ready_direct";
                error = "";
                showMessage("تم تجهيز Shizuku. سيبدأ نقل PUBG مباشرة من الفلاشة إلى Saved.");
                return;
            }
            // Do not probe, compare, or pre-authorize a destination here.
            // The transfer job supplies its own destination at /stream/start.
            state = "ready_direct";
            error = "";
            showMessage(
                    "Shizuku جاهز. سيكتب الملفات مباشرة إلى مسار النقل الذي يرسله الكمبيوتر."
            );
        } catch (Throwable failure) {
            String detail = String.valueOf(failure);
            String lowered = detail.toLowerCase(Locale.ROOT);
            if (lowered.contains("kafianet_destination_missing")) {
                fail("KAFIANET_DESTINATION_MISSING: " + detail);
            } else if (lowered.contains("permission denied")
                    || lowered.contains("eacces")
                    || lowered.contains("operation not permitted")
                    || lowered.contains("cannot prepare/write")) {
                fail("KAFIANET_SHIZUKU_DESTINATION_WRITE_DENIED: تعذر فحص صلاحية Saved: " + detail);
            } else {
                fail("KAFIANET_SHIZUKU_DESTINATION_CHECK_FAILED: تعذر فحص صلاحية Shizuku: " + detail);
            }
        }
    }

    private void startHttpServer() {
        workers.execute(() -> {
            try {
                serverSocket = new ServerSocket(SERVER_PORT, 12,
                        InetAddress.getByName("127.0.0.1"));
                while (!serverSocket.isClosed()) {
                    Socket client = serverSocket.accept();
                    workers.execute(() -> handleHttp(client));
                }
            } catch (Throwable failure) {
                android.util.Log.e("KafiaNetBridge", "HTTP server failed", failure);
            }
        });
    }

    private void handleHttp(Socket socket) {
        // Keep the client socket open through the catch block. A try-with-resources
        // around the request body closes it before the error response can be sent,
        // which previously hid the actual Shizuku/binder/stream exception.
        Socket client = socket;
        String requestLine = "unknown";
        String peer = "unknown";
        try {
            if (client == null) return;
            peer = String.valueOf(client.getRemoteSocketAddress());
            client.setSoTimeout(6 * 60 * 60 * 1000);
            BufferedInputStream input = new BufferedInputStream(client.getInputStream());
            ByteArrayOutputStream headerBytes = new ByteArrayOutputStream();
            int matched = 0;
            while (headerBytes.size() < 65536) {
                int value = input.read();
                if (value < 0) return;
                headerBytes.write(value);
                if ((matched == 0 && value == '\r')
                        || (matched == 2 && value == '\r')) {
                    matched++;
                } else if ((matched == 1 && value == '\n')
                        || (matched == 3 && value == '\n')) {
                    matched++;
                } else {
                    matched = value == '\r' ? 1 : 0;
                }
                if (matched == 4) break;
            }
            String headers = headerBytes.toString(StandardCharsets.ISO_8859_1.name());
            String[] lines = headers.split("\r\n");
            if (lines.length == 0) return;
            requestLine = lines[0];
            String[] request = lines[0].split(" ");
            if (request.length < 2) return;
            String method = request[0].toUpperCase(Locale.ROOT);
            String path = request[1];
            Map<String, String> headerMap = new ConcurrentHashMap<>();
            for (String line : lines) {
                int separator = line.indexOf(':');
                if (separator < 0) continue;
                headerMap.put(
                        line.substring(0, separator).trim().toLowerCase(Locale.ROOT),
                        line.substring(separator + 1).trim()
                );
            }

            String token = headerMap.getOrDefault("x-kafia-token", "");
            if (sessionToken.isEmpty() || !sessionToken.equals(token)) {
                writeResponse(client, 403, new JSONObject().put("error", "forbidden"));
                return;
            }

            long contentLength;
            try {
                contentLength = Long.parseLong(headerMap.getOrDefault("content-length", "0"));
            } catch (NumberFormatException invalidLength) {
                writeResponse(client, 400, new JSONObject().put("error", "invalid content length"));
                return;
            }
            if (contentLength < 0) {
                writeResponse(client, 400, new JSONObject().put("error", "invalid content length"));
                return;
            }

            // The HTTP body is streamed through a pipe into the Shizuku UID=2000
            // service. No intermediate copy is made in helper app storage.
            if ("POST".equals(method) && "/stream/file".equals(path)) {
                if (contentLength != parseHeaderLong(headerMap, "x-kafia-size", -1L)) {
                    writeResponse(client, 400, new JSONObject().put("error", "file size and HTTP body length differ"));
                    return;
                }
                JSONObject result = receiveDirectStreamFile(input, headerMap, contentLength);
                writeResponse(client, result.optBoolean("accepted", false) ? 200 : 400, result);
                return;
            }

            if (contentLength > 2 * 1024 * 1024) {
                writeResponse(client, 413, new JSONObject().put("error", "JSON request body too large"));
                return;
            }
            int bodyLength = (int) contentLength;
            byte[] body = new byte[bodyLength];
            int read = 0;
            while (read < bodyLength) {
                int count = input.read(body, read, bodyLength - read);
                if (count < 0) break;
                read += count;
            }
            if (read != bodyLength) {
                writeResponse(client, 400, new JSONObject().put("error", "incomplete request body"));
                return;
            }

            JSONObject result;
            boolean shutdownRequested = false;
            if ("GET".equals(method) && path.startsWith("/health")) {
                result = health();
            } else if ("POST".equals(method) && "/monitor/update".equals(path)) {
                JSONObject payload = new JSONObject(new String(body, 0, read, StandardCharsets.UTF_8));
                String requestedJob = payload.optString("jobId", "");
                if (!isTransferMonitorWorkflow() || monitorJobId.isEmpty() || !monitorJobId.equals(requestedJob))
                    throw new SecurityException("Unknown phone transfer monitor job.");
                monitorStatus = payload;
                jobs.put(monitorJobId, payload);
                main.post(() -> updateProgressView(payload));
                String monitorState = payload.optString("state", "running");
                if ("complete".equals(monitorState) || "failed".equals(monitorState))
                    BridgeKeepAliveService.transferFinished(this, monitorJobId);
                result = new JSONObject().put("accepted", true).put("state", monitorState);
            } else if ("GET".equals(method) && path.startsWith("/status")) {
                android.net.Uri parsed = android.net.Uri.parse(path);
                String jobId = parsed.getQueryParameter("jobId");
                if (jobId != null && jobId.equals(flashJobId) && jobs.containsKey(jobId)) {
                    result = jobs.get(jobId);
                } else if (userService != null) {
                    result = new JSONObject(userService.getCopyStatus(jobId));
                } else {
                    result = jobs.get(jobId);
                }
                if (result == null) result = new JSONObject().put("state", "missing").put("success", false);
            } else if ("POST".equals(method) && "/cancel".equals(path)) {
                JSONObject payload = new JSONObject(new String(body, 0, read, StandardCharsets.UTF_8));
                String jobId = payload.getString("jobId");
                cancelledJobs.add(jobId);
                pausedJobs.remove(jobId);
                if (jobId.equals(flashJobId)) {
                    jobs.put(jobId, flashStatus("cancelled", false, "تم إلغاء نقل PUBG من الفلاشة.", 0, 0));
                    if (!flashWorkerStarted && "pubg_otg_flash".equals(pendingWorkflow)) {
                        main.post(this::finish);
                    }
                }
                try {
                    if (userService != null) userService.cancelCopy(jobId);
                } finally {
                    directStreamDestinations.remove(jobId);
                    BridgeKeepAliveService.transferFinished(this, jobId);
                }
                result = new JSONObject().put("accepted", true);
            } else if ("POST".equals(method) && "/pause".equals(path)) {
                JSONObject payload = new JSONObject(new String(body, 0, read, StandardCharsets.UTF_8));
                String jobId = payload.getString("jobId");
                if (!jobId.equals(flashJobId)) throw new SecurityException("Unknown FLASH job");
                pausedJobs.add(jobId);
                result = new JSONObject().put("accepted", true).put("state", "paused");
            } else if ("POST".equals(method) && "/resume".equals(path)) {
                JSONObject payload = new JSONObject(new String(body, 0, read, StandardCharsets.UTF_8));
                String jobId = payload.getString("jobId");
                if (!jobId.equals(flashJobId)) throw new SecurityException("Unknown FLASH job");
                pausedJobs.remove(jobId);
                result = new JSONObject().put("accepted", true).put("state", "running");
            } else if ("POST".equals(method) && "/flash/start".equals(path)) {
                JSONObject payload = new JSONObject(new String(body, 0, read, StandardCharsets.UTF_8));
                String requestedJob = payload.getString("jobId");
                if (!requestedJob.equals(flashJobId)
                        || !"pubg_otg_flash_shizuku".equals(pendingWorkflow)) {
                    throw new SecurityException("FLASH job does not match the active Shizuku session.");
                }
                if (userService == null || !state.startsWith("ready_")) {
                    throw new IllegalStateException("Shizuku is not ready for PUBG FLASH.");
                }
                startPubgFlashCopy(true);
                result = new JSONObject().put("accepted", true).put("state", "starting");
            } else if ("POST".equals(method) && "/destination/check".equals(path)) {
                JSONObject payload = new JSONObject(new String(body, 0, read, StandardCharsets.UTF_8));
                String destination = payload.getString("destination");
                if (userService == null || !state.startsWith("ready_")) {
                    throw new IllegalStateException("Shizuku is not ready for destination inspection");
                }
                result = new JSONObject(userService.inspectDestination(destination));
            } else if ("POST".equals(method) && "/destination/clear-small-saved".equals(path)) {
                JSONObject payload = new JSONObject(new String(body, 0, read, StandardCharsets.UTF_8));
                String destination = payload.getString("destination");
                long thresholdBytes = payload.getLong("thresholdBytes");
                if (userService == null || !state.startsWith("ready_")) {
                    throw new IllegalStateException("Shizuku is not ready for PUBG Saved cleanup");
                }
                result = new JSONObject(
                        userService.clearSmallSavedDestination(destination, thresholdBytes)
                );
            } else if ("POST".equals(method) && "/red-dead/install".equals(path)) {
                JSONObject payload = new JSONObject(new String(body, 0, read, StandardCharsets.UTF_8));
                String installId = payload.getString("installId");
                JSONArray pathArray = payload.getJSONArray("apkPaths");
                ArrayList<String> apkPaths = new ArrayList<>();
                for (int i = 0; i < pathArray.length(); i++) {
                    apkPaths.add(pathArray.getString(i));
                }
                boolean replace = payload.optBoolean("replace", true);
                String packageName = payload.optString("packageName", "");
                if (!"com.netflix.NGP.Kamo".equals(packageName)) {
                    throw new SecurityException("Red Dead endpoint only accepts com.netflix.NGP.Kamo");
                }
                if (userService == null || !state.startsWith("ready_")) {
                    throw new IllegalStateException("Shizuku is not ready for Red Dead package installation");
                }
                BridgeKeepAliveService.transferStarted(this, installId);
                try {
                    result = new JSONObject(userService.installRedDeadPackages(
                            installId, apkPaths.toArray(new String[0]), replace, packageName
                    ));
                } finally {
                    BridgeKeepAliveService.transferFinished(this, installId);
                }
            } else if ("POST".equals(method) && "/stream/check".equals(path)) {
                JSONObject payload = new JSONObject(new String(body, 0, read, StandardCharsets.UTF_8));
                String jobId = payload.getString("jobId");
                JSONArray files = payload.getJSONArray("files");
                String destination = directStreamDestinations.get(jobId);
                if (userService == null || !state.startsWith("ready_")
                        || destination == null || destination.isEmpty()) {
                    throw new IllegalStateException("No active Shizuku stream job for sync check");
                }
                result = new JSONObject(userService.checkDirectStreamFiles(
                        jobId, destination, files.toString()
                ));
            } else if ("POST".equals(method) && "/stream/start".equals(path)) {
                JSONObject payload = new JSONObject(new String(body, 0, read, StandardCharsets.UTF_8));
                String jobId = payload.getString("jobId");
                String destination = payload.getString("destination");
                long totalBytes = payload.getLong("totalBytes");
                int totalFiles = payload.getInt("totalFiles");
                if (userService == null || !state.startsWith("ready_")) {
                    throw new IllegalStateException("Shizuku is not ready");
                }
                boolean accepted = userService.beginDirectStreamJob(
                        jobId, destination, totalBytes, totalFiles
                );
                if (!accepted) {
                    throw new IllegalStateException(
                            "Shizuku could not create a direct-stream job."
                    );
                }
                directStreamDestinations.put(jobId, destination);
                BridgeKeepAliveService.transferStarted(this, jobId);
                result = new JSONObject()
                        .put("accepted", true)
                        .put("state", "running");
            } else if ("POST".equals(method) && "/stream/finish".equals(path)) {
                JSONObject payload = new JSONObject(new String(body, 0, read, StandardCharsets.UTF_8));
                String jobId = payload.getString("jobId");
                try {
                    if (userService == null) throw new IllegalStateException("Shizuku is not ready");
                    userService.finishDirectStreamJob(jobId);
                    result = new JSONObject(userService.getCopyStatus(jobId));
                } finally {
                    directStreamDestinations.remove(jobId);
                    BridgeKeepAliveService.transferFinished(this, jobId);
                }
            } else if ("POST".equals(method) && "/shutdown".equals(path)) {
                result = new JSONObject().put("accepted", true);
                shutdownRequested = true;
            } else {
                writeResponse(client, 404, new JSONObject().put("error", "not found"));
                return;
            }
            writeResponse(client, 200, result);
            if (shutdownRequested) scheduleShutdownAfterResponse();
        } catch (Throwable failure) {
            android.util.Log.e(
                    "KafiaNetBridge",
                    "HTTP request failed [" + requestLine + "] peer=" + peer,
                    failure
            );
            try {
                if (client != null && !client.isClosed()) {
                    JSONObject errorBody = new JSONObject()
                            .put("error", failure.toString())
                            .put("exception", failure.getClass().getName())
                            .put("request", requestLine);
                    writeResponse(client, 400, errorBody);
                }
            } catch (Throwable responseFailure) {
                android.util.Log.w(
                        "KafiaNetBridge",
                        "Could not send HTTP error response [" + requestLine + "] peer=" + peer,
                        responseFailure
                );
            }
        } finally {
            if (client != null) {
                try {
                    client.close();
                } catch (Throwable closeFailure) {
                    android.util.Log.w("KafiaNetBridge", "Could not close HTTP client socket", closeFailure);
                }
            }
        }
    }

    private long parseHeaderLong(Map<String, String> headers, String key, long fallback) {
        try {
            return Long.parseLong(headers.getOrDefault(key, String.valueOf(fallback)));
        } catch (NumberFormatException ignored) {
            return fallback;
        }
    }

    private JSONObject receiveDirectStreamFile(
            InputStream input, Map<String, String> headers, long contentLength) throws Exception {
        String jobId = headers.getOrDefault("x-kafia-job", "");
        String encodedRelative = headers.getOrDefault("x-kafia-relative", "");
        String relativePath = URLDecoder.decode(encodedRelative, "UTF-8");
        long expectedSize = parseHeaderLong(headers, "x-kafia-size", -1L);
        long modifiedTime = parseHeaderLong(headers, "x-kafia-modified", 0L);
        if (jobId.isEmpty() || relativePath.isEmpty() || expectedSize < 0
                || expectedSize != contentLength) {
            return new JSONObject().put("accepted", false).put("error", "invalid stream metadata");
        }
        if (userService == null || !state.startsWith("ready_")) {
            return new JSONObject().put("accepted", false).put("error", "Shizuku is not ready");
        }
        String destination = directStreamDestinations.get(jobId);
        if (destination == null || destination.isEmpty()) {
            return new JSONObject().put("accepted", false)
                    .put("error", "direct stream destination was not registered for this job");
        }

        JSONObject current = new JSONObject(userService.getCopyStatus(jobId));
        if (!"running".equals(current.optString("state"))) {
            return new JSONObject().put("accepted", false).put("error", "direct stream job is not running");
        }

        String fileId = UUID.randomUUID().toString().replace("-", "");
        ParcelFileDescriptor[] pipe = ParcelFileDescriptor.createPipe();
        boolean started = false;
        try {
            started = userService.startDirectStreamFile(
                    jobId,
                    fileId,
                    destination,
                    relativePath,
                    expectedSize,
                    modifiedTime,
                    pipe[0]
            );
            if (!started) {
                try { pipe[1].close(); } catch (Exception ignored) { }
                String startError = userService.getLastStartError();
                return new JSONObject().put("accepted", false)
                        .put("error", startError == null || startError.isEmpty()
                                ? "KAFIANET_SHIZUKU_FILE_START_FAILED: Shizuku could not start the destination file writer"
                                : startError);
            }
        } finally {
            try { pipe[0].close(); } catch (Exception ignored) { }
        }

        long received = 0;
        try (ParcelFileDescriptor.AutoCloseOutputStream output =
                     new ParcelFileDescriptor.AutoCloseOutputStream(pipe[1])) {
            byte[] buffer = new byte[4 * 1024 * 1024];
            while (received < contentLength) {
                int requested = (int) Math.min(buffer.length, contentLength - received);
                int count = input.read(buffer, 0, requested);
                if (count < 0) {
                    throw new java.io.EOFException(
                            "Connection closed after " + received + " of " + contentLength + " bytes"
                    );
                }
                if (count == 0) continue;
                output.write(buffer, 0, count);
                received += count;
            }
            output.flush();
        }

        // getDirectStreamFileStatus waits on a completion latch in the UserService.
        // This avoids a 100ms polling delay after every individual file.
        JSONObject status = new JSONObject(userService.getDirectStreamFileStatus(fileId));
        String fileState = status.optString("state");
        if ("complete".equals(fileState)) {
            return new JSONObject().put("accepted", true)
                    .put("copiedBytes", expectedSize)
                    .put("relativePath", relativePath);
        }
        return new JSONObject().put("accepted", false)
                .put("error", status.optString("error", "Shizuku file writer failed"))
                .put("relativePath", relativePath);
    }

    private JSONObject health() throws Exception {
        boolean binder = Shizuku.pingBinder();
        boolean permission = binder && Shizuku.checkSelfPermission() == PackageManager.PERMISSION_GRANTED;
        boolean serviceReady = userService != null;
        JSONObject result = new JSONObject();
        result.put("state", state);
        result.put("error", error);
        result.put("binder", binder);
        result.put("permission", permission);
        result.put("userService", serviceReady);
        result.put("bindingService", bindingService);
        result.put("serviceBound", serviceBound);
        result.put("permissionRequestInFlight", permissionRequestInFlight);
        result.put("uid", serviceReady ? userService.ping() : "");
        result.put("manufacturer", android.os.Build.MANUFACTURER);
        result.put("model", android.os.Build.MODEL);
        result.put("sdk", android.os.Build.VERSION.SDK_INT);
        result.put("ready", state.startsWith("ready_") && serviceReady);
        result.put("pubgTreePermission", hasPersistedPubgTreePermission());
        result.put("flashWorkflow", isPubgFlashWorkflow());
        result.put("flashState", flashJobId.isEmpty() || jobs.get(flashJobId) == null
                ? "idle" : jobs.get(flashJobId).optString("state", "unknown"));
        result.put("monitorWorkflow", isTransferMonitorWorkflow());
        result.put("monitorJobId", monitorJobId);
        return result;
    }

    private void updateJob(String jobId, String jobState, boolean success, String message,
                           long copied, long total, int copiedFiles, int totalFiles, long started) {
        try {
            JSONObject status = new JSONObject();
            status.put("state", jobState);
            status.put("success", success);
            status.put("error", message);
            status.put("copiedBytes", copied);
            status.put("totalBytes", total);
            status.put("copiedFiles", copiedFiles);
            status.put("totalFiles", totalFiles);
            status.put("percent", total > 0 ? Math.min(100, (int) (copied * 100L / total))
                    : (success ? 100 : 0));
            long elapsed = Math.max(1L, System.currentTimeMillis() - started);
            status.put("bytesPerSecond", copied * 1000L / elapsed);
            jobs.put(jobId, status);
        } catch (Throwable ignored) {
        }
    }

    private void writeResponse(Socket client, int code, JSONObject body) throws Exception {
        if (client == null || client.isClosed()) return;
        byte[] bytes = body.toString().getBytes(StandardCharsets.UTF_8);
        String reason = code == 200 ? "OK" : (code == 403 ? "Forbidden" : "Error");
        String header = "HTTP/1.1 " + code + " " + reason + "\r\n"
                + "Content-Type: application/json; charset=utf-8\r\n"
                + "Content-Length: " + bytes.length + "\r\n"
                + "Connection: close\r\n\r\n";
        OutputStream output = client.getOutputStream();
        output.write(header.getBytes(StandardCharsets.ISO_8859_1));
        output.write(bytes);
        output.flush();
    }

    private void scheduleShutdownAfterResponse() {
        workers.execute(() -> {
            try {
                Thread.sleep(250L);
            } catch (InterruptedException interrupted) {
                Thread.currentThread().interrupt();
            }

            try {
                if (userService != null || serviceBound || bindingService) {
                    Shizuku.unbindUserService(serviceArgs, serviceConnection, true);
                }
            } catch (Throwable failure) {
                android.util.Log.w("KafiaNetBridge", "Could not unbind Shizuku UserService during cleanup", failure);
            } finally {
                userService = null;
                serviceBound = false;
                bindingService = false;
                permissionRequestInFlight = false;
                permissionRequestStartedAt = 0L;
                main.removeCallbacks(permissionGrantMonitor);
            }

            try {
                if (serverSocket != null) serverSocket.close();
            } catch (Exception ignored) {
            }
            main.post(this::finish);
            BridgeKeepAliveService.stopSession(this);
        });
    }

    @Override
    protected void onDestroy() {
        super.onDestroy();
        for (String jobId : directStreamDestinations.keySet()) {
            BridgeKeepAliveService.transferFinished(this, jobId);
        }
        directStreamDestinations.clear();
        BridgeKeepAliveService.stopSession(this);
        if (shizukuListenersRegistered) {
            Shizuku.removeBinderReceivedListener(binderReceived);
            Shizuku.removeBinderDeadListener(binderDead);
            Shizuku.removeRequestPermissionResultListener(permissionResult);
        }
        main.removeCallbacks(permissionGrantMonitor);
        main.removeCallbacks(progressRefresh);
        try {
            if (serverSocket != null) serverSocket.close();
        } catch (Exception ignored) {
        }
        try {
            if (userService != null || serviceBound || bindingService) {
                Shizuku.unbindUserService(serviceArgs, serviceConnection, true);
            }
        } catch (Throwable ignored) {
        }
        userService = null;
        serviceBound = false;
        bindingService = false;
        permissionRequestInFlight = false;
        workers.shutdownNow();
    }
}
