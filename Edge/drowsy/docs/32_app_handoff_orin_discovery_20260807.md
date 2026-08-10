# [앱(Android) 팀] Orin 주소 탐색 — `docs/31` 을 대체합니다

작성 2026-08-07 / Jetson Orin 담당
**이 문서가 `docs/31` 을 대체합니다. 31 의 지침(`orin.local` 하드코딩)은 철회합니다.**

---

## 0. 먼저 — 지금 앱이 동작하지 않습니다

`docs/31` 을 따라 BASE_URL 을 `https://orin.local:8443` 으로 바꾸셨다면,
**현재 앱은 Orin 에 붙지 못합니다.** 실측으로 확인했습니다.

제 판단 착오였습니다. Android 12+ 면 시스템 리졸버가 `.local` 을 mDNS 로 처리할
것이라고 봤는데, 실제로는 그렇지 않았습니다. 죄송합니다.

**빌드 사이클을 되돌리는 데 쓰지 마세요.** 다음 빌드에서 바로 3절의 탐색 방식을
넣는 것이 낫습니다. 일정상 그게 어려우면 그때만 IP 하드코딩으로 임시 복구해주세요
(현재 주소는 6절).

---

## 1. 무엇이 문제인가

Orin 을 들고 나가 폰 테더링에 물리면 **주소를 폰이 정합니다.** Orin 은 DHCP
클라이언트라 받기만 합니다. 오늘 실측한 값입니다.

| 시각 | 방식 | Orin 주소 | 대역 |
|---|---|---|---|
| 13:01 | Wi-Fi 핫스팟 | 10.144.90.25 | 10.144.90.0/24 |
| 13:06 | 핫스팟 껐다 켠 뒤 | 10.144.90.25 | 같음 |
| 13:11 | 핫스팟 껐다 켠 뒤 | 10.144.90.25 | 같음 |
| 13:15 | **폰 재부팅** 뒤 | 10.231.122.25 | **10.231.122.0/24** |
| 13:25 | **USB 테더링** | 10.150.198.204 | **10.150.198.0/24** |

Android 11 부터 테더링 서브넷을 무작위로 고릅니다(`PrivateAddressCoordinator`).
Wi-Fi 핫스팟이든 USB 테더링이든 같습니다.

| 무엇을 하면 | 주소 |
|---|---|
| Orin 재부팅 | **안 바뀜** |
| 핫스팟 껐다 켜기 | **안 바뀜** |
| 폰 재부팅 | 바뀜 |
| Wi-Fi ↔ USB 전환 | 바뀜 |
| 다른 장소/다른 폰 | 바뀜 |

---

## 2. `orin.local` 이 왜 안 되는가 (실측)

두 망에서 독립적으로 확인했습니다.

| 망 | 멀티캐스트 | `https://orin.local:8443` | `https://<IP>:8443` |
|---|---|---|---|
| 사내 Wi-Fi | 차단됨 (외부 mDNS 기기 0개) | ❌ NXDOMAIN | ✅ |
| **폰 핫스팟** | 차단 없음 (폰이 AP) | ❌ **NXDOMAIN** | ✅ |

Orin 쪽 광고는 정상입니다.

```
avahi-daemon: Registering new address record for 10.231.122.25 on wlP1p1s0.IPv4
avahi-browse: + wlP1p1s0 IPv4  ILONA on orin  Secure Web Site  local
```

`NXDOMAIN` 은 **일반 DNS 서버에 유니캐스트로 물었다**는 뜻입니다. mDNS 멀티캐스트를
아예 보내지 않았습니다. 망 문제가 아니라 안드로이드 리졸버의 동작입니다.

**`NsdManager` 도 기대하기 어렵습니다.** 플레이스토어의 mDNS 브라우저 앱으로
확인했는데 Orin 이 광고 중인데도 아무것도 찾지 못했습니다(스피너만 계속 회전).
안드로이드의 NSD 는 `ConnectivityManager` 의 기본 네트워크에 묶여 동작하는데,
폰이 핫스팟일 때 앱 입장의 기본 네트워크는 LTE 이고 SoftAP 링크는 `Network`
객체로 노출되지 않습니다.

> 브라우저 앱이 `MulticastLock` 을 안 잡았을 가능성도 있어 100% 단정은 아닙니다.
> 다만 Chrome 실패 + 서비스 탐색 실패 + 위 구조적 이유가 겹쳐, `NsdManager` 구현에
> 시간을 쓰는 것은 기대값이 낮다고 봅니다.

---

## 3. 권장 방식 — 서브넷 자동 탐색

### 왜 이게 확실한가

테더링이면 **어디서든 반드시 성립하는 사실**이 있습니다.

- Orin 은 폰과 **같은 `/24`** 안에 있습니다 (테더링의 정의)
- Orin 은 **8443** 에서 HTTPS 를 엽니다 (고정)
- 인증서는 Orin 이 **알아서** 현재 주소로 재발급합니다 (5절)
- CA 는 고정이고 폰에 이미 설치돼 있습니다

앱이 알아야 할 것은 **"내 서브넷에서 8443 이 열린 호스트"** 하나뿐입니다.
장소·폰·망이 바뀌어도 이 문장은 그대로입니다.

### 실측 성능

Orin 에서 같은 알고리즘으로 재봤습니다.

```
254 개 주소, 동시 128, 타임아웃 200ms
소요 : 0.48 초
결과 : ['10.231.122.25']   (오탐 0)
```

### 흐름 — 스캔은 한 번뿐입니다

