# 휴대폰 HTTPS·GPS·설치형 PWA 실행 가이드

## 구성

- Orin 애플리케이션은 기존처럼 내부 HTTP `0.0.0.0:8000`에서 실행한다.
- 휴대폰 트래픽은 TLS 프록시 `0.0.0.0:8443`을 거쳐 같은 애플리케이션으로 전달된다.
- HTTP, WebSocket, MJPEG 카메라 스트림을 바이트 단위로 중계하므로 기존 API와 화면 경로는 바뀌지 않는다.
- 휴대폰에서 신뢰된 HTTPS로 접속하면 Geolocation API를 사용할 수 있다.
- PWA로 설치해 홈 화면에서 실행하면 브라우저 주소창이 없는 standalone/fullscreen 화면으로 열린다.

## 서버 실행

```bash
cd /home/orin/ilona-drowsy
./stop_drowsy_phone_test.sh
./start_drowsy_phone_test.sh existing --non-interactive
```

접속 주소:

```text
HTTPS 앱: https://70.12.247.84:8443/
대화 화면: https://70.12.247.84:8443/conversation
CA 다운로드: http://70.12.247.84:8000/api/orin/https/ca.crt
```

HTTPS를 임시로 끄려면 `--no-https`를 사용한다. 포트를 바꾸려면 `--https-port`를 사용한다.

## Android 최초 1회 설정

1. 휴대폰 Chrome에서 `http://70.12.247.84:8000/api/orin/https/ca.crt`를 내려받는다.
2. Android 설정의 `보안 및 개인정보 보호 → 기타 보안 설정 → 인증서 설치 → CA 인증서`에서 내려받은 인증서를 설치한다. 제조사와 Android 버전에 따라 메뉴 이름이 다를 수 있다.
3. Chrome을 완전히 종료했다 다시 연다.
4. `https://70.12.247.84:8443/`로 접속하고 위치 권한을 허용한다.
5. 화면의 `앱으로 설치` 또는 Chrome 메뉴의 `앱 설치/홈 화면에 추가`를 누른다.
6. 이후 홈 화면의 ILONA 아이콘으로 실행하면 주소창 없이 열린다.

일반 탭에서는 보안상 웹 코드가 브라우저 주소창을 강제로 숨길 수 없다. 이 경우 화면의 `전체화면` 버튼을 누르면 사용자 동작으로 전체화면을 요청한다.

## iPhone/iPad 최초 1회 설정

1. Safari에서 CA 인증서를 내려받아 프로파일을 설치한다.
2. `설정 → 일반 → 정보 → 인증서 신뢰 설정`에서 ILONA Orin Local CA를 완전히 신뢰하도록 켠다.
3. Safari로 HTTPS 앱에 접속해 위치 권한을 허용한다.
4. 공유 메뉴의 `홈 화면에 추가`로 설치한다.

iOS 버전에 따라 standalone 화면의 상태 표시줄 동작은 달라질 수 있다.

## 검증

Orin 자체 검증:

```bash
curl --cacert /home/orin/ilona-drowsy/certs/https/ilona-local-ca.crt \
  https://127.0.0.1:8443/api/health
```

휴대폰에서는 개발자 콘솔의 `window.isSecureContext`가 `true`여야 한다. GPS 테스트 버튼 실행 후 `/api/orin/status`의 location 상태와 `logs/drowsy_phone_test/runs/<RUN_ID>/location_events.jsonl`에 수신·전달 결과가 남아야 한다.

## 보안 및 운영 전환

- CA 개인키는 `/home/orin/ilona-drowsy/certs/https/ilona-local-ca.key`에만 저장하며 배포 압축이나 Git에 포함하지 않는다.
- 이 인증서는 데모 단말 전용이다. 불필요해지면 휴대폰의 사용자 CA 목록에서 제거한다.
- 별도 인증서 설치 없는 운영 배포에는 공인 도메인과 공인 CA 인증서가 필요하다.
- 인증서의 IP SAN은 `70.12.247.84` 기준이다. Orin 외부 IP가 바뀌면 인증서를 재발급해야 한다.
