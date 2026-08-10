#!/usr/bin/env python3
"""S2S 엣지 캡처 (WebSocket 판) — 발화를 `/ws/voice` 로 보내고 진행 이벤트를 받는다.

`capture.py` 는 그대로 두고 **전송 계층만 바꿔 끼운 것**이다. 시동어·VAD·재생·턴
기록은 전부 `capture.py` 의 것을 그대로 쓴다 (아래 "구조" 참조).

REST `POST /voice` 가 서버에서 제거되어 대화 경로가 `/ws/voice` 하나만 남았다.

REST 와 다른 점 (2026-07-29 실측):

  | | REST /voice (제거됨) | WS /ws/voice |
  |---|---|---|
  | 올림 | multipart WAV | **바이너리 프레임 1개 = 완성된 WAV** |
  | STT/LLM 텍스트 | 응답 헤더 (percent-encoding) | **JSON 이벤트, 오디오보다 먼저** |
  | 응답 오디오 | RIFF WAV | **헤더 없는 raw PCM** (포맷은 tts_start 가 알려줌) |

서버가 보내는 이벤트 순서:

    {"type":"accepted",   "request_id":..., "bytes":N, "duration_sec":N}
    {"type":"stt_result",  "request_id":..., "text":"..."}      ← STT 끝난 즉시
    {"type":"llm_result",  "request_id":..., "text":"..."}      ← LLM 끝난 즉시
    {"type":"tts_start",   "request_id":..., "sample_rate":32000,
                           "channels":1, "sample_format":"s16le"}
    <바이너리 raw PCM>  (여러 개 올 수 있다)
    {"type":"tts_end",     "request_id":..., "total_bytes":N}
    {"type":"busy",        "message":"..."}                     ← 서버가 처리 중
    {"type":"error",       "stage":"...", "message":"..."}      ← 실패 시

올림은 **완성된 WAV 한 방만** 받는다. raw PCM 스트림이나 텍스트 제어 메시지를
보내면 서버가 protocol 오류로 거절한다 (실측 확인).

WebSocket 클라이언트를 표준 라이브러리로 직접 구현했다 — `websockets` 같은
의존성을 늘리지 않으려는 것이다 ("적은 리소스"가 2순위 목표).

환경변수 (`capture.py` 의 것 전부 + 아래):
  WS_URL             발화를 보낼 WebSocket 주소. 없으면 전송하지 않음
                     예: ws://70.12.246.24:8000/ws/voice
  WS_TIMEOUT_S       한 턴 전체(연결~tts_end) 대기 시간(초). 기본 60
                     REST 의 SERVER_TIMEOUT_S 와 같은 역할이다

실행 (재빌드 없이):
    sudo docker run --rm -it --device /dev/snd \
      -e INPUT_DEVICE=Brio -e SAVE_TURNS=1 \
      -e WS_URL=ws://70.12.246.24:8000/ws/voice \
      -v "$(pwd)/capture_ws.py:/app/capture_ws.py" \
      -v "$(pwd)/turns:/app/turns" \
      s2s-capture python capture_ws.py
"""

import base64
import hashlib
import io
import json
import os
import select
import socket
import ssl
import struct
import sys
import threading
import time
import urllib.parse
import wave

import capture

# ---- WebSocket 프레임 opcode (RFC 6455) ----------------------------------
CONT, TEXT, BINARY, CLOSE, PING, PONG = 0x0, 0x1, 0x2, 0x8, 0x9, 0xA
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"   # 핸드셰이크 검증용 상수

# ---- 설정 ----------------------------------------------------------------
WS_URL = os.environ.get("WS_URL")
# 한 턴 전체의 상한이다. 서버가 STT+LLM+TTS 를 다 끝내야 tts_end 가 오므로
# LLM 응답 길이에 따라 흔들린다. 실측: 단독 3~5s, 동시 요청 2개면 10s까지 늘어난다.
# 서버 팀 참조 클라이언트는 180s(콜드 스타트 대비)지만 그만큼 매달려 있어도
# 대화로서는 무의미하므로 60s로 둔다. 첫 요청이 느리면 /ready 로 예열하는 게 낫다.
WS_TIMEOUT_S = float(os.environ.get("WS_TIMEOUT_S", "60"))

