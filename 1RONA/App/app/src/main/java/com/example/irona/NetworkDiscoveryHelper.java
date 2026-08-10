package com.example.irona;

import android.content.Context;
import android.os.Handler;
import android.os.Looper;
import android.util.Log;

import androidx.annotation.NonNull;

import java.io.IOException;
import java.net.Inet4Address;
import java.net.InetAddress;
import java.net.InetSocketAddress;
import java.net.NetworkInterface;
import java.net.Socket;
import java.util.Collections;
import java.util.List;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicBoolean;

import okhttp3.Call;
import okhttp3.Callback;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;

public class NetworkDiscoveryHelper {
    private static final String TAG = "NetworkDiscoveryHelper";
    public static final String PREF_NAME = "OrinPrefs";
    public static final String KEY_LAST_IP = "last_orin_ip";
    private static final int PORT = 8443;
    private static final int SCAN_TIMEOUT_MS = 200;

    public interface DiscoveryCallback {
        void onFound(String baseUrl);
        void onError(String message);
    }

    private final OkHttpClient client;
    private final ExecutorService executor = Executors.newFixedThreadPool(64);
    private final Handler mainHandler = new Handler(Looper.getMainLooper());
    private final AtomicBoolean isFound = new AtomicBoolean(false);

    public NetworkDiscoveryHelper() {
        this.client = new OkHttpClient.Builder()
                .connectTimeout(500, TimeUnit.MILLISECONDS)
                .readTimeout(1, TimeUnit.SECONDS)
                .build();
    }

    public void discover(Context context, DiscoveryCallback callback) {
        isFound.set(false);
        String lastIp = context.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE)
                .getString(KEY_LAST_IP, null);

        if (lastIp != null) {
            Log.d(TAG, "Trying cached IP: " + lastIp);
            verifyOrin(lastIp, new DiscoveryCallback() {
                @Override
                public void onFound(String baseUrl) {
                    callback.onFound(baseUrl);
                }

                @Override
                public void onError(String message) {
                    Log.d(TAG, "Cached IP failed (" + message + "), starting subnet scan");
                    startSubnetScan(context, callback);
                }
            });
        } else {
            startSubnetScan(context, callback);
        }
    }

    private void startSubnetScan(Context context, DiscoveryCallback callback) {
        String myIp = getLocalPrivateIpv4();
        if (myIp == null) {
            callback.onError("No private IPv4 found");
            return;
        }

        Log.d(TAG, "Scanning subnet for my IP: " + myIp);
        String prefix = myIp.substring(0, myIp.lastIndexOf(".") + 1);

        for (int i = 1; i <= 254; i++) {
            final String host = prefix + i;
            executor.execute(() -> {
                if (isFound.get()) return;
                try (Socket socket = new Socket()) {
                    socket.connect(new InetSocketAddress(host, PORT), SCAN_TIMEOUT_MS);
                    Log.d(TAG, "Port 8443 open on " + host + ", verifying...");
                    verifyOrin(host, new DiscoveryCallback() {
                        @Override
                        public void onFound(String baseUrl) {
                            if (isFound.compareAndSet(false, true)) {
                                Log.i(TAG, "Orin found at " + host);
                                context.getSharedPreferences(PREF_NAME, Context.MODE_PRIVATE)
                                        .edit().putString(KEY_LAST_IP, host).apply();
                                mainHandler.post(() -> callback.onFound(baseUrl));
                            }
                        }

                        @Override
                        public void onError(String message) {
                            Log.v(TAG, "Verify failed for " + host + ": " + message);
                        }
                    });
                } catch (IOException ignored) {
                }
            });
        }
    }

    public void verifyOrin(String host, DiscoveryCallback callback) {
        String url = "https://" + host + ":" + PORT + "/api/orin/pico";
        Request request = new Request.Builder().url(url).build();
        client.newCall(request).enqueue(new Callback() {
            @Override
            public void onFailure(@NonNull Call call, @NonNull IOException e) {
                callback.onError(e.getMessage());
            }

            @Override
            public void onResponse(@NonNull Call call, @NonNull Response response) throws IOException {
                try {
                    if (response.isSuccessful() && response.body() != null) {
                        String body = response.body().string();
                        if (body.contains("\"pico\"") || body.contains("\"ok\"")) {
                            callback.onFound("https://" + host + ":" + PORT + "/");
                        } else {
                            callback.onError("Not an Orin device");
                        }
                    } else {
                        callback.onError("Status: " + response.code());
                    }
                } finally {
                    response.close();
                }
            }
        });
    }

    private String getLocalPrivateIpv4() {
        try {
            List<NetworkInterface> interfaces = Collections.list(NetworkInterface.getNetworkInterfaces());
            for (NetworkInterface intf : interfaces) {
                if (!intf.isUp() || intf.isLoopback()) continue;
                List<InetAddress> addrs = Collections.list(intf.getInetAddresses());
                for (InetAddress addr : addrs) {
                    if (!addr.isLoopbackAddress() && addr instanceof Inet4Address && addr.isSiteLocalAddress()) {
                        return addr.getHostAddress();
                    }
                }
            }
        } catch (Exception ignored) {}
        return null;
    }
}
