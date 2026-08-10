# EC2 시연 시나리오

시연 대상은 GPS 기반 휴게소 추천과 외부망 음성 연결입니다. 아래 순서는 화면 클릭이 아니라 서버·Orin·노트북 실행 순서 기준입니다.

## 0. 시연 전 체크

EC2:

```bash
cd /home/ubuntu/S15P11A403/exec/EC2/source/backend
bash scripts/ec2/verify.sh

docker compose --env-file .env -f compose.ec2-draft.yml exec -T postgis \
  sh -c 'psql -X -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc "SELECT count(*) FROM places WHERE source = '"'"'KOREA_EXPRESSWAY'"'"' AND category = '"'"'REST_AREA'"'"';"'

sudo /opt/httpd/bin/httpd -t
sudo systemctl is-active httpd
sudo systemctl is-active ssh
```

기대 결과:

- app와 postgis가 `healthy`
- Actuator와 DB가 `UP`
- 휴게소 `203`
- Apache 설정 `Syntax OK`
- httpd와 ssh `active`

네트워크:

- AWS Security Group에서 시연 client의 TCP 8080·8989 접근 가능
- 노트북의 현재 public IP에서 EC2 TCP 22 접근 가능
- Orin과 노트북이 각각 인터넷 outbound 가능
- 순수 IPv6-only가 아니라 EC2 IPv4로 나갈 수 있는 회선

## 1. GPS 기반 가까운 휴게소 추천

### 1-1. API health 확인

PowerShell:

```powershell
$ApiBase = "http://EC2_PUBLIC_IP:8080"
Invoke-RestMethod -Method Get -Uri "$ApiBase/actuator/health"
```

화면/출력에서 `status=UP`를 확인합니다.

### 1-2. 이동 GPS 5개 전송

현재 서버는 device timestamp가 아니라 서버 수신 시각으로 관찰 시간을 계산합니다. 따라서 요청 사이를 실제로 약 1초씩 띄워 최소 4초 관찰 구간을 만듭니다.

```powershell
$points = @(
    @{ latitude = 37.459930; longitude = 127.039700; accuracyMeters = 5.0 },
    @{ latitude = 37.459932; longitude = 127.039800; accuracyMeters = 5.0 },
    @{ latitude = 37.459934; longitude = 127.039900; accuracyMeters = 5.0 },
    @{ latitude = 37.459936; longitude = 127.040000; accuracyMeters = 5.0 },
    @{ latitude = 37.459938; longitude = 127.040100; accuracyMeters = 5.0 }
)

foreach ($point in $points) {
    $body = $point | ConvertTo-Json
    Invoke-RestMethod -Method Post -Uri "$ApiBase/api/v1/driving/location" -ContentType "application/json" -Body $body
    Start-Sleep -Milliseconds 1100
}
```

각 응답의 확인 항목:

- `success=true`
- `data.accepted=true`
- `bufferedLocationCount`가 증가
- `receivedAt`이 EC2 수신 시각으로 표시

### 1-3. 주행 상태 확인

```powershell
$state = Invoke-RestMethod -Method Get -Uri "$ApiBase/api/v1/driving/state"
$state | ConvertTo-Json -Depth 8
```

기대 항목:

- `data.state=READY`
- `data.calculable=true`
- 속도와 bearing 값 존재
- `validPointCount`가 최소 5
- `observationSeconds`가 최소 4

`NOT_READY`이면 GPS 5개를 다시 실제 1초 간격으로 보냅니다. 15초가 지난 좌표는 buffer에서 제외됩니다.

### 1-4. 추천 조회

첫 snapshot이 `NO_LOCATION` 상태였다면 prewarm 주기 반영을 위해 최대 35초 기다린 후 조회합니다.

```powershell
Start-Sleep -Seconds 35
$result = Invoke-RestMethod -Method Get -Uri "$ApiBase/api/v1/driving/recommendations"
$result | ConvertTo-Json -Depth 10
```

설명할 항목:

- `status=READY`
- `recommendations` 최대 3건
- 각 항목의 휴게소 이름, 직선거리, `roadDistanceMeters`, `etaMinutes`
- `source=KOREA_EXPRESSWAY`
- `cached`, `snapshotAgeMillis`, `stale`