# 송신 타임아웃. 소켓 하나를 송신·수신 스레드가 공유하므로 여기 값이 sendall 의
# 상한이 된다. 넉넉해야 한다 - 폰 핫스팟/NAT64 경로에서 순간 정체가 나도 멀쩡한
# 세션을 버리지 않는다. 실측 2026-08-09 19:57: 수신 데드라인(1초)이 송신에
# 새어 들어가 PCM 전송 중 "The write operation timed out" 으로 24초짜리 발화가
# 통째로 끊겼다. 서버는 그때까지 PCM 을 정상 수신하고 있었다.
WS_SEND_TIMEOUT_S = float(os.environ.get("WS_SEND_TIMEOUT_S", "15"))

# 프레임을 읽기 시작한 뒤 끝까지 받는 데 허용하는 시간. 호출자의 데드라인과
# 무관하게 적용된다 - 중간에 포기하면 스트림 동기가 깨지기 때문이다.
# 응답 오디오 한 덩어리가 300KB 를 넘을 수 있고 터널 경유는 느리다.
WS_FRAME_TIMEOUT_S = float(os.environ.get("WS_FRAME_TIMEOUT_S", "30"))

# raw PCM 을 WAV 로 감쌀 때 쓰는 표. 서버는 s16le 를 보낸다(실측).
# 여기 없는 포맷이 오면 조용히 깨진 소리를 내는 대신 로그로 알린다.
SAMPLE_WIDTHS = {"s8": 1, "u8": 1, "s16le": 2, "s24le": 3, "s32le": 4}


def parse_ws_url(url):
    """ws(s) URL을 (host, port, path, tls_enabled)로 쪼갠다."""
    u = urllib.parse.urlsplit(url)
    if u.scheme not in {"ws", "wss"}:
        raise ValueError(f"ws:// 또는 wss:// 로 시작해야 한다 (받은 값: {url})")
    if not u.hostname:
        raise ValueError(f"호스트가 없다: {url}")
    path = u.path or "/"
    if u.query:
        path += "?" + u.query
    tls_enabled = u.scheme == "wss"
    return u.hostname, u.port or (443 if tls_enabled else 80), path, tls_enabled


def _enable_tcp_keepalive(sock, idle_sec=20, interval_sec=5, probes=3):
    """유휴 연결이 조용히 죽는 것을 막는다.

    TCP 는 상대가 사라져도 이쪽에서 쓰기 전까지 모른다. 폰 LTE 나 EC2 프록시가
    유휴 매핑을 버리면, 다음 발화를 보낼 때가 되어서야 실패한다 - 실측 로그에서
    `server_disconnected_during_utterance` 로 7건 관측됐다(2026-08-07, 15분에
    재연결 10회). 커널이 주기적으로 probe 를 보내면 그 전에 끊김을 감지하고
    재연결할 수 있고, 경로상의 NAT 매핑도 유지된다.
    """
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    except OSError:
        return
    for name, value in (
        ("TCP_KEEPIDLE", idle_sec),
        ("TCP_KEEPINTVL", interval_sec),
        ("TCP_KEEPCNT", probes),
    ):
        option = getattr(socket, name, None)
        if option is None:
            continue  # 플랫폼에 없으면 건너뛴다
        try:
            sock.setsockopt(socket.IPPROTO_TCP, option, value)
        except OSError:
            pass


