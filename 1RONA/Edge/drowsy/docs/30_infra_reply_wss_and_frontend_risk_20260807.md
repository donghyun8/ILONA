# [Edge/Orin 팀 → 인프라(EC2) 팀] 회신 — `S2S_REQ_EDGE.md` / `ORIN_FRONTEND_RISK.md`

작성 2026-08-07 / Jetson Orin 담당
대상 문서: `S2S_REQ_EDGE.md`(08-05·06 개정), `ORIN_FRONTEND_RISK.md`(08-07)

두 문서 모두 Orin 실물에서 하나씩 확인했습니다. **회신이 필요하다고 하신 ②④는
아래 5절에 답을 담았고, "확정"이라고 하신 ①은 실측 결과가 다릅니다.**

프론트 문서는 전제가 되는 시스템이 다릅니다(Caddy를 쓰지 않습니다). 6절 참조.

---

## 1. 결론 먼저

| | 항목 | 문서 판정 | 실측 | 조치 |
|---|---|---|---|---|
| ① | `wss` 지원 | ❌ 미지원, 패치 필요 | ✅ **이미 구현·동작. 실제 접속 성공** | **패치 불필요** |
| ② | 시계 / NTP | ❓ 회신 필요 | ⚠ RTC 사망, 현재 수동 설정(+58초) | Orin이 조치 |
| ③ | 컨테이너 CA | ⚠ Dockerfile에 없음 | ✅ 맞음. 단 **Docker 미사용** | 무관 (권고는 수용) |
| ④ | 8989 아웃바운드 | ❓ 회신 필요 | ✅ **DNS·TCP·TLS 전부 성공** | 없음 |
| — | "경로 붙이지 마세요" 경고 | — | ✅ **정확함. 매우 중요** | 그대로 지킴 |

**음성 경로는 지금 붙일 수 있는 상태입니다.** 아래 2절이 그 증거입니다.

---

## 2. ① `wss` — 이미 됩니다 (패치하지 말아주세요)

### 인용하신 코드가 존재하지 않습니다

```python
# 문서에 인용된 것 (capture_ws.py:85)
if u.scheme == "wss":
    raise ValueError("wss(TLS)는 아직 지원하지 않는다 — 같은 LAN이라 ws 로 충분하다")
```

`/home/orin/edge2server/*.py` 전체를 검색했으나 이 문자열은 **어느 파일에도 없습니다.**
구버전 사본을 보신 것 같습니다.

### 현재 `capture_ws.py` 실물

```python
# line 84~94
def parse_ws_url(url):
    """ws(s) URL을 (host, port, path, tls_enabled)로 쪼갠다."""
    u = urllib.parse.urlsplit(url)
    if u.scheme not in {"ws", "wss"}:          # <- wss 는 통과
        raise ValueError(...)
    tls_enabled = u.scheme == "wss"
    return u.hostname, u.port or (443 if tls_enabled else 80), path, tls_enabled

# line 106~112 (WSClient.__init__)
host, port, path, tls_enabled = parse_ws_url(url)
raw_socket = socket.create_connection((host, port), timeout=timeout)
if tls_enabled:
    context = ssl.create_default_context()
    self.sock = context.wrap_socket(raw_socket, server_hostname=host)   # SNI 포함
```

제안해주신 패치와 **구조가 동일합니다.** `ssl.create_default_context()`(검증 활성),
`server_hostname=host`(SNI), 기본 포트 443까지 다 들어 있습니다.

### 실제로 붙여봤습니다

```
1) 순수 TLS 핸드셰이크
   TLS OK: TLSv1.3 / TLS_AES_256_GCM_SHA384
   subject: CN=*.p.ssafy.io
   notAfter: Sep 21 04:14:15 2026 GMT
   -> 시스템 CA 스토어로 검증 통과 (검증 끄지 않음)

2) 우리 WSClient 로 실제 접속
   wss://i15a403.p.ssafy.io:8989/ws/voice-stream   -> 연결 성공
   wss://i15a403.p.ssafy.io:8989/ws/voice          -> 연결 성공  (아래 참조)
   wss://i15a403.p.ssafy.io:8989                   -> 404 (경로 없음, 정상)
```

