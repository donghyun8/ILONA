package com.example.irona.service;

import android.app.Notification;
import android.app.Service;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.net.Uri;
import android.os.Handler;
import android.os.IBinder;
import android.os.Looper;
import android.os.PowerManager;
import android.provider.Settings;
import android.util.Log;
import androidx.annotation.NonNull;
import androidx.core.app.NotificationCompat;
import androidx.core.content.ContextCompat;
import android.Manifest;
import com.example.irona.NavigationHelper;
import com.example.irona.NetworkDiscoveryHelper;
import com.example.irona.NotificationHelper;
import com.example.irona.R;
import java.util.HashSet;
import java.util.Set;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;
import okhttp3.WebSocket;
import okhttp3.WebSocketListener;
import org.json.JSONException;
import org.json.JSONObject;

public class MonitoringService extends Service {
    private static final String TAG = "MonitoringService";
    
    public static final String ACTION_START = "com.example.irona.ACTION_START";
    public static final String ACTION_STOP = "com.example.irona.ACTION_STOP";
    public static final String ACTION_TEST_DROWSINESS = "com.example.irona.ACTION_TEST_DROWSINESS";
    public static final String ACTION_ACK = "com.example.irona.ACTION_ACK";
    public static final String EVENT_BROADCAST = "com.example.irona.EVENT_BROADCAST";

    private OkHttpClient client;
    private WebSocket webSocket;
    private String wsUrl; 
    
    private int reconnectAttempts = 0;
    private final Handler handler = new Handler(Looper.getMainLooper());
    private boolean isClosing = false;
    private final Set<String> processedEventIds = java.util.Collections.synchronizedSet(new HashSet<>());