```
앱 시작
  ├─ 캐시된 주소가 있나?
  │    ├─ 있음 → GET /api/orin/pico 한 번 (약 10ms)
  │    │          200 이면 그대로 사용            <- 평소엔 여기서 끝
  │    └─ 실패 → 아래로
  └─ 서브넷 스캔 (0.48초) → 찾은 주소를 캐시에 저장
```

**재스캔 트리거는 둘뿐입니다.**

- 캐시된 주소가 응답하지 않음
- 네트워크 변경 이벤트 (`ConnectivityManager.NetworkCallback`)

요청마다도 아니고 주기적으로도 아닙니다. **망이 바뀔 때만 0.5초**입니다.

### 구현 스케치

```kotlin
// 1) 사설 대역 IPv4 를 가진 인터페이스에서 자기 주소를 찾는다.
//    LTE 는 보통 공인/CGNAT 이라 10./172.16-31./192.168. 로 걸러진다.
fun localPrivateIpv4(): String? =
    NetworkInterface.getNetworkInterfaces().toList()
        .filter { it.isUp && !it.isLoopback }
        .flatMap { it.inetAddresses.toList() }
        .filterIsInstance<Inet4Address>()
        .firstOrNull { it.isSiteLocalAddress }
        ?.hostAddress

// 2) 같은 /24 를 병렬로 훑는다.
suspend fun findOrin(myIp: String): String? = coroutineScope {
    val prefix = myIp.substringBeforeLast(".")
    val sem = Semaphore(128)
    (1..254).map { n ->
        async(Dispatchers.IO) {
            sem.withPermit {
                val host = "$prefix.$n"
                runCatching {
                    Socket().use { it.connect(InetSocketAddress(host, 8443), 200) }
                    host
                }.getOrNull()
            }
        }
    }.awaitAll().filterNotNull().firstOrNull { verify(it) }
}

// 3) 8443 이 열린 다른 기기와 구분한다. 이 응답은 Orin 만 낸다.
suspend fun verify(host: String): Boolean = runCatching {
    // GET https://$host:8443/api/orin/pico  ->  {"ok":true,"pico":{...}}
    // 200 이고 본문에 "pico" 가 있으면 Orin 이다.
}.getOrDefault(false)

// 4) BASE_URL = "https://$host:8443"  로 구성하고 SharedPreferences 에 캐시
//    WebSocket 도 같은 호스트: "wss://$host:8443/ws/orin"
```

### 주의점

- **권한**: Android 13+ 에서 로컬 네트워크 탐색에 `NEARBY_WIFI_DEVICES` 가
  필요할 수 있습니다. 스캔이 전부 실패하면 이것부터 확인해주세요.
- **검증 단계를 꼭 넣어주세요**(위 3번). 8443 을 쓰는 다른 기기가 있으면
  엉뚱한 곳에 붙습니다. `/api/orin/pico` 응답으로 확인하면 확실합니다.
- **`orin.local` 은 코드에서 빼주세요.** 시도할 때마다 DNS 타임아웃만 먹습니다.

---

## 4. 인증서 — 앱에서 할 일 없습니다

`network_security_config.xml` 에 **기존 IP 도메인 설정을 그대로 두시면 됩니다.**
다만 IP 가 매번 달라지므로, 도메인 목록 방식이 아니라 **CA 를 신뢰하는 설정**이어야
합니다.

```xml
<network-security-config>
    <base-config>
        <trust-anchors>
            <certificates src="system"/>
            <certificates src="user"/>   <!-- 또는 @raw 로 번들한 ILONA CA -->
        </trust-anchors>
    </base-config>
</network-security-config>
```

특정 도메인/IP 를 나열하는 `<domain-config>` 만 있으면 새 IP 마다 깨집니다.

> **`onReceivedSslError` 에서 `proceed()` 하지 마세요.** 검증은 정상 통과합니다.
> 우회를 넣으면 진짜 인증서 문제가 생겨도 안 보입니다.

---

## 5. Orin 쪽에서 끝낸 것

- **주소가 바뀌면 인증서를 자동 재발급**합니다.
  `NetworkManager` dispatcher 훅을 설치했습니다. 새 주소를 받는 순간 SAN 에
  반영되고 TLS 프록시가 갱신됩니다. **"핫스팟에 붙은 뒤 런타임을 켜라"는
  순서 조건이 사라졌습니다.**
- 실제로 확인했습니다. 핫스팟(10.231.122.0/24)으로 옮긴 뒤:
  ```
  SAN: DNS:localhost, DNS:orin.local, IP Address:10.231.122.25
  https://10.231.122.25:8443  ->  200 (폰에서 접속 확인)
  ```
- CA 는 재사용됩니다. **폰에 CA 재설치가 필요한 상황은 없습니다.**
- 호스트명 `1` -> `orin`, avahi 가 docker0 을 광고하지 않도록 차단,
  `_https._tcp` 서비스 광고 등록 (mDNS 는 결국 못 쓰게 됐지만 남겨둡니다)

---

## 6. 오늘 시연에 쓸 주소

```
https://10.231.122.25:8443
wss://10.231.122.25:8443/ws/orin
```

폰을 재부팅하지 않는 한 유지됩니다(1절 표). 3절 구현이 늦어지면 이 값으로
임시 복구해주세요.

---

## 7. 요약

| | |
|---|---|
| **철회** | `docs/31` 의 `orin.local` 지침. 안드로이드가 `.local` 을 해석하지 않음 |
| **안 함** | `NsdManager`. 서비스 브라우저로도 탐색 실패 |
| **함** | 서브넷 자동 탐색 + 캐시 (3절). 실측 0.48초, 오탐 0 |
| **앱에서 안 해도 되는 것** | 인증서 관련 전부. Orin 이 자동 처리 |
| **급한 것** | 현재 앱이 `orin.local` 로 동작 불가 상태 |