TLS·CA·SNI·EC2 프록시·역SSH 터널이 **한 번에 다 통과**했습니다. GPU 노트북 터널도
살아 있습니다.

> **부탁**: ①을 "확정: 미지원"으로 공유하셨으니, 다른 분이 선의로 패치를 넣으면
> 이미 동작하는 코드를 건드리게 됩니다. 정정 공유 부탁드립니다.

---

## 3. "경로를 붙이지 마세요" 경고 — 정확합니다

정규화 함수를 실제로 돌려 확인했습니다.

```
'wss://i15a403.p.ssafy.io:8989'           -> 'wss://i15a403.p.ssafy.io:8989/ws/voice-stream'
'wss://i15a403.p.ssafy.io:8989/'          -> 'wss://i15a403.p.ssafy.io:8989/ws/voice-stream'
'wss://i15a403.p.ssafy.io:8989/ws/voice'  -> 'wss://i15a403.p.ssafy.io:8989/ws/voice'   ← 그대로
```

`edge_voice_service.py:51` 의 `if path in {"", "/", "/voice"}` 조건은 `/ws/voice` 를
치환하지 않습니다. 지적하신 그대로입니다.

그리고 **서버의 구 라우트가 실제로 살아 있어서 연결까지 성공합니다**(2절 실측).
조용히 구 프로토콜로 붙는 시나리오가 실재합니다. 경고를 그대로 유지해주세요.

우리 쪽 설정값은 이렇게 갑니다:

```bash
export ILONA_EDGE_VOICE_WS_URL=wss://i15a403.p.ssafy.io:8989
```

---

## 4. ③ CA 인증서 — Dockerfile 지적은 맞지만, Docker를 안 씁니다

**Dockerfile 확인 결과 지적하신 그대로입니다.**

```dockerfile
FROM python:3.11-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends \
        libportaudio2 libasound2 alsa-utils \
    && rm -rf /var/lib/apt/lists/*
```

`ca-certificates` 없습니다.

**다만 현재 캡처 프로세스는 컨테이너가 아니라 네이티브로 돕니다.**
`edge_voice_service.py` 는 `docker_image` 환경변수가 설정된 경우에만 `docker run` 경로를
타고, 우리 실행 스크립트는 그 값을 넣지 않습니다. 런타임 상태에서도
`"mode": "python", "docker_image": null` 로 나옵니다.

호스트 CA 는 정상입니다:

```
/etc/ssl/certs/ca-certificates.crt   182140 bytes
-> 2절의 TLS 검증이 이 번들로 통과했습니다
```

컨테이너로 전환할 계획이 생기면 권고하신 `ca-certificates` 명시 추가를 반영하겠습니다.
지금 시연 구성에는 영향 없습니다.

---

## 5. ② 시계 / NTP — 회신 + **문서 처방 정정 필요**

### 현재 상태

```
Local time: Fri 2026-08-07 10:24:10 KST
RTC  time: Thu 1970-01-01 00:20:54          <- RTC 배터리 사망
System clock synchronized: no
NTP service: active                          <- 데몬은 떠 있으나 동기화 실패
```

지금 시각은 **수동(`sudo date -s`)으로 맞춘 값**이고, 측정해보니 **약 58초 빠릅니다.**
TLS 인증서 검증에는 문제없는 오차지만, 매 부팅마다 1970으로 돌아갑니다.

### 왜 자동 동기화가 안 됐나 — 이게 핵심입니다

`systemd-timesyncd` 가 **`0.fr.pool.ntp.org`(프랑스, 82.67.200.13)** 로 설정돼 있는데
그 서버가 이 망에서 막혀 있었습니다. 서버별로 실측했습니다:

| NTP 서버 | UDP 123 | 비고 |
|---|---|---|
| `time.google.com` | ❌ timeout | |
| `kr.pool.ntp.org` | ❌ timeout | |
| `82.67.200.13` (현재 설정값) | ❌ timeout | 프랑스 |
| **`time.bora.net`** | ✅ **OK** (+58.6s) | 국내(LG U+) |
| **`70.12.240.1`** (기본 게이트웨이) | ✅ **OK** (+59.5s) | **망 자체가 NTP 제공** |

