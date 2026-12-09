package com.kafianet.wifireceiver;

import android.app.Activity;
import android.Manifest;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Environment;
import android.provider.Settings;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.view.WindowManager;
import android.widget.LinearLayout;
import android.widget.ProgressBar;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

public final class MainActivity extends Activity {
    private TextView stateValue;
    private TextView addressValue;
    private TextView folderValue;
    private TextView progressFileValue;
    private TextView progressPercentValue;
    private TextView progressBytesValue;
    private LinearLayout transferCard;
    private ProgressBar transferProgress;
    private boolean receiverRegistered;
    private boolean allFilesSettingsOpened;
    private static final int REQUEST_WRITE_STORAGE = 43862;

    private final BroadcastReceiver stateReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            refreshStatus();
            refreshTransferProgress();
            if (ReceiverService.ACTION_FILE_RECEIVED.equals(intent.getAction())) {
                String name = intent.getStringExtra("name");
                long bytes = intent.getLongExtra("bytes", 0L);
                if (progressFileValue != null && name != null) {
                    progressFileValue.setText("اكتمل: " + name + " — " + formatBytes(bytes));
                }
            }
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Color.rgb(244, 247, 251));
        getWindow().setNavigationBarColor(Color.rgb(244, 247, 251));
        getWindow().getDecorView().setSystemUiVisibility(
                View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        setContentView(createContent());
        refreshStatus();
        refreshTransferProgress();
    }

    @Override
    protected void onStart() {
        super.onStart();
        ensureStorageAccessAndStart();
        refreshStatus();
        refreshTransferProgress();
    }

    @Override
    protected void onResume() {
        super.onResume();
        registerStateReceiver();
        if (hasStorageAccess()) {
            allFilesSettingsOpened = false;
            startControlService();
        } else if (allFilesSettingsOpened) {
            allFilesSettingsOpened = false;
            Toast.makeText(this,
                    "يلزم السماح بإدارة الملفات لإنشاء مجلد كافية نت في جذر الهاتف.",
                    Toast.LENGTH_LONG).show();
        }
        refreshStatus();
        refreshTransferProgress();
    }

    @Override
    protected void onPause() {
        unregisterStateReceiver();
        super.onPause();
    }

    @Override
    protected void onStop() {
        // The foreground ReceiverService owns networking and active uploads.
        // Leaving or swiping away this Activity must never interrupt a transfer.
        super.onStop();
    }

    private View createContent() {
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        scroll.setBackgroundColor(Color.rgb(244, 247, 251));

        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        page.setPadding(dp(22), dp(28), dp(22), dp(28));
        page.setLayoutDirection(View.LAYOUT_DIRECTION_RTL);
        scroll.addView(page);

        TextView title = text("CN PlayHub", 27, Color.rgb(22, 43, 69), true);
        title.setGravity(Gravity.RIGHT);
        page.addView(title);

        LinearLayout statusCard = card(page);
        TextView statusCaption = text("حالة الاتصال بالكمبيوتر", 13,
                Color.rgb(91, 108, 128), false);
        statusCaption.setGravity(Gravity.RIGHT);
        statusCard.addView(statusCaption);

        stateValue = text("في انتظار تشغيل CN PlayHub", 20,
                Color.rgb(32, 132, 82), true);
        stateValue.setGravity(Gravity.RIGHT);
        addGap(statusCard, 8);
        statusCard.addView(stateValue);

        addressValue = text("منفذ استقبال الملفات مغلق", 14,
                Color.rgb(22, 43, 69), false);
        addressValue.setTextDirection(View.TEXT_DIRECTION_LTR);
        addressValue.setGravity(Gravity.LEFT);
        addGap(statusCard, 8);
        statusCard.addView(addressValue);

        transferCard = card(page);
        TextView transferCaption = text("تقدم نقل الملفات", 14,
                Color.rgb(22, 43, 69), true);
        transferCaption.setGravity(Gravity.RIGHT);
        transferCard.addView(transferCaption);

        progressFileValue = text("لا يوجد نقل نشط", 13,
                Color.rgb(50, 70, 92), false);
        progressFileValue.setGravity(Gravity.RIGHT);
        addGap(transferCard, 10);
        transferCard.addView(progressFileValue);

        transferProgress = new ProgressBar(this, null,
                android.R.attr.progressBarStyleHorizontal);
        transferProgress.setMax(100);
        transferProgress.setProgress(0);
        LinearLayout.LayoutParams progressParams = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(12));
        progressParams.topMargin = dp(10);
        transferCard.addView(transferProgress, progressParams);

        progressPercentValue = text("0%", 23, Color.rgb(32, 132, 82), true);
        progressPercentValue.setGravity(Gravity.CENTER);
        addGap(transferCard, 6);
        transferCard.addView(progressPercentValue);

        progressBytesValue = text("0 B / 0 B", 12,
                Color.rgb(91, 108, 128), false);
        progressBytesValue.setGravity(Gravity.CENTER);
        addGap(transferCard, 3);
        transferCard.addView(progressBytesValue);

        LinearLayout infoCard = card(page);
        TextView folderCaption = text("مجلد الملفات المستلمة", 13,
                Color.rgb(91, 108, 128), false);
        folderCaption.setGravity(Gravity.RIGHT);
        infoCard.addView(folderCaption);

        folderValue = text("", 14, Color.rgb(22, 43, 69), false);
        folderValue.setGravity(Gravity.RIGHT);
        addGap(infoCard, 7);
        infoCard.addView(folderValue);

        transferCard.setVisibility(View.GONE);
        return scroll;
    }

    private LinearLayout card(LinearLayout parent) {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(dp(18), dp(18), dp(18), dp(18));
        layout.setBackgroundColor(Color.WHITE);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(18);
        parent.addView(layout, params);
        return layout;
    }

    private TextView text(String value, int size, int color, boolean bold) {
        TextView view = new TextView(this);
        view.setText(value);
        view.setTextSize(size);
        view.setTextColor(color);
        if (bold) view.setTypeface(null, android.graphics.Typeface.BOLD);
        view.setIncludeFontPadding(true);
        return view;
    }

    private void addGap(LinearLayout parent, int heightDp) {
        View gap = new View(this);
        parent.addView(gap, new LinearLayout.LayoutParams(1, dp(heightDp)));
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private boolean hasStorageAccess() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            return Environment.isExternalStorageManager();
        }
        return checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                == PackageManager.PERMISSION_GRANTED;
    }

    private void ensureStorageAccessAndStart() {
        if (hasStorageAccess()) {
            startControlService();
            return;
        }
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            if (allFilesSettingsOpened) return;
            allFilesSettingsOpened = true;
            try {
                Intent intent = new Intent(
                        Settings.ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION,
                        Uri.parse("package:" + getPackageName())
                );
                startActivity(intent);
            } catch (RuntimeException unavailable) {
                try {
                    startActivity(new Intent(Settings.ACTION_MANAGE_ALL_FILES_ACCESS_PERMISSION));
                } catch (RuntimeException error) {
                    Toast.makeText(this, "تعذر فتح إعدادات صلاحية الملفات: " + error.getMessage(),
                            Toast.LENGTH_LONG).show();
                }
            }
            return;
        }
        if (checkSelfPermission(Manifest.permission.WRITE_EXTERNAL_STORAGE)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(
                    new String[]{Manifest.permission.WRITE_EXTERNAL_STORAGE},
                    REQUEST_WRITE_STORAGE
            );
        }
    }

    @Override
    public void onRequestPermissionsResult(
            int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQUEST_WRITE_STORAGE) {
            if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                startControlService();
            } else {
                Toast.makeText(this,
                        "يلزم إذن التخزين حتى يستقبل التطبيق الملفات داخل كافية نت.",
                        Toast.LENGTH_LONG).show();
            }
        }
    }

    private void startControlService() {
        if (!hasStorageAccess()) return;
        Intent intent = new Intent(this, ReceiverService.class);
        intent.setAction(ReceiverService.ACTION_CONTROL_START);
        try {
            // Called from the visible Activity. Start as a normal service so
            // idle discovery does not create a permanent foreground notification.
            startService(intent);
        } catch (RuntimeException error) {
            Toast.makeText(this, "تعذر تشغيل خدمة CN PlayHub: " + error.getMessage(),
                    Toast.LENGTH_LONG).show();
        }
    }

    private void refreshStatus() {
        if (stateValue == null) return;
        android.content.SharedPreferences prefs =
                getSharedPreferences(ReceiverService.PREFS, MODE_PRIVATE);
        boolean running = prefs.getBoolean("running", false);
        String state = prefs.getString("detail", "");
        String ip = prefs.getString("ip", "");

        stateValue.setText(state == null || state.isEmpty()
                ? (running ? "جاهز لاستقبال الملفات" : "في انتظار تشغيل CN PlayHub")
                : state);
        stateValue.setTextColor(running
                ? Color.rgb(32, 132, 82) : Color.rgb(91, 108, 128));
        addressValue.setText(running && ip != null && !ip.isEmpty()
                ? "http://" + ip + ":" + ReceiverService.PORT
                : "منفذ استقبال الملفات مغلق");

        String folder = new java.io.File(
                Environment.getExternalStorageDirectory(), "كافية نت"
        ).getAbsolutePath();
        folderValue.setText(folder);
    }

    private void refreshTransferProgress() {
        if (transferCard == null) return;
        android.content.SharedPreferences prefs =
                getSharedPreferences(ReceiverService.PREFS, MODE_PRIVATE);
        boolean active = prefs.getBoolean("transfer_active", false);
        int percent = Math.max(0, Math.min(100, prefs.getInt("transfer_percent", 0)));
        String file = prefs.getString("transfer_file", "");
        long received = prefs.getLong("transfer_received", 0L);
        long total = prefs.getLong("transfer_total", 0L);
        int fileIndex = prefs.getInt("transfer_file_index", 0);
        int fileCount = prefs.getInt("transfer_file_count", 0);
        String result = prefs.getString("transfer_result", "");

        transferCard.setVisibility(active || percent > 0 ? View.VISIBLE : View.GONE);
        transferProgress.setProgress(percent);
        progressPercentValue.setText(percent + "%");
        String label = active ? "يتم استقبال: " : (percent >= 100 ? "اكتمل: " : "توقف: ");
        if (file != null && !file.isEmpty()) label += file;
        if (fileCount > 0) label += " — ملف " + Math.max(1, fileIndex) + " من " + fileCount;
        if (!active && result != null && !result.isEmpty()) label = result + (file == null ? "" : " — " + file);
        progressFileValue.setText(label);
        progressBytesValue.setText(formatBytes(received) + " / " + formatBytes(total));

        if (active) {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        } else {
            getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
        }
    }

    private void registerStateReceiver() {
        if (receiverRegistered) return;
        IntentFilter filter = new IntentFilter();
        filter.addAction(ReceiverService.ACTION_STATE);
        filter.addAction(ReceiverService.ACTION_FILE_RECEIVED);
        filter.addAction(ReceiverService.ACTION_TRANSFER_PROGRESS);
        filter.addAction(ReceiverService.ACTION_TRANSFER_FINISHED);
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(stateReceiver, filter, Context.RECEIVER_NOT_EXPORTED);
        } else {
            registerReceiver(stateReceiver, filter);
        }
        receiverRegistered = true;
    }

    private void unregisterStateReceiver() {
        if (!receiverRegistered) return;
        try {
            unregisterReceiver(stateReceiver);
        } catch (IllegalArgumentException ignored) {
        }
        receiverRegistered = false;
    }

    private String formatBytes(long bytes) {
        if (bytes < 1024) return bytes + " B";
        double value = bytes;
        String[] units = {"KB", "MB", "GB", "TB"};
        int index = -1;
        do {
            value /= 1024.0;
            index++;
        } while (value >= 1024.0 && index < units.length - 1);
        return String.format(java.util.Locale.US, "%.2f %s", value, units[index]);
    }
}
