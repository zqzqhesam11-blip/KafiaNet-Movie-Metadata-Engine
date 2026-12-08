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
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

public final class MainActivity extends Activity {
    private TextView stateValue;
    private TextView addressValue;
    private TextView folderValue;
    private TextView lastEventValue;
    private boolean receiverRegistered;
    private boolean allFilesSettingsOpened;
    private static final int REQUEST_WRITE_STORAGE = 43862;

    private final BroadcastReceiver stateReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            refreshStatus();
            if (ReceiverService.ACTION_FILE_RECEIVED.equals(intent.getAction())
                    && lastEventValue != null) {
                String name = intent.getStringExtra("name");
                long bytes = intent.getLongExtra("bytes", 0L);
                lastEventValue.setText("آخر ملف: " + (name == null ? "ملف" : name)
                        + " — " + formatBytes(bytes));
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
    }

    @Override
    protected void onStart() {
        super.onStart();
        ensureStorageAccessAndStart();
        refreshStatus();
    }

    @Override
    protected void onResume() {
        super.onResume();
        registerStateReceiver();
        if (hasStorageAccess()) {
            allFilesSettingsOpened = false;
            startReceiverService();
        } else if (allFilesSettingsOpened) {
            allFilesSettingsOpened = false;
            Toast.makeText(this,
                    "يلزم السماح بإدارة الملفات لإنشاء مجلد كافية نت في جذر الهاتف.",
                    Toast.LENGTH_LONG).show();
        }
        refreshStatus();
    }

    @Override
    protected void onPause() {
        unregisterStateReceiver();
        super.onPause();
    }

    @Override
    protected void onStop() {
        stopReceiverService();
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

        TextView subtitle = text("WiFi Receiver — استقبال مباشر عبر الشبكة", 14,
                Color.rgb(91, 108, 128), false);
        subtitle.setGravity(Gravity.RIGHT);
        addGap(page, 8);
        page.addView(subtitle);

        LinearLayout statusCard = card(page);
        TextView statusCaption = text("حالة الاستقبال", 13,
                Color.rgb(91, 108, 128), false);
        statusCaption.setGravity(Gravity.RIGHT);
        statusCard.addView(statusCaption);

        stateValue = text("جاري تشغيل الاستقبال...", 21,
                Color.rgb(32, 132, 82), true);
        stateValue.setGravity(Gravity.RIGHT);
        addGap(statusCard, 8);
        statusCard.addView(stateValue);

        TextView addressCaption = text("عنوان الهاتف لاستقبال الملفات", 13,
                Color.rgb(91, 108, 128), false);
        addressCaption.setGravity(Gravity.RIGHT);
        addGap(statusCard, 16);
        statusCard.addView(addressCaption);

        addressValue = text("جارٍ تحديد عنوان الشبكة...", 16,
                Color.rgb(22, 43, 69), true);
        addressValue.setTextDirection(View.TEXT_DIRECTION_LTR);
        addressValue.setGravity(Gravity.LEFT);
        addGap(statusCard, 5);
        statusCard.addView(addressValue);

        LinearLayout infoCard = card(page);
        TextView folderCaption = text("مكان حفظ الملفات المستلمة", 13,
                Color.rgb(91, 108, 128), false);
        folderCaption.setGravity(Gravity.RIGHT);
        infoCard.addView(folderCaption);

        folderValue = text("مجلد التطبيق الخاص", 14,
                Color.rgb(22, 43, 69), false);
        folderValue.setGravity(Gravity.RIGHT);
        addGap(infoCard, 6);
        infoCard.addView(folderValue);

        lastEventValue = text("لم يصل أي ملف بعد", 13,
                Color.rgb(50, 115, 78), false);
        lastEventValue.setGravity(Gravity.RIGHT);
        addGap(infoCard, 12);
        infoCard.addView(lastEventValue);

        TextView notes = text(
                "يبدأ الاستقبال تلقائيًا بمجرد فتح التطبيق بعد السماح بالوصول إلى الملفات. "
                        + "يتوقف الاستقبال عند مغادرة التطبيق، ولا يعمل تلقائيًا بعد إعادة تشغيل الهاتف. "
                        + "لا يحتاج إلى إذن الموقع أو اسم شبكة محدد أو رمز جلسة. "
                        + "يحفظ الملفات في كافية نت بجذر الذاكرة المشتركة. "
                        + "على Android 11 فما بعد يلزم السماح بإدارة كل الملفات لهذا الغرض. "
                        + "لا يحتاج ADB أو Shizuku، ولا يكتب داخل Android/data أو Android/obb.",
                13, Color.rgb(91, 108, 128), false);
        notes.setGravity(Gravity.RIGHT);
        notes.setLineSpacing(dp(4), 1.0f);
        addGap(page, 18);
        page.addView(notes);

        return scroll;
    }

    private LinearLayout card(LinearLayout parent) {
        LinearLayout layout = new LinearLayout(this);
        layout.setOrientation(LinearLayout.VERTICAL);
        layout.setPadding(dp(18), dp(18), dp(18), dp(18));
        layout.setBackgroundColor(Color.WHITE);
        LinearLayout.LayoutParams params = new LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT);
        params.topMargin = dp(22);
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
            startReceiverService();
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
                startReceiverService();
            } else {
                Toast.makeText(this,
                        "يلزم إذن التخزين حتى يستقبل التطبيق الملفات داخل كافية نت.",
                        Toast.LENGTH_LONG).show();
            }
        }
    }

    private void startReceiverService() {
        if (!hasStorageAccess()) return;
        Intent intent = new Intent(this, ReceiverService.class);
        intent.setAction(ReceiverService.ACTION_START);
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(intent);
            } else {
                startService(intent);
            }
        } catch (RuntimeException error) {
            Toast.makeText(this, "تعذر تشغيل الاستقبال: " + error.getMessage(),
                    Toast.LENGTH_LONG).show();
        }
    }

    private void stopReceiverService() {
        stopService(new Intent(this, ReceiverService.class));
    }

    private void refreshStatus() {
        if (stateValue == null) return;
        android.content.SharedPreferences prefs =
                getSharedPreferences(ReceiverService.PREFS, MODE_PRIVATE);
        boolean running = prefs.getBoolean("running", false);
        String state = prefs.getString("detail", "");
        String ip = prefs.getString("ip", "");

        stateValue.setText(state == null || state.isEmpty()
                ? (running ? "جاهز لاستقبال الملفات" : "الاستقبال متوقف")
                : state);
        stateValue.setTextColor(running
                ? Color.rgb(32, 132, 82) : Color.rgb(170, 55, 55));
        addressValue.setText(running && ip != null && !ip.isEmpty()
                ? "http://" + ip + ":" + ReceiverService.PORT
                : "لا يوجد عنوان استقبال نشط");

        String folder = new java.io.File(
                Environment.getExternalStorageDirectory(), "كافية نت"
        ).getAbsolutePath();
        folderValue.setText(folder);
    }

    private void registerStateReceiver() {
        if (receiverRegistered) return;
        IntentFilter filter = new IntentFilter();
        filter.addAction(ReceiverService.ACTION_STATE);
        filter.addAction(ReceiverService.ACTION_FILE_RECEIVED);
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