**UDP 123 전면 차단이 아닙니다.** 해외 NTP만 막혀 있고 게이트웨이와 국내 서버는
열려 있습니다. 서버 목록만 바꾸면 해결됩니다.

### ⚠ 문서 4절 처방이 이 장비에서는 위험합니다

`ORIN_FRONTEND_RISK.md` 4절과 `S2S_REQ_EDGE.md` ②에 이렇게 적혀 있습니다:

```bash
sudo systemctl enable systemd-time-wait-sync.service
ExecStartPre=/usr/bin/chronyc waitsync 30 0.1
```

두 가지 문제가 있습니다.

1. **`chrony` 가 설치돼 있지 않습니다.** 이 장비는 `systemd-timesyncd` 를 씁니다
   (`chrony`/`chronyd`/`ntp` 전부 inactive). `chronyc` 가 없어 `ExecStartPre` 가 즉시
   실패하고, 그러면 **유닛이 아예 기동하지 않습니다.**
2. **NTP 서버를 고치기 전에 `systemd-time-wait-sync` 를 켜면 부팅이 지연됩니다.**
   그 유닛은 `/run/systemd/timesync/synchronized` 를 기다리는데, 지금 설정으로는
   영원히 생기지 않습니다.

**순서가 반대여야 합니다: 서버 목록을 먼저 고치고, 동기화가 실제로 되는 것을 확인한
뒤에 대기 유닛을 켜야 합니다.**

### 부팅 시각이 정확히 어디로 가는지 (추가 실측)

`journalctl -b` 첫 줄로 확인했습니다.

```
RTC time            : 1970-01-01
부팅 직후 시스템 시각: 2026-06-06 00:40   <- systemd 가 최소값으로 끌어올린 값
```

1970 이 아니라 **2026-06-06** 입니다. 그런데 이 값이 HTTPS 서버 인증서의
`notBefore`(2026-08-05)보다 **앞**이라, 폰이 `certificate is not yet valid` 로
거부합니다. 문서 4절이 우려한 시나리오가 이 경로로 실현됩니다.

### 우리가 적용할 조치

`scripts/fix_ntp_once.sh` 로 만들었습니다. **한 번만 실행하면 됩니다.**

```bash
sudo bash scripts/fix_ntp_once.sh
```

두 가지를 처방과 다르게 했습니다.

**(1) 파일명에 `zz-` 를 붙입니다.**
`/etc/systemd/timesyncd.conf.d/nv-fallback-ntp.conf` 가 이미 있습니다(NVIDIA 제공,
바로 그 프랑스 서버의 출처입니다). drop-in 은 사전순으로 적용되고 뒤가 이기므로
`ilona.conf` 로 두면 `nv-` 보다 앞이라 같은 키가 덮어써집니다.
`zz-ilona-ntp.conf` 로 확실히 뒤에 놓습니다.

**(2) 서버를 하드코딩하지 않고 탐지합니다.**
이 망은 특정 서버만 허용합니다. 후보를 하나씩 찔러보고 응답한 것만 기록합니다.
시연장·테더링에서 허용 목록이 다를 수 있으므로, 망이 바뀌면 한 번 더 돌리면
갱신됩니다. 실행 결과:

```
NTP 후보 탐지 중...
    time.bora.net        OK
    time.windows.com     OK
    time.google.com      차단
    kr.pool.ntp.org      차단
    time.cloudflare.com  차단
    pool.ntp.org         차단
    70.12.240.1          OK
-> NTP=time.bora.net time.windows.com 70.12.240.1
```

응답하는 서버가 하나도 없으면 **설정을 바꾸지 않고 종료**하고,
`systemd-time-wait-sync` 를 켜지 말라고 경고합니다. 그 상태에서 켜면 부팅이 멈춥니다.

RTC 가 죽어 있어 부팅 직후에는 여전히 1970 이지만, 망이 살아 있으면 timesyncd 가
수 초 내에 스텝 보정합니다. NTP 는 TLS 와 달리 시작 시각이 틀려도 동작합니다.

동기화 확인 후에 대기 유닛을 겁니다:

```bash
sudo systemctl enable systemd-time-wait-sync.service
```

