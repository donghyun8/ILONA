package com.example.irona;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import androidx.core.app.NotificationCompat;

public class NotificationHelper {
    public static final String MONITORING_CHANNEL_ID = "monitoring_channel";
    public static final String DROWSINESS_CHANNEL_ID = "drowsiness_alert_channel";
    public static final int MONITORING_NOTIFICATION_ID = 1001;
    
    // 알림 액션 상수
    public static final String ACTION_STOP = "com.example.irona.ACTION_STOP";
    public static final String ACTION_NAVIGATE = "com.example.irona.ACTION_NAVIGATE";

    public static void createNotificationChannels(Context context) {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            NotificationManager manager = context.getSystemService(NotificationManager.class);
            if (manager == null) return;

            NotificationChannel monitoringChannel = new NotificationChannel(
                    MONITORING_CHANNEL_ID, "졸음 감지 모니터링", NotificationManager.IMPORTANCE_LOW);
            
            NotificationChannel alertChannel = new NotificationChannel(
                    DROWSINESS_CHANNEL_ID, "졸음 경고 알림", NotificationManager.IMPORTANCE_HIGH);
            alertChannel.enableVibration(true);
            alertChannel.setVibrationPattern(new long[]{0, 500, 200, 500});

            manager.createNotificationChannel(monitoringChannel);
            manager.createNotificationChannel(alertChannel);
        }
    }

    public static Notification createMonitoringNotification(Context context, String text) {
        Intent intent = new Intent(context, MainActivity.class);
        intent.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent pendingIntent = PendingIntent.getActivity(context, 0, intent, PendingIntent.FLAG_IMMUTABLE);

        Intent stopIntent = new Intent(ACTION_STOP);
        stopIntent.setPackage(context.getPackageName());
        PendingIntent stopPendingIntent = PendingIntent.getBroadcast(context, 1, stopIntent, PendingIntent.FLAG_IMMUTABLE);

        return new NotificationCompat.Builder(context, MONITORING_CHANNEL_ID)
                .setContentTitle("졸음 감지 시스템 작동 중")
                .setContentText(text)
                .setSmallIcon(R.mipmap.ic_launcher)
                .setOngoing(true)
                .setContentIntent(pendingIntent)
                .addAction(0, "모니터링 종료", stopPendingIntent)
                .build();
    }

    /**
     * 졸음 감지 시 긴급 알림 표시
     */
    public static void showDrowsinessAlert(Context context, String eventId, String restAreaName, double lat, double lon) {
        NotificationManager manager = (NotificationManager) context.getSystemService(Context.NOTIFICATION_SERVICE);
        if (manager == null) return;

        // 1. 안내 시작 버튼 (네비게이션 연동)
        Intent navIntent = new Intent(ACTION_NAVIGATE);
        navIntent.setPackage(context.getPackageName());
        navIntent.putExtra("name", restAreaName);
        navIntent.putExtra("lat", lat);
        navIntent.putExtra("lon", lon);
        // eventId.hashCode()를 사용하여 알림별로 독립적인 PendingIntent 생성
        PendingIntent navPendingIntent = PendingIntent.getBroadcast(
                context, eventId.hashCode(), navIntent, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);

        // 2. 대시보드 열기 (MainActivity 이동)
        Intent openIntent = new Intent(context, MainActivity.class);
        openIntent.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        PendingIntent openPendingIntent = PendingIntent.getActivity(context, 2, openIntent, PendingIntent.FLAG_IMMUTABLE);

        // 3. 전체 화면 인텐트 (화면 깨우기용)
        Intent wakeUpIntent = new Intent(context, WakeUpActivity.class);
        wakeUpIntent.putExtra("guidance_id", eventId);
        wakeUpIntent.putExtra("name", restAreaName);
        wakeUpIntent.putExtra("lat", lat);
        wakeUpIntent.putExtra("lon", lon);
        wakeUpIntent.setFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_NO_USER_ACTION);
        PendingIntent wakeUpPendingIntent = PendingIntent.getActivity(
                context, eventId.hashCode() + 1, wakeUpIntent, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);

        Notification notification = new NotificationCompat.Builder(context, DROWSINESS_CHANNEL_ID)
                .setContentTitle("졸음이 감지되었습니다!")
                .setContentText("전방에 '" + restAreaName + "'가 있습니다. 쉬어가세요.")
                .setSmallIcon(R.mipmap.ic_launcher)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setCategory(NotificationCompat.CATEGORY_ALARM)
                .setFullScreenIntent(wakeUpPendingIntent, true) // 화면을 깨우는 핵심 설정
                .setAutoCancel(true)
                .setDefaults(Notification.DEFAULT_ALL)
                .addAction(0, "안내 시작", navPendingIntent)
                .addAction(0, "대시보드 열기", openPendingIntent)
                .setContentIntent(navPendingIntent)
                .build();

        manager.notify(eventId.hashCode(), notification);
    }
}