현재 위치·진행 방향과 Kakao routing 결과에 따라 `NO_CANDIDATES` 또는 `NO_ROUTABLE_CANDIDATES`가 나올 수 있습니다. `ROUTING_UNAVAILABLE`이면 Kakao key·권한·quota를 확인합니다.

## 2. 서로 다른 네트워크의 음성 경로

시연 전에 Orin과 노트북을 서로 다른 네트워크에 연결합니다. 예: Orin은 휴대폰 테더링, 노트북은 카페 Wi-Fi.

### 2-1. 노트북 음성 서버 준비

노트북 PowerShell:

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
Invoke-RestMethod http://127.0.0.1:8000/ready
```

최상위 `ready=true`가 될 때까지 기다립니다. 모델 load 중에는 tunnel이 있어도 Apache가 502를 반환할 수 있습니다.

### 2-2. 노트북 reverse SSH 시작

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass `
  -File C:\tunnel\tunnel.ps1 `
  -KeyPath C:\keys\EC2.pem
```

정상 연결이면 `ssh.exe`는 `-N` 때문에 출력 없이 계속 실행됩니다. 작업 스케줄러를 등록했다면:

```powershell
Get-ScheduledTask -TaskName "S2S-Tunnel"
Get-Process ssh
```

### 2-3. EC2에서 tunnel과 Apache 확인

```bash
sudo ss -lntp | grep ':8988'
curl -sS http://127.0.0.1:8988/ready
curl -sS https://i15a403.p.ssafy.io:8989/ready
```

기대 결과:

- `127.0.0.1:8988`을 sshd가 listen
- 내부 8988과 public 8989 모두 같은 노트북 readiness 응답
- 최상위 `ready=true`

`8988`은 `0.0.0.0`으로 listen하면 안 됩니다.

### 2-4. WebSocket Upgrade 확인

EC2 또는 외부 client:

```bash
wscat -c wss://i15a403.p.ssafy.io:8989/ws/voice-stream
```

Apache access log에서 HTTP `101`을 확인합니다.

```bash
sudo tail -f /opt/httpd/logs/access_log
```

### 2-5. Orin 실제 음성 시연

Orin 설정:

```text
WS_URL=wss://i15a403.p.ssafy.io:8989
```

URL에는 `/ws/voice`를 붙이지 않습니다. 현재 Orin client가 base URL을 현행 `/ws/voice-stream`으로 정규화합니다.

실행·확인:

1. Orin 음성 client를 시작합니다.
2. `session_ready`를 확인합니다.
3. 마이크로 발화합니다.
4. STT 결과와 응답 음성이 돌아오는 것을 확인합니다.
5. Apache log의 101과 노트북 server log의 같은 session을 대조합니다.

## 3. 장애 시 즉시 판정

| 현상 | 먼저 볼 곳 | 조치 |
|---|---|---|
| EC2에 8988 없음, public 503 | 노트북 `ssh.exe`, EC2 22 허용 | tunnel script 재접속, 현재 노트북 public IP 확인 |
| 8988 있음, public 502 | 노트북 `/ready`, tunnel 목적지 | 모델 준비 대기, `127.0.0.1:8000` 사용 확인 |
| public 400 | URL scheme | `http://`가 아니라 `https://`/`wss://` 사용 |
| WebSocket 404 | 테스트 방식·path | curl 대신 wscat, 현행 `/ws/voice-stream` 사용 |
| 연결은 되나 streaming event 불일치 | Orin URL | `/ws/voice` 제거하고 base URL 사용 |
| SSH exit 255 | 8988 점유·죽은 session | EC2 keepalive 정리 최대 90초 대기 후 재접속 |
| 카페에서 SSH만 실패 | 22 Security Group/UFW | 노트북의 새 public IP 허용 또는 시연 정책 적용 |
| GPS API 외부 접속 실패 | 8080 Security Group | Docker publish와 SG source 확인 |

시연 도중 노트북을 재부팅하면 모델 준비까지 약 2분 동안 502가 발생할 수 있습니다. 재부팅·server restart는 시연 전에 완료하고 `ready=true` 이후 시작합니다.