> 테더링으로 전환하면 게이트웨이(`70.12.240.1`)는 사라집니다. `time.bora.net` 이
> 이동식 경로이고, LTE 에서 UDP 123 이 열려 있는지는 **테더링 실측 때 같이 확인**하겠습니다.

---

## 6. `ORIN_FRONTEND_RISK.md` — 전제가 다릅니다: **Caddy를 쓰지 않습니다**

이 부분이 가장 큰 정정입니다. 문서 0·2-3·3·4절이 Caddy 를 전제로 쓰여 있는데,
Orin 에는 Caddy 가 설치돼 있지 않습니다.

```
which caddy        -> 없음
systemctl is-active caddy -> inactive (유닛 없음)
/var/lib/caddy     -> 디렉터리 없음
```

### 실제 구성

```
   폰 (WebView 앱)                    Jetson Orin
        │  https://<orin>:8443   ┌─────────────────────────────────┐
        ├───────────────────────►│ scripts/https_tls_proxy.py :8443│
        │                        │   (파이썬 TLS 종단 프록시)      │
        │                        │        └─► uvicorn 127.0.0.1:8000│
        └─ navigator.geolocation └─────────────────────────────────┘

  인증서: openssl 로 만든 자체 CA + 서버 인증서
          certs/https/ilona-local-ca.crt   (폰에 설치한 것)
          certs/https/orin-https.crt
          발급 스크립트: scripts/setup_https_cert.sh
```

폰·GPS·secure context 에 대한 문서 0절 설명은 **전부 정확합니다.** 서빙 주체만 다릅니다.

### 절별 정정

| 절 | 문서 내용 | 실제 |
|---|---|---|
| 2-3 (A) | Caddy On-Demand TLS 검토 | **해당 없음.** 대신 기동 시 SAN 자가 치유 (아래) |
| 3 | Caddyfile 에 다중 SAN 추가 필요 | **이미 SAN 37개 발급 완료** |
| 4 | 내부 CA 가 12시간마다 자동 갱신 | **1년 인증서, 1회 발급** (자동 갱신 없음) |
| 4 | `/var/lib/caddy/.../certificates` 삭제 후 재발급 | 경로 없음. `certs/https/` 삭제 후 스크립트 재실행 |
| 4 | Caddy 유닛에 `After=time-sync.target` | Caddy 유닛 없음. 5절 순서 문제도 참조 |

### 리스크 ②(IP 고정 인증서) — 이미 해결돼 있습니다

현재 서버 인증서 SAN (실측):

```
DNS: localhost, orin.local
IP : 70.12.247.84, 127.0.0.1, 172.17.0.1
     172.20.10.2 ~ 172.20.10.14      (iOS 핫스팟 /28 전체)
     192.168.43.2 ~ 192.168.43.20    (안드로이드 전통 대역)
유효: 2026-08-05 ~ 2027-08-05
CA  : 2026-08-02 ~ 2036-07-30
```

그리고 **기동할 때마다 자가 치유합니다.** `start_drowsy_phone_test.sh` 가
`setup_https_cert.sh` 를 먼저 실행하고, 그 안에서:

- SAN 목록 = 지정 호스트 + `127.0.0.1` + **`hostname -I` 로 현재 바인딩된 모든 IPv4**
  + 핫스팟 대역 선반영 + `ILONA_HTTPS_EXTRA_HOSTS`
- `cert_covers_required_hosts()` 가 **지금 응답 가능한 주소가 SAN 에 없으면 재발급**
- **CA 는 없을 때만 새로 만듭니다.** 즉 서버 인증서를 몇 번 재발급해도
  **폰의 CA 재설치가 필요 없습니다.**

> 이게 문서 2-3(A) On-Demand TLS 가 하려던 일과 같은 효과입니다. 대역이 랜덤이어도,
> **핫스팟에 붙은 상태에서 런타임을 시작하면** 그 주소로 재발급됩니다.
> 다만 "붙은 뒤에 시작" 순서가 지켜져야 하므로, 시연 절차에 넣겠습니다.

### 리스크 ③(RTC) — 실제로 겪었고, 감지 로직을 넣어뒀습니다

