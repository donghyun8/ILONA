package com.example.irona;

import android.app.KeyguardManager;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import android.os.Bundle;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;
import android.view.WindowManager;
import androidx.appcompat.app.AppCompatActivity;

/**
 * 화면이 꺼져 있거나 잠겨 있을 때 화면을 깨우고 내비게이션을 실행하는 브릿지 액티비티
 */
public class WakeUpActivity extends AppCompatActivity {
    private static final String TAG = "WakeUpActivity";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        // 1. 화면 깨우기 및 잠금 화면 위에 표시 설정
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
            setShowWhenLocked(true);
            setTurnScreenOn(true);
            KeyguardManager km = (KeyguardManager) getSystemService(Context.KEYGUARD_SERVICE);
            if (km != null) {
                km.requestDismissKeyguard(this, null);
            }
        } else {
            getWindow().addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
                    | WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON
                    | WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON
                    | WindowManager.LayoutParams.FLAG_DISMISS_KEYGUARD);
        }

        // 2. 인텐트 데이터 읽기
        String name = getIntent().getStringExtra("name");
        double lat = getIntent().getDoubleExtra("lat", 0);
        double lon = getIntent().getDoubleExtra("lon", 0);

        Log.d(TAG, "WakeUpActivity triggered. Launching navigation as soon as possible...");

        // 3. 0.2초 대기 후 내비게이션 실행 (시스템이 깨어날 최소한의 시간 확보)
        new Handler(Looper.getMainLooper()).postDelayed(() -> {
            Log.d(TAG, "Launching navigation from WakeUpActivity: " + name);
            String result = NavigationHelper.startNavigation(this, name, lat, lon);
            
            // 서비스로 실행 결과 전송 (ACK 보고용)
            Intent ackIntent = new Intent(com.example.irona.service.MonitoringService.ACTION_ACK);
            ackIntent.putExtra("guidance_id", getIntent().getStringExtra("guidance_id"));
            ackIntent.putExtra("launched", "success".equals(result));
            ackIntent.putExtra("reason", result);
            ackIntent.setPackage(getPackageName());
            sendBroadcast(ackIntent);

            finish();
        }, 500);
    }
}
