package com.example.irona;

import android.Manifest;
import android.content.BroadcastReceiver;
import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.net.ConnectivityManager;
import android.net.Network;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.util.Log;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;
import android.provider.Settings;
import androidx.activity.OnBackPressedCallback;
import androidx.annotation.NonNull;
import androidx.appcompat.app.AppCompatActivity;
import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;
import androidx.core.view.WindowCompat;
import androidx.core.view.WindowInsetsCompat;
import androidx.core.view.WindowInsetsControllerCompat;
import com.example.irona.service.MonitoringService;
import java.util.ArrayList;
import java.util.List;

public class MainActivity extends AppCompatActivity implements WebAppBridge.BridgeListener {
    private static final String TAG = "MainActivity";
    private String discoveredBaseUrl = null;
    private NetworkDiscoveryHelper discoveryHelper;
    private static final int PERMISSION_REQUEST_CODE = 1000;
    
    private WebView webView;
    private String monitoringState = "IDLE";
    private ConnectivityManager.NetworkCallback networkCallback;

    // 서비스로부터 이벤트를 받아 WebView에 전달하는 리시버
    private final BroadcastReceiver eventReceiver = new BroadcastReceiver() {
        @Override
        public void onReceive(Context context, Intent intent) {
            String jsonString = intent.getStringExtra("eventJson");
            if (jsonString != null && webView != null) {
                Log.d(TAG, "Forwarding event to WebView: " + jsonString);
                // 웹 프론트엔드에 정의된 함수 호출
                webView.evaluateJavascript("if(window.onNativeMonitoringEvent) { window.onNativeMonitoringEvent(" + jsonString + "); }", null);
            }
        }
    };

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        
        // 전체 화면 및 상하단 바 숨기기 (Immersive Mode)
        WindowInsetsControllerCompat windowInsetsController =
                WindowCompat.getInsetsController(getWindow(), getWindow().getDecorView());
        windowInsetsController.setSystemBarsBehavior(
                WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE);
        windowInsetsController.hide(WindowInsetsCompat.Type.systemBars());

        setContentView(R.layout.activity_main);

        webView = findViewById(R.id.webView);
        discoveryHelper = new NetworkDiscoveryHelper();

        if (savedInstanceState == null) {
            startDiscovery();
        } else {
            discoveredBaseUrl = getSharedPreferences(NetworkDiscoveryHelper.PREF_NAME, MODE_PRIVATE)
                    .getString(NetworkDiscoveryHelper.KEY_LAST_IP, null);
            if (discoveredBaseUrl != null) {
                discoveredBaseUrl = "https://" + discoveredBaseUrl + ":8443/";
            }
            setupWebView();
        }

        checkAndRequestPermissions();
        checkOverlayPermission();