문서 지적이 맞습니다. 08-05 에 시계가 하루 뒤로 밀린 상태에서 발급된 인증서 때문에
`notBefore` 가 미래가 되어 HTTPS 준비 검사가 실패했습니다. 그래서 스크립트에
감지·재발급을 넣었습니다:

```
reissuing HTTPS certificate: system clock is behind its notBefore
  clock=...  notBefore=...
```

다만 **자동 갱신이 없으므로**(1년 인증서) "갱신 시점까지 잘못된 인증서가 남는다"는
문서 4절 시나리오는 우리 구성에서 발생하지 않습니다. 문제는 **최초 발급 1회**뿐이고,
그건 위 감지로 다음 기동 때 스스로 고쳐집니다.

### 2-2(a) 고정 IP 권고와 우리 SAN 의 불일치

문서는 DHCP 범위 **바깥(보통 `.100` 이상)** 으로 고정하라고 권고하는데, 우리가 선반영한
안드로이드 대역은 **`.2 ~ .20`** 입니다. `192.168.43.100` 으로 잡으면 선반영 SAN 에
없습니다(자가 치유로 재발급되긴 하지만 한 번 더 도는 셈입니다).

**`192.168.43.10` 처럼 선반영 범위 안에서 고정하는 쪽을 제안합니다.** DHCP 풀과 겹칠
위험은 폰 1대만 붙는 구성이라 무시할 수 있습니다.

---

## 7. 문서 7절 질문에 대한 답

**① 실제 쓸 폰의 핫스팟 대역**
아직 측정 못 했습니다. 폰이 있어야 하고, 3회 측정(붙였을 때 / 핫스팟 재시작 / 폰 재부팅)
지침대로 하겠습니다. Termux 제한 설명 감사합니다 — Orin 쪽에서 보겠습니다.
다만 6절대로 **랜덤이어도 자가 치유되므로 앱 리빌드(문서 5절)까지 갈 가능성은 낮습니다.**

**② 폰에 CA 가 설치돼 있나**
예. Caddy 루트가 아니라 **우리 자체 CA**(`ILONA Orin Local CA`, 2036년까지)를 폰에
설치해 뒀습니다. `onReceivedSslError` 우회는 쓰지 않습니다.
그리고 **CA 는 재사용되므로 SAN 이 바뀌어도 폰은 무손실**입니다.

**③ 인증서 현재 유효기간**

```
서버: notBefore=Aug  5 04:06:06 2026 GMT   notAfter=Aug  5 04:06:06 2027 GMT
CA  : notBefore=Aug  2 23:29:36 2026 GMT   notAfter=Jul 30 23:29:36 2036 GMT
```

---

## 7-B. 추가 발견 — **Orin 은 폰의 5GHz 핫스팟에 붙을 수 없습니다**

문서 2-1 측정을 하려고 폰 핫스팟(SSID `Sdh`, 5GHz)에 붙이려다 막혔습니다.
원인이 규제 도메인이라 측정 이전의 문제이고, 시연 구성에 직접 영향이 있어 공유합니다.

### 증상

- `nmcli dev wifi list` 재스캔 5회에도 `Sdh` 미검출 (다른 5GHz AP 는 35개 정상 수신)
- `nmcli dev wifi connect "Sdh" ... hidden yes` -> `No network with SSID 'Sdh' found`

### 원인 — 채널 165 가 `no IR`

```
$ iw phy | grep 5825
  * 5825 MHz [165] (20.0 dBm) (no IR)
```

`no IR`(No Initiating Radiation)은 **먼저 송신할 수 없다**는 뜻입니다. 프로브 요청을
못 보내므로 `hidden yes`(지향성 프로브)가 원리적으로 통하지 않습니다. 비콘을 먼저
들어야만 쓸 수 있는데 그마저 잡히지 않습니다.

삼성 SoftAP 가 5GHz 에서 채널 165 를 자주 선택합니다.

### 규제 도메인을 바꿀 수 없습니다

```
$ sudo iw reg set KR
$ iw reg get
global                 country KR: DFS-JP     <- 바뀜
phy#0 (self-managed)   country 00: DFS-UNSET  <- 안 바뀜
```

