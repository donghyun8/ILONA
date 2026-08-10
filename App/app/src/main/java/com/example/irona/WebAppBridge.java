package com.example.irona;

import android.content.Context;
import android.util.Log;
import android.webkit.JavascriptInterface;
import org.json.JSONException;
import org.json.JSONObject;

public class WebAppBridge {
    private static final String TAG = "WebAppBridge";
    private Context context;
    private BridgeListener listener;

    /**
     * 웹으로부터 받은 요청을 처리하기 위한 리스너 인터페이스
     */
    public interface BridgeListener {
        void onStartMonitoring(String deviceId, String sessionId);
        void onStopMonitoring();
        void onTriggerTestAlert();
        String onGetMonitoringState();
    }

    public WebAppBridge(Context context, BridgeListener listener) {
        this.context = context;
        this.listener = listener;
    }

    @JavascriptInterface
    public void startMonitoring(String jsonString) {
        Log.d(TAG, "startMonitoring called with: " + jsonString);
        try {
            JSONObject json = new JSONObject(jsonString);
            String deviceId = json.optString("deviceId", "");
            String sessionId = json.optString("sessionId", "");

            if (deviceId.isEmpty() || sessionId.isEmpty()) {
                Log.e(TAG, "Invalid monitoring parameters: deviceId or sessionId is missing");
                return;
            }

            if (listener != null) {
                listener.onStartMonitoring(deviceId, sessionId);
            }
        } catch (JSONException e) {
            Log.e(TAG, "Failed to parse monitoring JSON", e);
        }
    }

    @JavascriptInterface
    public void stopMonitoring() {
        Log.d(TAG, "stopMonitoring called");
        if (listener != null) {
            listener.onStopMonitoring();
        }
    }

    @JavascriptInterface
    public void triggerTestAlert() {
        Log.d(TAG, "triggerTestAlert called from WebView");
        if (listener != null) {
            listener.onTriggerTestAlert();
        }
    }

    @JavascriptInterface
    public String getMonitoringState() {
        Log.d(TAG, "getMonitoringState called");
        if (listener != null) {
            return listener.onGetMonitoringState();
        }
        return "IDLE";
    }
}