        getOnBackPressedDispatcher().addCallback(this, new OnBackPressedCallback(true) {
            @Override
            public void handleOnBackPressed() {
                if (webView.canGoBack()) {
                    webView.goBack();
                } else {
                    setEnabled(false);
                    getOnBackPressedDispatcher().onBackPressed();
                }
            }
        });
    }

    @Override
    protected void onStart() {
        super.onStart();
        // 서비스 이벤트 브로드캐스트 리시버 등록
        IntentFilter filter = new IntentFilter(MonitoringService.EVENT_BROADCAST);
        ContextCompat.registerReceiver(this, eventReceiver, filter, ContextCompat.RECEIVER_NOT_EXPORTED);

        // 네트워크 변경 감지 등록
        registerNetworkCallback();
    }

    @Override
    protected void onStop() {
        super.onStop();
        try {
            unregisterReceiver(eventReceiver);
        } catch (Exception ignored) {}
        unregisterNetworkCallback();
    }

    private void registerNetworkCallback() {
        ConnectivityManager cm = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
        if (cm != null) {
            networkCallback = new ConnectivityManager.NetworkCallback() {
                @Override
                public void onAvailable(@NonNull Network network) {
                    Log.d(TAG, "Network available, triggering discovery");
                    startDiscovery();
                }
            };
            cm.registerDefaultNetworkCallback(networkCallback);
        }
    }

    private void unregisterNetworkCallback() {
        ConnectivityManager cm = (ConnectivityManager) getSystemService(Context.CONNECTIVITY_SERVICE);
        if (cm != null && networkCallback != null) {
            cm.unregisterNetworkCallback(networkCallback);
        }
    }

    private void startDiscovery() {
        Log.d(TAG, "Starting Orin discovery...");
        discoveryHelper.discover(this, new NetworkDiscoveryHelper.DiscoveryCallback() {
            @Override
            public void onFound(String baseUrl) {
                Log.i(TAG, "Orin discovered: " + baseUrl);
                discoveredBaseUrl = baseUrl;
                runOnUiThread(() -> {
                    setupWebView();
                    webView.loadUrl(discoveredBaseUrl);
                });
            }

            @Override
            public void onError(String message) {
                Log.e(TAG, "Discovery error: " + message);
                runOnUiThread(() -> {
                    Toast.makeText(MainActivity.this, "Orin을 찾을 수 없습니다: " + message, Toast.LENGTH_LONG).show();
                    // 실패 시에도 WebView 설정은 해둠 (수동 조작 등을 위해)
                    setupWebView();
                });
            }
        });
    }

    private void checkAndRequestPermissions() {
        List<String> permissions = new ArrayList<>();
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            permissions.add(Manifest.permission.POST_NOTIFICATIONS);
            permissions.add(Manifest.permission.NEARBY_WIFI_DEVICES);
        }
        permissions.add(Manifest.permission.ACCESS_FINE_LOCATION);
        permissions.add(Manifest.permission.ACCESS_COARSE_LOCATION);
        permissions.add(Manifest.permission.CALL_PHONE);

        List<String> listPermissionsNeeded = new ArrayList<>();
        for (String permission : permissions) {
            if (ContextCompat.checkSelfPermission(this, permission) != PackageManager.PERMISSION_GRANTED) {
                listPermissionsNeeded.add(permission);
            }
        }

        if (!listPermissionsNeeded.isEmpty()) {
            ActivityCompat.requestPermissions(this, 
                    listPermissionsNeeded.toArray(new String[0]), PERMISSION_REQUEST_CODE);
        }
    }

    private void checkOverlayPermission() {
        if (!Settings.canDrawOverlays(this)) {
            Intent intent = new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                    Uri.parse("package:" + getPackageName()));
            startActivity(intent);
            Toast.makeText(this, "졸음 감지 시 즉시 내비게이션 실행을 위해 '다른 앱 위에 표시' 권한이 필요합니다.", Toast.LENGTH_LONG).show();
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, @NonNull String[] permissions, @NonNull int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == PERMISSION_REQUEST_CODE) {
            for (int i = 0; i < grantResults.length; i++) {
                if (grantResults[i] != PackageManager.PERMISSION_GRANTED) {
                    if (permissions[i].contains("LOCATION")) {
                        Toast.makeText(this, "위치 권한 거부 시 모니터링이 제한될 수 있습니다.", Toast.LENGTH_SHORT).show();
                    } else if (permissions[i].equals(Manifest.permission.CALL_PHONE)) {
                        Toast.makeText(this, "전화 권한 거부 시 긴급 전화 기능이 작동하지 않습니다.", Toast.LENGTH_SHORT).show();
                    }
                }
            }
        }
    }

    private void setupWebView() {
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);

        if (BuildConfig.DEBUG) {
            WebView.setWebContentsDebuggingEnabled(true);
        }

        webView.addJavascriptInterface(new WebAppBridge(this, this), "AndroidBridge");

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                String url = request.getUrl().toString();
                if (discoveredBaseUrl != null && url.startsWith(discoveredBaseUrl)) return false;
                try {
                    Intent intent = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
                    startActivity(intent);
                } catch (Exception e) {
                    Log.e(TAG, "Failed to open external URL: " + url, e);
                }
                return true;
            }

            @Override
            public void onPageStarted(WebView view, String url, Bitmap favicon) {
                Log.d(TAG, "Page started: " + url);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                Log.d(TAG, "Page finished: " + url);
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                Log.e(TAG, "WebView Error: " + error.getDescription());
            }
        });
    }

    @Override
    public void onStartMonitoring(String deviceId, String sessionId) {
        runOnUiThread(() -> {
            monitoringState = "MONITORING";
            Intent intent = new Intent(this, MonitoringService.class);
            intent.setAction(MonitoringService.ACTION_START);
            intent.putExtra("deviceId", deviceId);
            intent.putExtra("sessionId", sessionId);
            
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
                startForegroundService(intent);
            } else {
                startService(intent);
            }
            Toast.makeText(this, "모니터링을 시작합니다.", Toast.LENGTH_SHORT).show();
        });
    }

    @Override
    public void onStopMonitoring() {
        runOnUiThread(() -> {
            monitoringState = "STOPPED";
            Intent intent = new Intent(this, MonitoringService.class);
            intent.setAction(MonitoringService.ACTION_STOP);
            startService(intent);
            Toast.makeText(this, "모니터링을 종료합니다.", Toast.LENGTH_SHORT).show();
        });
    }

    @Override
    public void onTriggerTestAlert() {
        runOnUiThread(() -> {
            Log.d(TAG, "Triggering test alert from WebView bridge");
            Intent intent = new Intent(this, MonitoringService.class);
            intent.setAction(MonitoringService.ACTION_TEST_DROWSINESS);
            startService(intent);
        });
    }

    @Override
    public String onGetMonitoringState() {
        return monitoringState;
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        webView.saveState(outState);
        outState.putString("monitoringState", monitoringState);
    }

    @Override
    protected void onRestoreInstanceState(Bundle savedInstanceState) {
        super.onRestoreInstanceState(savedInstanceState);
        webView.restoreState(savedInstanceState);
        if (savedInstanceState != null) {
            monitoringState = savedInstanceState.getString("monitoringState", "IDLE");
        }
    }
}