RTL8822CE 의 `phy` 는 **self-managed** 라 드라이버가 EEPROM 값으로 규제를 자체
관리합니다. 사용자 힌트를 무시하고, `rtw88` 모듈에 규제 파라미터도 없습니다.

### 이 어댑터가 실제로 쓸 수 있는 5GHz 채널

```
36  40  44  48         사용 가능   (5180~5240)
52 ~ 64                no-IR       (DFS)
100 ~ 140              no-IR       (DFS)
144                    비활성
149 153 157 161        사용 가능   (5745~5805)
165                    no-IR       <- 삼성 SoftAP 가 고르는 채널
169 173 177            비활성
```

### 결론

**테더링 시연은 2.4GHz 로 강제됩니다.** 시연장 2.4GHz 가 혼잡하면 대안이 없습니다.

부분적 우회가 하나 있긴 합니다. 폰이 5GHz Wi-Fi(예: 채널 157)에 연결된 상태로
테더링하면 단일 라디오 제약 때문에 SoftAP 가 같은 채널로 따라오는 경우가 있습니다.
다만 시연은 LTE 백홀 전제라 그때는 폰이 채널을 자유롭게 고르므로 기대할 수 없습니다.

폰 쪽에서 채널을 지정할 방법은 없습니다(안드로이드가 노출하지 않음).

> 대역(서브넷) 측정 자체는 밴드와 무관하므로 2.4GHz 로 진행합니다.
> 이 항목은 별개 리스크로 기록합니다.

---

## 8. 남은 작업 (Orin 쪽)

- [ ] `timesyncd` NTP 서버 교체 → `System clock synchronized: yes` 확인 (5절)
- [ ] 확인 후 `systemd-time-wait-sync` 활성화 — **순서 지킬 것**
- [ ] 테더링 3회 측정 + LTE 에서 UDP 123 열려 있는지 같이 확인
- [ ] 테더링 상태에서 폰 실제 접속 → GPS 권한 프롬프트까지 (문서 8절 마지막 항목, 동의)
- [ ] 시연 절차에 "핫스팟 연결 → 그다음 런타임 시작" 순서 명시

## 9. 인프라 팀에 부탁드릴 것

- [ ] **① 정정 공유** — `wss` 는 이미 동작합니다. 패치 금지
- [ ] `S2S_REQ_EDGE.md` ② / `ORIN_FRONTEND_RISK.md` 4절의 `chronyc waitsync` 처방
      수정 — 이 장비는 `timesyncd` 이고, 서버 목록을 먼저 고쳐야 합니다
- [ ] `ORIN_FRONTEND_RISK.md` 의 Caddy 전제 정정 (6절)
- [x] 서버 구 라우트 `/ws/voice` — **언제든 내리셔도 됩니다.** 10절 참조

---

## 10. `/ws/voice` 폐기 — 회신

**결론: 저희는 안 씁니다. 시연 전에 내려주시면 좋겠습니다.**

Orin 저장소 전체를 뒤져 `/ws/voice` 를 다이얼할 수 있는 경로를 찾았고,
**하나 있었습니다. 오늘 막았습니다.**

### 찾은 것 — 우리 쪽 지뢰였습니다

```yaml
# config/orin_mvp.yaml (수정 전)
server_url: ${ILONA_VOICE_WS_URL:-ws://127.0.0.1:8000/ws/voice}
```

`_expand_env()` 가 셸과 의미가 다릅니다:

```python
os.environ.get(name, default)   # 환경변수가 "없을 때만" 기본값
```

셸의 `${VAR:-default}` 는 빈 값에도 기본값을 쓰지만, 이쪽은 **미설정일 때만** 씁니다.
실측:

```
환경변수 없음      -> ws://127.0.0.1:8000/ws/voice     <- 레거시 브리지가 다이얼
환경변수 빈 문자열 -> ''                                 <- 비활성
환경변수 설정      -> 그 값
```

`start_drowsy_phone_test.sh:448` 의 `export ILONA_VOICE_WS_URL=` (빈 값) **한 줄이
유일한 방어막**이었습니다. 그 스크립트를 거치지 않고 `orin_runtime.py` 를 직접 띄우면
(테스트·디버깅에서 흔합니다) 레거시 브리지가 살아납니다.