    private final BroadcastReceiver serviceReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            String action = intent.getAction();
            Log.d(TAG, "Service received broadcast: " + action);
            if (NotificationHelper.ACTION_STOP.equals(action)) {
                stopSelf();
            } else if (NotificationHelper.ACTION_NAVIGATE.equals(action)) {
                NavigationHelper.startNavigation(context, 
                    intent.getStringExtra("name"), 
                    intent.getDoubleExtra("lat", 0), 
                    intent.getDoubleExtra("lon", 0));
            } else if (ACTION_ACK.equals(action)) {
                String guidanceId = intent.getStringExtra("guidance_id");
                boolean launched = intent.getBooleanExtra("launched", false);
                String reason = intent.getStringExtra("reason");
                sendAck(guidanceId, launched, reason);
            }
        }
    };

    @Override
    public void onCreate() {
        super.onCreate();
        NotificationHelper.createNotificationChannels(this);
        client = new OkHttpClient();
        
        IntentFilter filter = new IntentFilter();
        filter.addAction(NotificationHelper.ACTION_STOP);
        filter.addAction(NotificationHelper.ACTION_NAVIGATE);
        filter.addAction(ACTION_ACK);
        ContextCompat.registerReceiver(this, serviceReceiver, filter, ContextCompat.RECEIVER_NOT_EXPORTED);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        if (intent != null) {
            String action = intent.getAction();
            if (ACTION_START.equals(action)) {
                isClosing = false;
                startForeground(NotificationHelper.MONITORING_NOTIFICATION_ID, 
                    NotificationHelper.createMonitoringNotification(this, "서버 연결 시도 중..."));
                connectWebSocket();
            } else if (ACTION_STOP.equals(action)) {
                stopSelf();
            } else if (ACTION_TEST_DROWSINESS.equals(action)) {
                sendTestAlert();
            }
        }
        return START_STICKY;
    }

    private void connectWebSocket() {
        if (isClosing) return;
        
        // SharedPreferences에서 최신 발견된 IP 가져오기
        String lastIp = getSharedPreferences(NetworkDiscoveryHelper.PREF_NAME, Context.MODE_PRIVATE)
                .getString(NetworkDiscoveryHelper.KEY_LAST_IP, null);
        if (lastIp != null) {
            wsUrl = "wss://" + lastIp + ":8443/ws/orin";
        } else {
            wsUrl = "wss://orin.local:8443/ws/orin"; // Fallback
        }
        Log.d(TAG, "Connecting to WebSocket: " + wsUrl);

        Request request = new Request.Builder().url(wsUrl).build();
        webSocket = client.newWebSocket(request, new WebSocketListener() {
            @Override
            public void onOpen(@NonNull WebSocket webSocket, @NonNull Response response) {
                reconnectAttempts = 0;
                Log.d(TAG, "WebSocket Connected");
                updateNotification("운행 모니터링 중 - 연결됨");
                broadcastStateToWebView("MONITORING", true);
            }

            @Override
            public void onMessage(@NonNull WebSocket webSocket, @NonNull String text) {
                // 초당 수건의 트래픽(스냅샷 등)을 거르기 위해 "snapshot" 제외하고 로그 기록 및 처리
                if (text.contains("\"type\":\"snapshot\"")) {
                    return;
                }
                Log.d(TAG, "Received message: " + text);
                handleMessage(text);
            }

            @Override
            public void onFailure(@NonNull WebSocket webSocket, @NonNull Throwable t, Response response) {
                Log.e(TAG, "WebSocket Failure: " + t.getMessage());
                broadcastStateToWebView("RECONNECTING", false);
                scheduleReconnect();
            }

            @Override
            public void onClosing(@NonNull WebSocket webSocket, int code, @NonNull String reason) {
                Log.d(TAG, "WebSocket Closing: " + reason);
            }
        });
    }

    private void handleMessage(String jsonString) {
        try {
            JSONObject msg = new JSONObject(jsonString);
            String type = msg.optString("type");
            JSONObject event = null;

            if ("event".equals(type)) {
                // Wrapped format: {"type": "event", "event": {"type": "...", ...}}
                event = msg.optJSONObject("event");
            } else if (type != null && !type.isEmpty()) {
                // Direct format: {"type": "...", ...}
                event = msg;
            }

            if (event == null) return;
            String eventType = event.optString("type");

            // 졸음 감지에 따른 내비게이션 안내 시작 이벤트 처리
            if ("rest_stop_guidance_started".equals(eventType)) {
                String guidanceId = event.optString("guidance_id", "unknown");

                // 중복 실행 방지
                if (processedEventIds.contains(guidanceId)) {
                    Log.d(TAG, "Already processed guidance event: " + guidanceId);
                    return;
                }
                processedEventIds.add(guidanceId);

                JSONObject navigation = event.optJSONObject("navigation");

                if (navigation == null || !navigation.optBoolean("allowed", false)) {
                    Log.d(TAG, "Navigation not allowed or missing for event: " + guidanceId);
                    // 안내가 허용되지 않은 경우 이유와 함께 ACK 전송
                    String reason = navigation != null ? navigation.optString("blocked_reason", "not_allowed") : "nav_missing";
                    sendAck("rest_stop_guidance_ack", "guidance_id", guidanceId, false, reason);
                    return;
                }

                String name = navigation.optString("name", "");
                double lat = navigation.optDouble("latitude", 0.0);
                double lon = navigation.optDouble("longitude", 0.0);

                if (name.isEmpty() || lat == 0.0 || lon == 0.0) {
                    Log.e(TAG, "Invalid navigation data: name=" + name + ", lat=" + lat + ", lon=" + lon);
                    sendAck(guidanceId, false, "invalid_coordinates");
                    return;
                }

                // 오디오 종료를 기다리지 않고 즉시 실행
                Log.d(TAG, "Rest stop guidance started. Launching navigation immediately.");

                // 화면 상태 확인
                PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
                boolean isScreenOn = (pm != null && pm.isInteractive());

                if (isScreenOn) {
                    // 화면이 켜져 있다면 즉시 실행
                    Log.d(TAG, "Screen is ON. Launching navigation immediately.");
                    String result = NavigationHelper.startNavigation(this, name, lat, lon);
                    sendAck("rest_stop_guidance_ack", "guidance_id", guidanceId, "success".equals(result), result);
                } else {
                    // 화면이 꺼져 있다면 WakeUpActivity가 화면을 깨우고 실행하도록 함
                    Log.d(TAG, "Screen is OFF. Letting WakeUpActivity handle navigation.");
                    wakeUpScreen();
                    // ACK는 WakeUpActivity에서 전송함
                }

                // 알림 표시 (WakeUpActivity 트리거 포함)
                NotificationHelper.showDrowsinessAlert(this, guidanceId, name, lat, lon);
                broadcastToWebView(jsonString);
            } else if ("emergency_call".equals(eventType)) {
                // 긴급 전화 트리거 이벤트 처리
                String callId = event.optString("call_id", "unknown");
                String phoneNumber = event.optString("phone_number", "");

                // 중복 실행 방지
                if (processedEventIds.contains(callId)) {
                    Log.d(TAG, "Already processed emergency call: " + callId);
                    return;
                }
                processedEventIds.add(callId);

                if (!phoneNumber.isEmpty()) {
                    Log.d(TAG, "Emergency call event received for: " + phoneNumber);
                    boolean result = makePhoneCall(phoneNumber);
                    sendAck("emergency_call_ack", "call_id", callId, result, result ? "success" : "failed");
                } else {
                    Log.w(TAG, "Emergency call event received but phone_number is missing");
                    sendAck("emergency_call_ack", "call_id", callId, false, "no_phone_number");
                }
                broadcastToWebView(jsonString);
            }
        } catch (JSONException e) {
            Log.e(TAG, "JSON Parsing failed", e);
        }
    }

    private void sendAck(String type, String idKey, String idValue, boolean launched, String reason) {
        if (webSocket == null) return;
        try {
            JSONObject ack = new JSONObject();
            ack.put("type", type);
            ack.put(idKey, idValue);
            ack.put("launched", launched);
            ack.put("reason", reason);
            webSocket.send(ack.toString());
            Log.d(TAG, "Sent ACK: " + ack.toString());
        } catch (JSONException e) {
            Log.e(TAG, "Failed to create ACK JSON", e);
        }
    }

    private void sendAck(String guidanceId, boolean launched, String reason) {
        sendAck("rest_stop_guidance_ack", "guidance_id", guidanceId, launched, reason);
    }

    private void scheduleReconnect() {
        if (isClosing) return;
        reconnectAttempts++;
        // 처음 몇 번은 더 빠르게 재연결 시도 (1s, 2s, 4s...)
        long delay = (long) Math.min(Math.pow(2, reconnectAttempts - 1) * 1000, 30000);
        Log.d(TAG, "Scheduling reconnect in " + delay + "ms (attempt " + reconnectAttempts + ")");
        handler.postDelayed(this::connectWebSocket, delay);
    }

    private void updateNotification(String text) {
        Notification notification = NotificationHelper.createMonitoringNotification(this, text);
        startForeground(NotificationHelper.MONITORING_NOTIFICATION_ID, notification);
    }

    private void wakeUpScreen() {
        PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
        if (pm != null) {
            // FULL_WAKE_LOCK과 ACQUIRE_CAUSES_WAKEUP을 조합하여 화면을 강제로 켭니다.
            @SuppressWarnings("deprecation")
            PowerManager.WakeLock wakeLock = pm.newWakeLock(
                    PowerManager.FULL_WAKE_LOCK | 
                    PowerManager.ACQUIRE_CAUSES_WAKEUP | 
                    PowerManager.ON_AFTER_RELEASE,
                    "IRONA:DrowsinessWakeup"
            );
            
            // 화면을 켜고 잠시 유지 (5초)
            wakeLock.acquire(5000);
            Log.d(TAG, "Powerful screen wakeup signal sent.");
        }
    }

    private void broadcastStateToWebView(String state, boolean connected) {
        try {
            JSONObject json = new JSONObject();
            json.put("type", "MONITORING_STATE");
            json.put("state", state);
            json.put("connected", connected);
            broadcastToWebView(json.toString());
        } catch (JSONException ignored) {}
    }

    private void broadcastToWebView(String jsonString) {
        Intent intent = new Intent(EVENT_BROADCAST);
        intent.putExtra("eventJson", jsonString);
        sendBroadcast(intent);
    }

    private boolean makePhoneCall(String phoneNumber) {
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.CALL_PHONE) == PackageManager.PERMISSION_GRANTED) {
            try {
                Intent intent = new Intent(Intent.ACTION_CALL);
                intent.setData(Uri.parse("tel:" + phoneNumber));
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                startActivity(intent);
                Log.i(TAG, "Emergency call initiated to: " + phoneNumber);
                return true;
            } catch (Exception e) {
                Log.e(TAG, "Failed to initiate ACTION_CALL, falling back to ACTION_DIAL", e);
                return launchDialer(phoneNumber);
            }
        } else {
            Log.w(TAG, "CALL_PHONE permission not granted. Using ACTION_DIAL fallback.");
            return launchDialer(phoneNumber);
        }
    }

    private boolean launchDialer(String phoneNumber) {
        try {
            Intent intent = new Intent(Intent.ACTION_DIAL);
            intent.setData(Uri.parse("tel:" + phoneNumber));
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(intent);
            return true;
        } catch (Exception e) {
            Log.e(TAG, "Failed to launch dialer", e);
            return false;
        }
    }

    private void sendTestAlert() {
        Log.d(TAG, "Test alert triggered. Waiting 5 seconds to execute...");
        handler.postDelayed(() -> {
            Log.d(TAG, "Executing test alert now.");
            
            String name = "서울만남의광장휴게소";
            double lat = 37.4592;
            double lon = 127.0423;

            PowerManager pm = (PowerManager) getSystemService(Context.POWER_SERVICE);
            if (pm != null && pm.isInteractive()) {
                NavigationHelper.startNavigation(this, name, lat, lon);
            } else {
                wakeUpScreen();
            }
            
            sendAck("test-id", true, "test_triggered");
            NotificationHelper.showDrowsinessAlert(this, "test-id", name, lat, lon);
        }, 5000);
    }

    @Override
    public void onDestroy() {
        super.onDestroy();
        isClosing = true;
        if (webSocket != null) {
            webSocket.close(1000, "Service destroyed");
        }
        unregisterReceiver(serviceReceiver);
        broadcastStateToWebView("STOPPED", false);
    }

    @Override
    public IBinder onBind(Intent intent) { return null; }
}