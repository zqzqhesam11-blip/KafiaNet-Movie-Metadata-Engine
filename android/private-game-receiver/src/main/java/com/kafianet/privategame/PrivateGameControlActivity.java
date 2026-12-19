package com.kafianet.privategame;

import android.app.Activity;
import android.content.Intent;
import android.os.Build;
import android.os.Bundle;

public final class PrivateGameControlActivity extends Activity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        Intent incoming = getIntent();
        String command = incoming == null ? "start"
                : incoming.getStringExtra("command");
        boolean stop = "stop".equalsIgnoreCase(command);

        Intent service = new Intent(this, PrivateGameReceiverService.class);
        service.setAction(stop
                ? PrivateGameReceiverService.ACTION_STOP
                : PrivateGameReceiverService.ACTION_START);
        if (!stop) {
            String token = incoming == null ? null : incoming.getStringExtra("token");
            if (token == null || token.length() < 24 || token.length() > 160) {
                finish();
                return;
            }
            service.putExtra("token", token);
        }

        try {
            if (stop || Build.VERSION.SDK_INT < Build.VERSION_CODES.O) {
                startService(service);
            } else {
                startForegroundService(service);
            }
        } finally {
            finish();
        }
    }
}