그리고 `config/orin_mvp.yaml` 주석과 `docs/4_orin_mvp.md` 가 **`/ws/voice` 를 넣으라고
안내하고 있었습니다.** 지적하신 실패 모드가 우리 문서에 그대로 들어 있었습니다.

### 조치 (2026-08-07 적용)

- `config/orin_mvp.yaml` 기본값을 **빈 값**으로 변경. 미설정이면 브리지가 뜨지 않습니다
- 같은 파일 주석과 `docs/4_orin_mvp.md` 안내를 `ILONA_EDGE_VOICE_WS_URL` (경로 없이)로 교체
- 회귀 테스트 추가 (`tests/test_legacy_voice_route_retired.py`)
  - 환경변수 없이 설정을 로드했을 때 `voice.server_url` 이 빈 값인지
  - `src/`·`orin_runtime.py`·설정·기동 스크립트에 `/ws/voice` 리터럴이 없는지

### 현행 마이크 경로 (참고)

레거시 `voice_bridge` 는 지금 쓰이지 않습니다. 실제 경로는 이쪽입니다:

```
Orin USB 웹캠 마이크
  -> edge2server/capture_stream.py  (wake_voice, 별도 프로세스)
  -> /ws/voice-stream
```

런타임 상태에서도 `voice: {available: false, connected: false, server_url: ""}` 로
나옵니다.

### 그래서

**내리실 수 있으면 바로 내려주세요.** 저희 쪽 유입 경로는 막았지만, 라우트가 살아 있는
한 오타 하나로 같은 상황이 재발합니다. 그리고 지적하신 대로 **101 만으로는 구분이
안 되므로** 재발했을 때 알아채기가 어렵습니다.

내리기 전까지의 임시 방편으로, 서버 쪽에서 `/ws/voice` 접속 시 **경고 로그 한 줄**만
남겨주시면 access_log 를 뒤지지 않고도 잡을 수 있습니다.

> 한 가지는 못 고칩니다. `normalize_voice_ws_url()` 은 사용자가 **명시한** 경로를
> 바꾸지 않습니다(`/ws/voice` 를 받으면 그대로 통과). 말없이 경로를 바꾸는 쪽이 더
> 나쁜 동작이라고 판단했습니다. 대신 그 값이 우리 설정에서 나올 길을 없앴습니다.

---

## 7-C. (2026-08-08 추가 실측) §7-B "5GHz 불가" 결론 정정

폰 핫스팟을 "5GHz 우선"으로 바꾸자 폰이 **ch149(5745MHz)** 를 선택했고,
**온보드 rtl8822ce 가 STA 로 정상 접속했다** — rx 780 / tx 527 Mbps (VHT80,
2-stream), -45dBm, 폰까지 RTT 2.3ms. IP 는 대역 전환 전과 동일하게 유지됐다
(서브넷 재추첨은 폰 재부팅 때만이라는 §2 측정과 일치).

**정정**: §7-B 의 "붙을 수 없습니다"는 "ch165 에서 붙을 수 없었다"로 좁혀야
한다. `no IR` 은 능동 송신(프로브·AP 개시) 금지이지 비콘을 듣고 STA 로
접속하는 것 자체의 금지가 아니다. 지난번 실패는 폰이 ch165 를 골랐고 그
채널이 스캔에 아예 잡히지 않던 조합이었다.

**채널 보험**: 폰이 다음에 다시 ch165 를 고르면 온보드는 재현 실패할 수
있다. 이를 대비해 RTL88x2BU USB 동글(NEXI NX-AC1300)을 설치했다 —
`88x2bu` 드라이버 소스 빌드(커널 5.15.148-tegra, morrownr/88x2bu-20210702),
`/etc/modprobe.d/88x2bu.conf` 에 `rtw_country_code=KR` 로 **동글에만** 한국
규제 적용(전역 `iw reg set KR` 은 §7-B 대로 온보드를 깨뜨리므로 금지).
동글 phy 는 ch149~165 가 전부 active 로 열려 있음을 확인했다. 단 동글의
실제 핫스팟 접속은 온보드가 이미 붙어 있어 아직 실증 전 — ch165 상황이
오면 그때 시험한다.
