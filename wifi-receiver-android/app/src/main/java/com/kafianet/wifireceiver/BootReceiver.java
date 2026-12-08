package com.kafianet.wifireceiver;

import android.Manifest;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.os.Build;

public final class BootReceiver extends BroadcastReceiver {
    @Override
    public void onReceive(Context context, Intent intent) {
        if (intent == null || !Intent.ACTION_BOOT_COMPLETED.equals(intent.getAction())) {
            return;
        }

        SharedPreferences prefs = context.getSharedPreferences(
                ReceiverService.PREFS, Context.MODE_PRIVATE);
        if (!prefs.getBoolean("auto_start_enabled", false)) {
            return;
        }

        if (Build.VERSION.SDK_INT >= 23
                && context.checkSelfPermission(Manifest.permission.ACCESS_FINE_LOCATION)
                != PackageManager.PERMISSION_GRANTED) {
            prefs.edit()
                    .putBoolean("running", false)
                    .putString("detail", "افتح التطبيق واسمح بالتعرف على شبكة Wi-Fi لتفعيل التشغيل التلقائي")
                    .putString("ip", "")
                    .putString("token", "")
                    .apply();
            return;
        }

        Intent service = new Intent(context, ReceiverService.class);
        service.setAction(ReceiverService.ACTION_MONITOR);
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                context.startForegroundService(service);
            } else {
                context.startService(service);
            }
        } catch (RuntimeException error) {
            prefs.edit()
                    .putBoolean("running", false)
                    .putString("detail", "تعذر تشغيل المراقبة بعد الإقلاع: " + error.getMessage())
                    .putString("ip", "")
                    .putString("token", "")
                    .apply();
        }
    }
}
