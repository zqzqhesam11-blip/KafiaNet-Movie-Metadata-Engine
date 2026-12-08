package com.kafianet.wifireceiver;

import android.Manifest;
import android.app.Activity;
import android.content.BroadcastReceiver;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.content.res.ColorStateList;
import android.graphics.Color;
import android.os.Build;
import android.os.Bundle;
import android.view.Gravity;
import android.view.View;
import android.widget.Button;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;
import android.widget.Toast;

public final class MainActivity extends Activity {
    private static final int REQUEST_NOTIFICATIONS = 701;
    private static final int REQUEST_WIFI_PERMISSION = 702;
    private TextView stateValue;
    private TextView addressValue;
    private TextView tokenValue;
    private TextView folderValue;
    private TextView lastEventValue;
    private boolean receiverRegistered;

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
        if (getSharedPreferences(ReceiverService.PREFS, MODE_PRIVATE)
                .getBoolean("auto_start_enabled", false)) {
            if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
                    == PackageManager.PERMISSION_GRANTED) {
                startMonitorService();
            } else {
                stateValue.setText("يلزم السماح بالتعرف على اسم شبكة Wi-Fi");
            }
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        registerStateReceiver();
        refreshStatus();
    }

    @Override
    protected void onPause() {
        unregisterStateReceiver();
        super.onPause();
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

        TextView subtitle = text("WiFi Receiver — تطبيق استقبال مستقل", 14,
                Color.rgb(91, 108, 128), false);
        subtitle.setGravity(Gravity.RIGHT);
        addGap(page, 8);
        page.addView(subtitle);

        LinearLayout statusCard = card(page);
        TextView statusCaption = text("حالة الاستقبال", 13, Color.rgb(91, 108, 128), false);
        statusCaption.setGravity(Gravity.RIGHT);
        statusCard.addView(statusCaption);
        stateValue = text("متوقف", 21, Color.rgb(170, 55, 55), true);
        stateValue.setGravity(Gravity.RIGHT);
        addGap(statusCard, 8);
        statusCard.addView(stateValue);

        TextView addressCaption = text("عنوان الاتصال داخل الشبكة", 13,
                Color.rgb(91, 108, 128), false);
        addressCaption.setGravity(Gravity.RIGHT);
        addGap(statusCard, 16);
        statusCard.addView(addressCaption);
        addressValue = text("—", 16, Color.rgb(22, 43, 69), true);
        addressValue.setTextDirection(View.TEXT_DIRECTION_LTR);
        addressValue.setGravity(Gravity.LEFT);
        addGap(statusCard, 5);
        statusCard.addView(addressValue);

        TextView tokenCaption = text("رمز جلسة الاستقبال المؤقت", 13,
                Color.rgb(91, 108, 128), false);
        tokenCaption.setGravity(Gravity.RIGHT);
        addGap(statusCard, 16);
        statusCard.addView(tokenCaption);
        tokenValue = text("يظهر عند تشغيل الاستقبال", 15, Color.rgb(22, 43, 69), true);
        tokenValue.setTextDirection(View.TEXT_DIRECTION_LTR);
        tokenValue.setGravity(Gravity.LEFT);
        addGap(statusCard, 5);
        statusCard.addView(tokenValue);

        Button copyToken = button("نسخ رمز الجلسة");
        copyToken.setOnClickListener(v -> copyToken());
        addGap(statusCard, 10);
        statusCard.addView(copyToken);

        Button start = button("تفعيل الاستقبال التلقائي على شبكة هشام الريمي");
        start.setBackgroundTintList(ColorStateList.valueOf(Color.rgb(22, 119, 210)));
        start.setTextColor(Color.WHITE);
        start.setOnClickListener(v -> requestPermissionAndStart());
        addGap(page, 16);
        page.addView(start);

        Button stop = button("إيقاف الاستقبال");
        stop.setBackgroundTintList(ColorStateList.valueOf(Color.rgb(226, 232, 240)));
        stop.setTextColor(Color.rgb(43, 57, 74));
        stop.setOnClickListener(v -> stopReceiver());
        addGap(page, 8);
        page.addView(stop);

        LinearLayout infoCard = card(page);
        TextView folderCaption = text("مكان حفظ ملفات الاختبار", 13,
                Color.rgb(91, 108, 128), false);
        folderCaption.setGravity(Gravity.RIGHT);
        infoCard.addView(folderCaption);
        folderValue = text("مجلد التطبيق الخاص", 14, Color.rgb(22, 43, 69), false);
        folderValue.setGravity(Gravity.RIGHT);
        addGap(infoCard, 6);
        infoCard.addView(folderValue);

        lastEventValue = text("لم يصل أي ملف بعد", 13, Color.rgb(50, 115, 78), false);
        lastEventValue.setGravity(Gravity.RIGHT);
        addGap(infoCard, 12);
        infoCard.addView(lastEventValue);

        TextView notes = text(
                "يعمل الاستقبال تلقائيًا بعد تفعيله، حتى بعد إعادة تشغيل الهاتف، " +
                "ولكن فقط عند الاتصال بشبكة Wi-Fi التي اسمها «" + ReceiverService.TARGET_SSID + "». " +
                "إذن الموقع مطلوب من أندرويد لقراءة اسم الشبكة محليًا فقط؛ لا يرسل التطبيق موقعك. " +
                "لا يحتاج ADB أو Shizuku، ولا يكتب داخل Android/data أو Android/obb.",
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

    private Button button(String value) {
        Button button = new Button(this);
        button.setText(value);
        button.setTextSize(15);
        button.setAllCaps(false);
        button.setMinHeight(dp(48));
        return button;
    }

    private void addGap(LinearLayout parent, int heightDp) {
        View gap = new View(this);
        parent.addView(gap, new LinearLayout.LayoutParams(1, dp(heightDp)));
    }

    private int dp(int value) {
        return Math.round(value * getResources().getDisplayMetrics().density);
    }

    private void requestPermissionAndStart() {
        if (checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
                != PackageManager.PERMISSION_GRANTED) {
            new android.app.AlertDialog.Builder(this)
                    .setTitle("إذن التعرف على شبكة Wi-Fi")
                    .setMessage("يطلب أندرويد إذن الموقع الدقيق حتى يسمح للتطبيق بقراءة اسم شبكة Wi-Fi الحالية. يستخدم CN PlayHub هذا الإذن محليًا لمطابقة اسم الشبكة «"
                            + ReceiverService.TARGET_SSID
                            + "» فقط، ولا يجمع موقعك أو يرسله.")
                    .setPositiveButton("متابعة", (dialog, which) ->
                            requestPermissions(new String[]{
                                    Manifest.permission.ACCESS_FINE_LOCATION,
                                    Manifest.permission.ACCESS_COARSE_LOCATION},
                                    REQUEST_WIFI_PERMISSION))
                    .setNegativeButton("إلغاء", null)
                    .show();
            return;
        }
        requestNotificationPermissionOrEnable();
    }

    private void requestNotificationPermissionOrEnable() {
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS},
                    REQUEST_NOTIFICATIONS);
            return;
        }
        enableAutoMonitor();
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQUEST_WIFI_PERMISSION) {
            if (grantResults.length > 0
                    && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
                requestNotificationPermissionOrEnable();
            } else {
                Toast.makeText(this,
                        "لم يُمنح إذن قراءة اسم شبكة Wi-Fi؛ لن يبدأ التشغيل التلقائي.",
                        Toast.LENGTH_LONG).show();
            }
        } else if (requestCode == REQUEST_NOTIFICATIONS) {
            enableAutoMonitor();
        }
    }

    private void enableAutoMonitor() {
        android.location.LocationManager locationManager =
                (android.location.LocationManager) getSystemService(LOCATION_SERVICE);
        boolean locationEnabled = locationManager != null
                && (Build.VERSION.SDK_INT >= 28
                    ? locationManager.isLocationEnabled()
                    : locationManager.isProviderEnabled(android.location.LocationManager.NETWORK_PROVIDER)
                        || locationManager.isProviderEnabled(android.location.LocationManager.GPS_PROVIDER));
        if (!locationEnabled) {
            new android.app.AlertDialog.Builder(this)
                    .setTitle("فعّل خدمات الموقع")
                    .setMessage("يجب أن تكون خدمات الموقع مفعّلة في إعدادات أندرويد حتى يسمح النظام بقراءة اسم شبكة Wi-Fi. لا يستخدم التطبيق GPS لتحديد موقعك.")
                    .setPositiveButton("فتح الإعدادات", (dialog, which) ->
                            startActivity(new Intent(android.provider.Settings.ACTION_LOCATION_SOURCE_SETTINGS)))
                    .setNegativeButton("لاحقًا", null)
                    .show();
            return;
        }

        getSharedPreferences(ReceiverService.PREFS, MODE_PRIVATE).edit()
                .putBoolean("auto_start_enabled", true)
                .apply();
        startMonitorService();
        Toast.makeText(this,
                "تم تفعيل المراقبة؛ لن يعمل الاستقبال إلا على شبكة «"
                        + ReceiverService.TARGET_SSID + "»",
                Toast.LENGTH_LONG).show();
    }

    private void startMonitorService() {
        Intent intent = new Intent(this, ReceiverService.class);
        intent.setAction(ReceiverService.ACTION_MONITOR);
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(intent);
            } else {
                startService(intent);
            }
        } catch (RuntimeException error) {
            Toast.makeText(this, "تعذر تشغيل مراقبة الشبكة: " + error.getMessage(),
                    Toast.LENGTH_LONG).show();
        }
    }

    private void stopReceiver() {
        getSharedPreferences(ReceiverService.PREFS, MODE_PRIVATE).edit()
                .putBoolean("auto_start_enabled", false).apply();
        Intent intent = new Intent(this, ReceiverService.class);
        intent.setAction(ReceiverService.ACTION_STOP);
        startService(intent);
    }

    private void copyToken() {
        String token = getSharedPreferences(ReceiverService.PREFS, MODE_PRIVATE)
                .getString("token", "");
        if (token == null || token.length() < 16) {
            Toast.makeText(this, "شغّل الاستقبال أولاً", Toast.LENGTH_SHORT).show();
            return;
        }
        ClipboardManager clipboard = (ClipboardManager) getSystemService(CLIPBOARD_SERVICE);
        clipboard.setPrimaryClip(ClipData.newPlainText("CN PlayHub session token", token));
        Toast.makeText(this, "تم نسخ رمز الجلسة", Toast.LENGTH_SHORT).show();
    }

    private void refreshStatus() {
        if (stateValue == null) return;
        android.content.SharedPreferences prefs =
                getSharedPreferences(ReceiverService.PREFS, MODE_PRIVATE);
        boolean running = prefs.getBoolean("running", false);
        String state = prefs.getString("detail", "");
        String ip = prefs.getString("ip", "");
        String token = prefs.getString("token", "");
        stateValue.setText(state == null || state.isEmpty()
                ? (running ? "جاهز لاستقبال الاتصال" : "متوقف")
                : state);
        stateValue.setTextColor(running ? Color.rgb(32, 132, 82) : Color.rgb(170, 55, 55));
        addressValue.setText(running && ip != null && !ip.isEmpty()
                ? "http://" + ip + ":" + ReceiverService.PORT
                : "لا يوجد اتصال استقبال نشط");
        tokenValue.setText(running && token != null && !token.isEmpty() ? token : "—");
        java.io.File external = getExternalFilesDir(android.os.Environment.DIRECTORY_DOWNLOADS);
        String folder = external == null ? "مساحة التطبيق الداخلية"
                : new java.io.File(external, "CNPlayHubReceived").getAbsolutePath();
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