class WSClient:
    """표준 라이브러리만으로 만든 최소 WebSocket 클라이언트 (RFC 6455, 클라이언트측).

    이 프로젝트에 필요한 것만 담았다 — 바이너리 송신, 메시지 수신(프래그먼트 조립),
    PING 자동 응답, 정상 종료, 시스템 CA 기반 wss TLS를 지원한다.
    확장(permessage-deflate)은 사용하지 않는다.
    """

    def __init__(self, url, timeout):
        host, port, path, tls_enabled = parse_ws_url(url)
        raw_socket = socket.create_connection((host, port), timeout=timeout)
        if tls_enabled:
            context = ssl.create_default_context()
            self.sock = context.wrap_socket(
                raw_socket,
                server_hostname=host,
            )
        else:
            self.sock = raw_socket
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        _enable_tcp_keepalive(raw_socket)
        # 소켓 타임아웃은 이 값으로 고정하고 이후 아무도 바꾸지 않는다.
        # 수신은 select 로 데드라인을 지키므로 이 값을 건드릴 필요가 없다.
        self.sock.settimeout(WS_SEND_TIMEOUT_S)
        self.buf = b""
        self._send_lock = threading.Lock()
        self._handshake(host, port, path)

    def _handshake(self, host, port, path):
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            f"Upgrade: websocket\r\n"
            f"Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        while b"\r\n\r\n" not in self.buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("핸드셰이크 도중 연결이 끊겼다")
            self.buf += chunk
        head, _, self.buf = self.buf.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        if "101" not in lines[0]:
            # WebSocket 라우트가 아니면 여기서 404/405 가 잡힌다.
            raise ConnectionError(f"업그레이드 실패: {lines[0]}")
        # 서버가 정말 WebSocket 인지 확인한다 (엉뚱한 프록시에 걸리는 걸 막는다).
        expect = base64.b64encode(
            hashlib.sha1((key + WS_GUID).encode()).digest()).decode()
        got = next((v.strip() for k, _, v in (l.partition(":") for l in lines[1:])
                    if k.lower() == "sec-websocket-accept"), None)
        if got != expect:
            raise ConnectionError(f"Sec-WebSocket-Accept 불일치 (got={got})")

    # -- 송신 ---------------------------------------------------------------
    def _send_frame(self, opcode, payload):
        n = len(payload)
        header = bytes([0x80 | opcode])            # FIN=1
        if n < 126:
            header += bytes([0x80 | n])            # MASK=1
        elif n < 65536:
            header += bytes([0x80 | 126]) + struct.pack(">H", n)
        else:
            header += bytes([0x80 | 127]) + struct.pack(">Q", n)
        # 클라이언트 -> 서버 프레임은 반드시 마스킹해야 한다 (RFC 6455 5.3)
        mask = os.urandom(4)
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        with self._send_lock:
            self.sock.sendall(header + mask + masked)

    def send_binary(self, data):
        self._send_frame(BINARY, data)

    def send_text(self, text):
        self._send_frame(TEXT, str(text).encode("utf-8"))

    def send_ping(self, payload=b""):
        """애플리케이션 레벨 keepalive.

        TCP keepalive 는 커널이 보내므로 중간 프록시(EC2 Apache)가 L7 유휴로
        판단하는 것까지는 막지 못한다. WebSocket PING 은 프록시가 보는 실제
        트래픽이라 그쪽 타임아웃도 같이 막는다. 상대는 RFC 6455 에 따라 PONG 으로
        답해야 하고, 이 클라이언트는 PONG 을 무시한다(recv_message 가 걸러낸다).
        """
        self._send_frame(PING, payload)

    # -- 수신 ---------------------------------------------------------------
    def _wait_readable(self, remain):
        """데드라인만큼 읽기 가능해질 때까지 기다린다. 소켓 타임아웃은 안 건드린다.

        settimeout 으로 하면 그 값이 송신 스레드의 sendall 에도 그대로 적용된다
        - 소켓이 하나이기 때문이다. 수신 데드라인은 보통 1초 이하라, PCM 을
        밀어넣던 송신이 그 짧은 값에 걸려 멀쩡한 연결을 버렸다(실측 19:57).
        """
        # TLS 는 복호화된 데이터를 내부 버퍼에 들고 있을 수 있고 select 는
        # 그것을 못 본다. 먼저 확인하지 않으면 데이터가 있는데도 대기한다.
        pending = getattr(self.sock, "pending", None)
        if callable(pending) and pending() > 0:
            return True
        readable, _, _ = select.select([self.sock], [], [], max(0.0, remain))
        return bool(readable)

    def _recv_exact(self, n, deadline):
        while len(self.buf) < n:
            remain = deadline - time.monotonic()
            if remain <= 0 or not self._wait_readable(remain):
                raise socket.timeout("수신 대기 시간 초과")
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("연결이 끊겼다")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def _recv_frame(self, deadline):
        """프레임 하나를 읽는다. deadline 은 첫 바이트를 기다리는 데만 쓴다.

        헤더를 읽은 뒤에는 본문을 끝까지 받아야 한다. 여기서 중간에 포기하면
        읽다 만 바이트가 self.buf 에 남고, 다음 호출이 그 중간을 새 프레임
        헤더로 해석해 스트림 동기가 영구히 깨진다(실측 2026-08-09 20:44 —
        오디오 프레임이 1초 데드라인에 매번 잘려 응답이 영영 안 왔다).
        """
        b0, b1 = self._recv_exact(2, deadline)
        # 프레임이 시작됐다. 이 프레임을 마치기까지는 넉넉한 예산을 쓴다.
        body_deadline = max(deadline, time.monotonic() + WS_FRAME_TIMEOUT_S)
        fin, opcode = bool(b0 & 0x80), b0 & 0x0F
        n = b1 & 0x7F
        if n == 126:
            n = struct.unpack(">H", self._recv_exact(2, body_deadline))[0]
        elif n == 127:
            n = struct.unpack(">Q", self._recv_exact(8, body_deadline))[0]
        if b1 & 0x80:            # 서버는 마스킹하지 않지만 방어적으로 처리한다
            mask = self._recv_exact(4, body_deadline)
            body = self._recv_exact(n, body_deadline) if n else b""
            body = bytes(b ^ mask[i & 3] for i, b in enumerate(body))
        else:
            body = self._recv_exact(n, body_deadline) if n else b""
        return fin, opcode, body

    def recv_message(self, deadline):
        """데이터 메시지 하나를 조립해 (opcode, payload) 로 반환한다.

        프래그먼트(FIN=0 + continuation)를 이어 붙이고, 제어 프레임은 걸러낸다.
        PING 은 즉시 PONG 으로 답한다 — uvicorn 이 keepalive ping 을 보낼 수 있다.

        deadline 은 "프레임이 시작되기를 기다리는" 상한이다. 일단 첫 바이트가
        오면 그 프레임은 끝까지 읽는다 - 중간에 포기하면 읽다 만 조각이 버퍼에
        남고, 다음 호출이 그 중간을 프레임 헤더로 해석해 스트림 동기가 깨진다.
        실측 2026-08-09 20:44: 응답 오디오가 total_chunks=1 로 한 덩어리
        (100~300KB)라 터널에서 1초를 넘겼고, 수신 루프의 1초 데드라인이 매번
        오디오 프레임 중간을 잘랐다. 그 뒤 파싱이 어긋나 텍스트 바이트를
        CLOSE 코드로 읽었다(close_code=9592 = b"%x"). 증상은 "reply_start 는
        오는데 오디오가 영영 안 옴"이었다.
        """
        parts, first_op = [], None
        while True:
            fin, opcode, body = self._recv_frame(deadline)
            # 프레임 하나를 온전히 받았다. 이어지는 조각은 짧은 데드라인에
            # 쫓기지 않게 넉넉히 기다린다.
            deadline = max(deadline, time.monotonic() + WS_FRAME_TIMEOUT_S)
            if opcode == PING:
                self._send_frame(PONG, body)
                continue
            if opcode == PONG:
                continue
            if opcode == CLOSE:
                # 유효한 close code 는 1000~1015 / 3000~4999 다. 그 밖이면
                # CLOSE 가 아니라 파싱이 어긋난 것이다 - 조용히 정상 종료로
                # 처리하면 원인을 영영 못 찾는다(실측 close_code=9592=b"%x").
                if len(body) >= 2:
                    code = int.from_bytes(body[:2], "big")
                    if not (1000 <= code <= 1015 or 3000 <= code <= 4999):
                        raise ConnectionError(
                            f"프레임 동기 깨짐: CLOSE 코드가 {code} (유효범위 밖)"
                        )
                return CLOSE, body
            if opcode != CONT:
                first_op = opcode
            parts.append(body)
            if fin:
                return first_op or BINARY, b"".join(parts)

    def close(self):
        try:
            self._send_frame(CLOSE, struct.pack(">H", 1000))   # 1000 = 정상 종료
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


