package com.example.irona;

import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.util.Log;
import android.widget.Toast;

public class NavigationHelper {
    private static final String TAG = "NavigationHelper";

    /**
     * 지정된 위치로 네비게이션 실행
     * @return 실행 결과 코드 ("success", "app_not_found", "failed")
     */
    public static String startNavigation(Context context, String name, double lat, double lon) {
        if (lat < -90 || lat > 90 || lon < -180 || lon > 180) {
            Log.e(TAG, "Invalid coordinates: " + lat + ", " + lon);
            return "failed";
        }

        // 1. 네이버 지도 (인증 키 없이 가장 확실하게 작동)
        // 시작 좌표를 37.3089153, 127.0863246로 고정
        double startLat = 37.3089153;
        double startLon = 127.0863246;
        String startName = "출발지";

        /*
        // [방법 A] 길찾기 모드 (출발지 고정 가능)
        String naverUri = "nmap://route/car?slat=" + startLat + 
                         "&slng=" + startLon + 
                         "&sname=" + Uri.encode(startName) + 
                         "&dlat=" + lat + 
                         "&dlng=" + lon + 
                         "&dname=" + Uri.encode(name) + 
                         "&appname=" + context.getPackageName();
        */

        // [방법 B] 실시간 내비게이션 모드 (자동 시작 가능 - 현재 적용)
        // 좌표(dlat, dlng)와 장소명(dname)을 모두 전달해야 목적지가 지정된 상태로 즉시 시작됩니다.
        String naverUri = "nmap://navigation?dlat=" + lat + 
                         "&dlng=" + lon + 
                         "&dname=" + Uri.encode(name) + 
                         "&appname=" + context.getPackageName();
        
        Intent naverIntent = new Intent(Intent.ACTION_VIEW, Uri.parse(naverUri));
        naverIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);

        try {
            Log.d(TAG, "Attempting to start Naver Map");
            context.startActivity(naverIntent);
            return "success";
        } catch (android.content.ActivityNotFoundException e) {
            Log.w(TAG, "Naver Map not found, trying KakaoNavi");
            
            // 2. 카카오내비 fallback
            String kakaoUri = "kakaonavi://navigate?name=" + Uri.encode(name) + 
                             "&x=" + lon + "&y=" + lat + "&coord_type=wgs84";
            Intent kakaoIntent = new Intent(Intent.ACTION_VIEW, Uri.parse(kakaoUri));
            kakaoIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            
            try {
                context.startActivity(kakaoIntent);
                return "success";
            } catch (Exception ex) {
                Log.w(TAG, "KakaoNavi also failed, trying Web browser");
                
                // 3. 웹 브라우저 fallback
                String webUri = "https://map.naver.com/v5/directions/-/-/" + 
                               lat + "," + lon + "," + Uri.encode(name) + "/-/car";
                Intent webIntent = new Intent(Intent.ACTION_VIEW, Uri.parse(webUri));
                webIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                try {
                    context.startActivity(webIntent);
                    return "success";
                } catch (Exception webEx) {
                    return "app_not_found";
                }
            }
        } catch (Exception e) {
            Log.e(TAG, "Unexpected error starting navigation", e);
            return "failed";
        }
    }
}