def pcm_to_wav(pcm, rate, channels, sample_format):
    """헤더 없는 raw PCM 을 WAV 로 감싼다. 모르는 포맷이면 None.

    WS 는 오디오를 헤더 없이 보내고 포맷은 tts_start 이벤트로 알려준다.
    기존 재생·저장 경로는 WAV 를 전제하므로 여기서 맞춰준다 — 덕분에
    capture.play_wav_bytes / capture.save_turn 을 그대로 재사용할 수 있다.
    """
    width = SAMPLE_WIDTHS.get(sample_format)
    if width is None:
        return None
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(width)
        wf.setframerate(rate)
        wf.writeframes(pcm)
    return bio.getvalue()


def send_utterance_ws(wav_bytes, dur, turn_id):
    """발화 WAV 를 `/ws/voice` 로 보내고 응답 오디오와 턴 정보를 반환한다.

    `capture.send_utterance` 와 같은 계약이라 캡처 루프는 그대로 쓴다.
    반환: (응답 WAV 바이트 또는 None, 턴 정보 dict)

    REST 와 달리 STT/LLM 텍스트가 오디오보다 먼저 오므로, 도착하는 즉시 찍는다.
    단계별 도착 시각도 같이 남긴다 — 왕복 시간이 STT/LLM/TTS 중 어디서 새는지를
    엣지에서 직접 알 수 있게 된 것이 WS 로 옮겨서 얻은 가장 큰 소득이다.
    """
    size = len(wav_bytes)
    meta = {"stages": []}
    if not WS_URL:
        print(f"■ 발화 확보: {size}B, {dur:.1f}s (WS_URL 미지정 — 전송 안 함)")
        return None, meta

    t0 = time.monotonic()
    deadline = t0 + WS_TIMEOUT_S

    def mark(name):
        """단계 도착 시각을 전송 시작 기준으로 기록하고 반환한다."""
        elapsed = time.monotonic() - t0
        meta["stages"].append((name, elapsed))
        return elapsed

    try:
        ws = WSClient(WS_URL, timeout=WS_TIMEOUT_S)
    except Exception as e:
        print(f"[WS 연결 실패] {e}", file=sys.stderr)
        return None, meta

    fmt = None
    pcm = bytearray()
    try:
        ws.send_binary(wav_bytes)
        print(f"→ WS 전송 ({size}B, {dur:.1f}s)")

        while True:
            msg = ws.recv_message(deadline)
            opcode, payload = msg

            if opcode == CLOSE:
                code = struct.unpack(">H", payload[:2])[0] if len(payload) >= 2 else None
                why = payload[2:].decode("utf-8", "replace")
                print(f"   [WS 종료] code={code} {why}", file=sys.stderr)
                break

            if opcode == BINARY:
                if not pcm:
                    print(f"   첫 오디오     {mark('first_audio'):5.2f}s")
                pcm += payload
                continue

            try:
                ev = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                print(f"   [알 수 없는 텍스트] {payload[:200]!r}")
                continue

            kind = ev.get("type")
            if ev.get("request_id"):
                meta["request_id"] = ev["request_id"]

            if kind == "accepted":
                print(f"   accepted     {mark('accepted'):5.2f}s  "
                      f"{ev.get('bytes')}B {ev.get('duration_sec')}s")
            elif kind == "stt_result":
                meta["stt"] = ev.get("text", "")
                print(f"   들은 말(STT)  {mark('stt'):5.2f}s  {meta['stt']}")
            elif kind == "llm_result":
                meta["llm"] = ev.get("text", "")
                print(f"   답한 말(LLM)  {mark('llm'):5.2f}s  {meta['llm']}")
            elif kind == "tts_start":
                fmt = (int(ev.get("sample_rate", 32000)),
                       int(ev.get("channels", 1)),
                       ev.get("sample_format", "s16le"))
                print(f"   tts_start    {mark('tts_start'):5.2f}s  "
                      f"{fmt[0]}Hz {fmt[1]}ch {fmt[2]}")
            elif kind == "tts_end":
                meta["rtt"] = mark("tts_end")
                total = ev.get("total_bytes")
                if total is not None and total != len(pcm):
                    print(f"   [경고] total_bytes={total} 인데 실제 {len(pcm)}B 받았다",
                          file=sys.stderr)
                print(f"   tts_end      {meta['rtt']:5.2f}s  {len(pcm)}B  "
                      f"(왕복 {meta['rtt']:.2f}s)")
                break
            elif kind == "busy":
                # 서버가 다른 요청을 처리 중이라 이 턴은 접수되지 않았다.
                # 기다려도 tts_end 는 오지 않으므로 즉시 포기한다 — 계속 기다리면
                # WS_TIMEOUT_S 를 통째로 버리고 그 사이 사용자 말도 못 받는다.
                mark("busy")
                print(f"[서버 사용 중] {ev.get('message')} — 이 발화는 버린다",
                      file=sys.stderr)
                break
            elif kind == "error":
                mark("error")
                print(f"[서버 오류] stage={ev.get('stage')} {ev.get('message')}",
                      file=sys.stderr)
                break
            else:
                print(f"   [모르는 이벤트] {kind}: "
                      f"{payload[:200].decode('utf-8', 'replace')}")

    except socket.timeout:
        print(f"[WS 타임아웃] {WS_TIMEOUT_S}s 안에 응답이 끝나지 않았다 "
              f"(WS_TIMEOUT_S 를 올려보라)", file=sys.stderr)
    except Exception as e:
        print(f"[WS 전송 실패] {type(e).__name__}: {e}", file=sys.stderr)
    finally:
        ws.close()

    if not pcm:
        return None, meta
    if fmt is None:
        # tts_start 없이 오디오만 온 경우. 실측 기준값으로 가정하되 알린다.
        print("   [경고] tts_start 없이 오디오가 왔다 — 32kHz 1ch s16le 로 가정",
              file=sys.stderr)
        fmt = (32000, 1, "s16le")
    reply = pcm_to_wav(bytes(pcm), *fmt)
    if reply is None:
        print(f"   [재생 불가] 모르는 sample_format: {fmt[2]} — 서버에 확인 필요",
              file=sys.stderr)
        return None, meta
    meta["reply_type"] = f"raw PCM -> WAV ({fmt[0]}Hz {fmt[1]}ch {fmt[2]})"
    return reply, meta


ORIG_SAVE_TURN = capture.save_turn


def save_turn_with_stages(turn_id, sent_wav, reply_wav, meta):
    """capture.save_turn 을 그대로 쓰고, WS 만 알 수 있는 정보를 덧붙인다.

    단계별 도착 시각과 request_id 는 REST 에는 없던 것이라 turn 기록에 추가한다.
    request_id 가 있으면 서버 로그와 같은 턴을 대조할 수 있다.
    """
    ORIG_SAVE_TURN(turn_id, sent_wav, reply_wav, meta)
    if not capture.SAVE_TURNS:
        return
    extra = []
    if meta.get("request_id"):
        extra.append(f"request_id : {meta['request_id']}")
    if meta.get("stages"):
        extra.append("단계별 도착(전송 시작 기준)")
        extra += [f"  {name:<12}: {t:.2f}s" for name, t in meta["stages"]]
    if not extra:
        return
    path = capture.TURN_DIR / f"{turn_id}.txt"
    with path.open("a", encoding="utf-8") as f:
        f.write("\n".join(extra) + "\n")


if __name__ == "__main__":
    # capture.py 를 수정하지 않고 전송 계층만 교체한다. capture.main() 이 이 이름들을
    # 호출 시점에 모듈 전역에서 찾으므로, 여기서 바꿔 두면 그대로 반영된다.
    capture.send_utterance = send_utterance_ws
    capture.save_turn = save_turn_with_stages
    # capture.save_turn 의 "응답 없음" 분기가 SERVER_URL 을 보고 판단하므로 맞춰준다.
    capture.SERVER_URL = WS_URL

    print(f"[WebSocket 판] 전송: {WS_URL or '(WS_URL 미지정 — 전송 안 함)'}"
          f"  타임아웃 {WS_TIMEOUT_S:g}s")
    try:
        capture.main()
    except KeyboardInterrupt:
        print("\n종료합니다.")
