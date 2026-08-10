#!/usr/bin/env python3
"""
S2S 엣지 캡처 — 시동어 + VAD로 발화를 잘라 S2S 서버로 전송

젯슨을 엣지 클라이언트로 사용한다. 무거운 S2S 모델은 별도 GPU 서버에서 돌리고,
젯슨은 "언제부터 언제까지가 발화인지"를 판단해 그 구간만 보낸다.
(젯슨에서 STT를 하지 않으므로 GPU/CUDA/torch 불필요)

  - 시동어: openWakeWord (계정/키 불필요, Apache-2.0)
  - 발화 감지(VAD): silero-vad (신경망, 소음에 강함) — onnxruntime로 실행

흐름:
  [WAKE]   openWakeWord로 시동어 감지 (80ms = 1280샘플 청크)
     -> 감지되면
  [LISTEN] silero-VAD로 발화 시작/끝 감지 -> 발화 구간을 서버로 전송
     -> 서버가 오디오로 답하면 재생 -> 다시 [WAKE] (매 발화마다 시동어)

환경변수 (차량 등 현장 튜닝용):
  OWW_MODEL          시동어 모델 이름 또는 .onnx 경로 (기본: hey_jarvis)
  OWW_THRESHOLD      시동어 감지 임계값 0~1 (기본: 0.5)
  SILERO_THRESHOLD   발화 판정 임계값 0~1 (기본: 0.5, 소음 심하면 0.6~0.7)
  END_SILENCE_MS     마지막 음성 뒤 침묵이 이만큼 지속되면 발화 끝 (기본: 450)
  LISTEN_TIMEOUT_MS  시동어 후 이만큼 말이 없으면 다시 대기 (기본: 6000)
  MAX_UTTERANCE_MS   발화 최대 길이. 넘으면 끊어서 전송 (기본: 60000)
  SILERO_ONNX_PATH   silero_vad.onnx 경로 직접 지정(선택)
  INPUT_DEVICE       입력 장치 인덱스(숫자) 또는 이름 일부(예: Brio). 미지정 시 기본 장치
  INPUT_DEVICE_MATCH 자동 선택 시 우선할 이름(쉼표 구분, 기본: Brio/Webcam/USB)
  AUTO_INPUT_DEVICE  0이면 자동 선택을 끄고 PortAudio 기본 입력 장치를 사용
  OUTPUT_DEVICE      응답 재생 장치 인덱스(숫자) 또는 이름 일부. 미지정 시 기본 장치
  SERVER_URL         발화 오디오를 POST할 서버 엔드포인트. 없으면 전송하지 않음
  SERVER_FIELD       multipart 파일 필드 이름 (기본: file)
  SERVER_TIMEOUT_S   서버 응답 대기 시간(초). 넘으면 그 발화는 버려진다 (기본: 10)
  SAVE_TURNS         1이면 turns/ 에 턴 하나를 묶어서 남긴다:
                       <턴ID>_sent.wav   보낸 발화
                       <턴ID>_reply.wav  받은 응답
                       <턴ID>.txt        STT/LLM 텍스트 + 왕복시간 + 포맷·peak
                     응답 품질 문제가 캡처/STT/LLM/TTS 중 어디서 생겼는지
                     가르는 데 쓴다. 스피커가 없어도 눈으로 확인할 수 있다
"""

import collections
import io
import json
import math
import os
import queue
import signal
import sys
import time
import urllib.parse
import urllib.error
import urllib.request
import uuid
import wave
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import onnxruntime as ort
import sounddevice as sd
import openwakeword
from openwakeword.model import Model

# ---- 오디오 공통 ----------------------------------------------------------
SAMPLE_RATE = 16000        # openWakeWord, silero-VAD 모두 16kHz
CHANNELS = 1

# ---- silero-VAD ----------------------------------------------------------
SIL_CHUNK_SAMPLES = 512            # silero v5는 16kHz에서 512샘플(32ms) 단위
SIL_CHUNK_BYTES = SIL_CHUNK_SAMPLES * 2
CHUNK_MS = SIL_CHUNK_SAMPLES * 1000 // SAMPLE_RATE   # 32ms

SILERO_THRESHOLD = float(os.environ.get("SILERO_THRESHOLD", "0.5"))
START_VOICED_CHUNKS = 5            # 연속 음성 ~160ms -> 발화 시작
END_SILENCE_MS = int(os.environ.get("END_SILENCE_MS", "450"))
MAX_UTTERANCE_MS = int(os.environ.get("MAX_UTTERANCE_MS", "60000"))
LISTEN_TIMEOUT_MS = int(os.environ.get("LISTEN_TIMEOUT_MS", "6000"))

# Never end earlier than the configured duration. Silero consumes 32ms frames,
# so a 600ms REST endpoint is confirmed on frame 19 (about 608ms).
END_SILENCE_CHUNKS = math.ceil(END_SILENCE_MS / CHUNK_MS)
MAX_UTTERANCE_CHUNKS = math.ceil(MAX_UTTERANCE_MS / CHUNK_MS)
LISTEN_TIMEOUT_CHUNKS = math.ceil(LISTEN_TIMEOUT_MS / CHUNK_MS)

# ---- openWakeWord ---------------------------------------------------------
OWW_CHUNK_SAMPLES = 1280           # 80ms 권장 청크
OWW_CHUNK_BYTES = OWW_CHUNK_SAMPLES * 2

# ---- 전송/출력 ------------------------------------------------------------
SERVER_URL = os.environ.get("SERVER_URL")          # 있으면 HTTP POST 전송
SERVER_FIELD = os.environ.get("SERVER_FIELD", "file")   # multipart 파일 필드 이름
# 서버 응답 대기. 지금 서버는 다 계산하고 한 번에 답하므로 사실상 처리시간 상한이다.
# 넘기면 그 발화는 버려진다(재시도 없음) — 서버가 느려지면 이 값을 올린다.
SERVER_TIMEOUT_S = float(os.environ.get("SERVER_TIMEOUT_S", "10"))
# 턴 하나의 산출물(보낸 오디오 / 받은 오디오 / 텍스트)을 같은 이름으로 묶어 남긴다.
# 재생 성공 여부와 무관하게 저장한다 — 출력 장치가 없는 지금은 이게 유일한 확인
# 수단이고, HDMI처럼 "재생됐다고 하는데 아무 소리도 안 나는" 경우도 잡힌다.
SAVE_TURNS = os.environ.get("SAVE_TURNS") == "1"
TURN_DIR = Path("turns")                            # 턴 기록 저장 위치
ORIN_CALLBACK_BASE = os.environ.get("ORIN_CALLBACK_BASE", "").rstrip("/")
ORIN_CALLBACK_TOKEN = os.environ.get("ORIN_CALLBACK_TOKEN", "")
VAD_TRIM_PADDING_MS = int(os.environ.get("VAD_TRIM_PADDING_MS", "96"))
LISTEN_PROBE_MS = int(os.environ.get("LISTEN_PROBE_MS", "250"))
CONTROL_FILE = os.environ.get("ILONA_EDGE_VOICE_CONTROL_FILE", "").strip()
CONTROL_TOKEN = os.environ.get("ILONA_EDGE_VOICE_CONTROL_TOKEN", "").strip()
_control_request = None
# -------------------------------------------------------------------------


def emit_event(event_type, **fields):
    """Best-effort observation callback; failures never alter capture control flow."""
    if not ORIN_CALLBACK_BASE:
        return False
    payload = {"type": event_type, "timestamp": time.time(), **fields}
    data = __import__("json").dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        f"{ORIN_CALLBACK_BASE}/api/orin/edge-voice/event",
        data=data,
        headers={
            "Content-Type": "application/json",
            "X-Ilona-Token": ORIN_CALLBACK_TOKEN,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=2) as response:
            response.read()
        return True
    except Exception as exc:
        print(f"[Orin 이벤트 콜백 실패] {event_type}: {exc}", file=sys.stderr)
        return False


def forward_reply(wav_bytes, latency):
    """Forward the raw server WAV to Orin; the phone remains the only speaker."""
    if not ORIN_CALLBACK_BASE:
        return False
    headers = {
        "Content-Type": "audio/wav",
        "X-Ilona-Token": ORIN_CALLBACK_TOKEN,
        "X-Voice-Trace-Id": str(latency["trace_id"]),
        "X-Voice-Utterance-End-Monotonic-Ns": str(
            latency["utterance_end_monotonic_ns"]
        ),
        "X-Voice-Vad-End-Confirmation-Ms": str(
            latency["vad_end_confirmation_ms"]
        ),
        "X-Voice-Preprocess-Ms": str(latency["preprocess_ms"]),
        "X-Voice-Multipart-Build-Ms": str(latency["multipart_build_ms"]),
        "X-Voice-End-To-Request-Ms": str(latency["end_to_request_start_ms"]),
        "X-Voice-Http-Ttfb-Ms": str(latency["http_ttfb_ms"]),
        "X-Voice-Http-Download-Ms": str(latency["http_response_download_ms"]),
        "X-Voice-Roundtrip-Ms": str(latency["server_roundtrip_ms"]),
        "X-Voice-End-To-Response-Ms": str(latency["end_to_server_response_ms"]),
    }
    if latency.get("server_timing"):
        server_timing = latency["server_timing"]
        headers["X-Voice-Server-Timing"] = (
            json.dumps(
                server_timing,
                ensure_ascii=True,
                separators=(",", ":"),
            )
            if isinstance(server_timing, (dict, list))
            else str(server_timing)
        )
    for header_name, key in (
        (
            "X-Voice-Hard-Endpoint-To-STT-Final-Ms",
            "hard_endpoint_to_stt_final_ms",
        ),
        (
            "X-Voice-Hard-Endpoint-To-Reply-Ms",
            "hard_endpoint_to_reply_ms",
        ),
        ("X-Voice-Last-PCM-To-Reply-Ms", "last_pcm_to_reply_ms"),
    ):
        value = latency.get(key)
        if value is not None:
            headers[header_name] = str(value)
    for header_name, key in (
        ("X-Voice-Request-Kind", "request_kind"),
        ("X-Voice-Request-Id", "request_id"),
        ("X-Voice-Management-Session-Id", "management_session_id"),
        ("X-Voice-Action-Generation-Id", "action_generation_id"),
        ("X-Voice-Intervention-Index", "intervention_index"),
        ("X-Voice-Required-Action", "required_action"),
        ("X-Voice-Audio-Level", "audio_level"),
    ):
        value = latency.get(key)
        if value is not None:
            headers[header_name] = str(value)
    request = urllib.request.Request(
        f"{ORIN_CALLBACK_BASE}/api/orin/edge-voice/reply",
        data=wav_bytes,
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            response.read()
        return True
    except Exception as exc:
        print(f"[Orin 응답 전달 실패] {exc}", file=sys.stderr)
        return False


def forward_pcm_stream_control(action, payload):
    """Forward PCM stream start/end/cancel metadata to the local Orin runtime."""
    if not ORIN_CALLBACK_BASE:
        return False
    if action not in {"start", "end", "cancel"}:
        raise ValueError(f"unsupported PCM stream action: {action}")
    body = json.dumps(
        payload,
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")
    request = urllib.request.Request(
        f"{ORIN_CALLBACK_BASE}/api/orin/edge-voice/stream/{action}",
        data=body,
        headers={
            "Content-Type": "application/json",
            "X-Ilona-Token": ORIN_CALLBACK_TOKEN,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=2) as response:
            response.read()
        return True
    except Exception as exc:
        print(
            f"[Orin PCM stream {action} 전달 실패] {exc}",
            file=sys.stderr,
        )
        return False


def forward_pcm_stream_chunk(
    pcm_bytes,
    *,
    stream_id,
    sequence,
    utterance_id,
    generation_id,
    audio_version,
):
    """Forward one raw PCM chunk without waiting for the complete TTS reply."""
    if not ORIN_CALLBACK_BASE:
        return False
    request = urllib.request.Request(
        f"{ORIN_CALLBACK_BASE}/api/orin/edge-voice/stream/chunk",
        data=pcm_bytes,
        headers={
            "Content-Type": "audio/pcm",
            "X-Ilona-Token": ORIN_CALLBACK_TOKEN,
            "X-Voice-Stream-Id": str(stream_id),
            "X-Voice-Chunk-Sequence": str(int(sequence)),
            "X-Voice-Utterance-Id": str(utterance_id),
            "X-Voice-Generation-Id": str(int(generation_id)),
            "X-Voice-Audio-Version": str(int(audio_version)),
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=2) as response:
            response.read()
        return True
    except Exception as exc:
        print(
            f"[Orin PCM chunk 전달 실패] seq={sequence}: {exc}",
            file=sys.stderr,
        )
        return False


def _request_control(action):
    global _control_request
    _control_request = action


def _consume_authenticated_control(signal_action):
    """Accept supervisor signals only with a fresh matching control command."""
    if signal_action is None:
        return None
    if not CONTROL_FILE or not CONTROL_TOKEN:
        # Standalone capture.py remains usable. The supervised Orin runtime
        # always supplies both values and therefore takes the authenticated path.
        return signal_action
    control_path = Path(CONTROL_FILE)
    try:
        command = json.loads(control_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        emit_event(
            "voice_control_ignored",
            signal_action=signal_action,
            reason="missing_or_invalid_control_command",
            error_type=type(exc).__name__,
        )
        return None
    finally:
        try:
            control_path.unlink(missing_ok=True)
        except OSError:
            pass
    issued_ns = int(command.get("issued_monotonic_ns", 0))
    age_ms = (
        (time.monotonic_ns() - issued_ns) / 1_000_000
        if issued_ns > 0
        else float("inf")
    )
    try:
        target_pid = int(command.get("target_pid", -1))
    except (TypeError, ValueError):
        target_pid = -1
    checks = {
        "token": command.get("token") == CONTROL_TOKEN,
        "action": command.get("action") == signal_action,
        "target_pid": target_pid == os.getpid(),
        "fresh": 0.0 <= age_ms <= 5000.0,
    }
    if not all(checks.values()):
        emit_event(
            "voice_control_ignored",
            signal_action=signal_action,
            reason="control_authentication_failed",
            checks=checks,
            command_sequence=command.get("sequence"),
            command_age_ms=round(age_ms, 3),
        )
        return None
    emit_event(
        "voice_control_accepted",
        action=signal_action,
        command_sequence=command.get("sequence"),
        command_age_ms=round(age_ms, 3),
    )
    return signal_action


def _install_signal_handlers():
    signal.signal(signal.SIGUSR1, lambda *_: _request_control("listen"))
    signal.signal(signal.SIGUSR2, lambda *_: _request_control("pause"))
    signal.signal(signal.SIGHUP, lambda *_: _request_control("wake"))


class SileroVAD:
    """silero-vad ONNX 모델을 onnxruntime로 실행하는 경량 래퍼 (torch 불필요).
    청크마다 음성 확률(0~1)을 반환하며 RNN 상태를 내부에 유지한다.
    silero v4(h,c) / v5(state) 서명 차이를 입력 이름으로 자동 판별한다.
    """

    def __init__(self, onnx_path, sr=SAMPLE_RATE):
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 1
        opts.inter_op_num_threads = 1
        self.sess = ort.InferenceSession(
            onnx_path, sess_options=opts, providers=["CPUExecutionProvider"]
        )
        self.sr = sr
        # silero v5는 입력이 (input, state, sr), v4는 (input, h, c, sr)
        self.is_v5 = any(i.name == "state" for i in self.sess.get_inputs())
        self.reset()

    def reset(self):
        self._state = np.zeros((2, 1, 128), dtype=np.float32)   # v5
        self._h = np.zeros((2, 1, 64), dtype=np.float32)        # v4
        self._c = np.zeros((2, 1, 64), dtype=np.float32)        # v4

    def prob(self, chunk_int16):
        x = (chunk_int16.astype(np.float32) / 32768.0).reshape(1, -1)
        sr = np.array(self.sr, dtype=np.int64)
        if self.is_v5:
            out = self.sess.run(None, {"input": x, "state": self._state, "sr": sr})
            self._state = out[1]
        else:
            out = self.sess.run(
                None, {"input": x, "h": self._h, "c": self._c, "sr": sr}
            )
            self._h, self._c = out[1], out[2]
        return float(np.asarray(out[0]).squeeze())


def find_silero_onnx():
    """silero_vad.onnx 위치를 찾는다.
    1) 환경변수 지정 -> 2) openWakeWord 번들 재사용 -> 3) 로컬 캐시로 다운로드
    """
    p = os.environ.get("SILERO_ONNX_PATH")
    if p and Path(p).exists():
        return p

    oww_dir = Path(openwakeword.__file__).parent
    for cand in oww_dir.rglob("silero_vad*.onnx"):
        return str(cand)

    cache = Path("models")
    cache.mkdir(exist_ok=True)
    dest = cache / "silero_vad.onnx"
    if not dest.exists():
        url = ("https://raw.githubusercontent.com/snakers4/silero-vad/"
               "master/src/silero_vad/data/silero_vad.onnx")
        print(f"silero-VAD 모델 다운로드 중: {url}")
        urllib.request.urlretrieve(url, dest)
    return str(dest)


def _input_device_candidates(devices, requested):
    """Return input device indices in preference order without duplicates."""
    candidates = []

    def add(index):
        if index not in candidates:
            candidates.append(index)

    # A webcam/USB microphone must win over Jetson's many virtual APE inputs.
    for pattern in requested:
        for index, info in enumerate(devices):
            if (
                int(info["max_input_channels"]) > 0
                and pattern in str(info["name"]).lower()
            ):
                add(index)

    try:
        default_input = int(sd.default.device[0])
    except (TypeError, ValueError, IndexError):
        default_input = -1
    if 0 <= default_input < len(devices):
        if int(devices[default_input]["max_input_channels"]) > 0:
            add(default_input)

    for index, info in enumerate(devices):
        if int(info["max_input_channels"]) > 0:
            add(index)
    return candidates


def _usable_input_device(index, info):
    try:
        sd.check_input_settings(
            device=index,
            channels=CHANNELS,
            dtype="int16",
            samplerate=SAMPLE_RATE,
        )
        return True
    except Exception as exc:
        print(
            f"입력 장치 제외: {index} ({info['name']}) — {exc}",
            file=sys.stderr,
        )
        return False


def resolve_device(env_name):
    """INPUT_DEVICE / OUTPUT_DEVICE 환경변수를 sounddevice가 이해하는 형태로 변환.
    숫자면 장치 인덱스, 문자열이면 이름 부분일치, 없으면 None(기본 장치)."""
    dev = os.environ.get(env_name, "").strip()
    devices = list(sd.query_devices())
    if dev and dev.isdigit():
        index = int(dev)
        if (
            0 <= index < len(devices)
            and int(devices[index]["max_input_channels" if env_name == "INPUT_DEVICE"
                            else "max_output_channels"]) > 0
        ):
            return index
        raise RuntimeError(f"{env_name} 장치 인덱스가 현재 유효하지 않음: {index}")

    requested = [
        item.strip().lower()
        for item in (
            dev
            or os.environ.get(
                "INPUT_DEVICE_MATCH",
                os.environ.get(
                    "ILONA_AUDIO_INPUT_MATCH",
                    "Brio 100,Brio,Webcam,USB Audio,USB",
                ),
            )
        ).split(",")
        if item.strip()
    ]
    if env_name != "INPUT_DEVICE" and not dev:
        return None

    if env_name == "INPUT_DEVICE" and not dev:
        auto = os.environ.get("AUTO_INPUT_DEVICE", "1").lower()
        if auto in {"0", "false", "no", "off"}:
            return None
        candidates = _input_device_candidates(devices, requested)
        for index in candidates:
            if _usable_input_device(index, devices[index]):
                return index
        raise RuntimeError("사용 가능한 입력 장치를 찾지 못했습니다.")

    matches = [
        (index, str(info["name"]))
        for index, info in enumerate(devices)
        if int(info["max_input_channels" if env_name == "INPUT_DEVICE"
                    else "max_output_channels"]) > 0
        and any(pattern in str(info["name"]).lower() for pattern in requested)
    ]
    if not matches:
        if dev:
            raise RuntimeError(f"{env_name} 장치를 찾지 못함: {dev}")
        return None
    if env_name == "INPUT_DEVICE":
        for index, _name in matches:
            if _usable_input_device(index, devices[index]):
                return index
        raise RuntimeError(f"{env_name} 후보를 열 수 없음: {dev}")
    if len(matches) > 1:
        print(f"{env_name} 후보 {matches}; 첫 장치를 사용합니다.")
    return matches[0][0]


def drain(q):
    """큐에 쌓인 오디오를 버린다 (전송·재생 동안 밀린 입력 폐기용)."""
    while True:
        try:
            q.get_nowait()
        except queue.Empty:
            return


def build_oww():
    model_spec = os.environ.get("OWW_MODEL", "hey_jarvis")
    threshold = float(os.environ.get("OWW_THRESHOLD", "0.3"))
    openwakeword.utils.download_models()   # 특징/시동어 모델 (있으면 skip)
    model = Model(wakeword_models=[model_spec], inference_framework="onnx")
    label = Path(model_spec).stem if model_spec.endswith(".onnx") else model_spec
    return model, threshold, label


def utterance_to_wav_bytes(frames):
    """캡처한 프레임들을 메모리상의 WAV 바이트로 만든다 (디스크 안 씀)."""
    bio = io.BytesIO()
    with wave.open(bio, "wb") as wf:
        wf.setnchannels(CHANNELS)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(b"".join(frames))
    return bio.getvalue()


def build_multipart(field_name, filename, file_bytes, content_type="audio/wav"):
    """multipart/form-data 바디를 만든다 (curl -F 와 동일한 형식).
    반환: (본문 바이트, Content-Type 헤더 값)"""
    boundary = "----s2s" + uuid.uuid4().hex
    crlf = "\r\n"
    body = io.BytesIO()
    body.write(f"--{boundary}{crlf}".encode())
    body.write(
        f'Content-Disposition: form-data; name="{field_name}"; '
        f'filename="{filename}"{crlf}'.encode()
    )
    body.write(f"Content-Type: {content_type}{crlf}{crlf}".encode())
    body.write(file_bytes)
    body.write(f"{crlf}--{boundary}--{crlf}".encode())
    return body.getvalue(), f"multipart/form-data; boundary={boundary}"


def looks_like_wav(data):
    """바이트가 RIFF/WAVE 헤더로 시작하는지. Content-Type을 믿을 수 없을 때 쓴다.
    (FastAPI가 오디오를 application/octet-stream 으로 보내는 경우가 흔하다)"""
    return len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WAVE"


def to_int16(frames, width, ch):
    """WAV 프레임을 int16으로 맞춘다. 서버 TTS가 어떤 비트심도로 주든 재생되게 한다.
    반환: (samples, ch) 배열, 지원하지 않는 폭이면 None"""
    if width == 2:
        a = np.frombuffer(frames, dtype="<i2")
    elif width == 1:                                    # unsigned 8bit
        a = ((np.frombuffer(frames, dtype=np.uint8).astype(np.int16) - 128) << 8)
    elif width == 4:                                    # 32bit int -> 상위 16bit
        a = (np.frombuffer(frames, dtype="<i4") >> 16).astype(np.int16)
    elif width == 3:                                    # 24bit packed -> 상위 16bit
        b = np.frombuffer(frames, dtype=np.uint8).reshape(-1, 3)
        a = ((b[:, 2].astype(np.int8).astype(np.int32) << 8)
             | b[:, 1].astype(np.int32)).astype(np.int16)
    else:
        return None
    return a.reshape(-1, ch)


def wav_summary(wav_bytes):
    """WAV 한 줄 요약과 peak(최대 진폭)를 만든다. 읽을 수 없으면 이유를 요약에 담는다.

    peak 가 0이면 무음이다. 보낸 쪽이 0이면 마이크/VAD 문제, 받은 쪽이 0이면 서버
    TTS 문제라서, 소리를 못 듣는 환경에서도 어느 단계가 원인인지 갈린다.
    반환: (요약 문자열, peak 또는 None)
    """
    size = len(wav_bytes)
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            ch, width, rate = wf.getnchannels(), wf.getsampwidth(), wf.getframerate()
            frames = wf.readframes(wf.getnframes())
    except wave.Error as e:
        return f"{size}B  (WAV로 읽을 수 없음: {e})", None
    audio = to_int16(frames, width, ch)
    if audio is None:
        return f"{rate}Hz {ch}ch {width * 8}bit  {size}B  (peak 계산 불가)", None
    peak = int(np.abs(audio).max()) if audio.size else 0
    return (f"{len(audio) / rate:.1f}s  {rate}Hz {ch}ch {width * 8}bit  "
            f"{size}B  peak={peak}"), peak


def save_turn(turn_id, sent_wav, reply_wav, meta):
    """턴 하나의 산출물을 같은 이름으로 묶어 남긴다 (SAVE_TURNS=1).

    응답이 이상할 때 캡처 / STT / LLM / TTS 중 어디가 원인인지 가르려면 네 개가
    한 턴으로 묶여 있어야 한다. 파일명 접두사를 공유하므로 정렬만 하면 짝이 붙고,
    .txt 하나를 그대로 팀에 공유할 수 있다.
    """
    if not SAVE_TURNS:
        return
    TURN_DIR.mkdir(exist_ok=True)

    sent_line, sent_peak = wav_summary(sent_wav)
    (TURN_DIR / f"{turn_id}_sent.wav").write_bytes(sent_wav)
    lines = [f"turn {turn_id}", f"발화       : {sent_line}"]

    if meta.get("rtt") is not None:
        lines.append(f"왕복       : {meta['rtt']:.2f}s")
    if meta.get("stt"):
        lines.append(f"들은 말    : {meta['stt']}")
    if meta.get("llm"):
        lines.append(f"답한 말    : {meta['llm']}")

    reply_peak = None
    if reply_wav:
        reply_line, reply_peak = wav_summary(reply_wav)
        (TURN_DIR / f"{turn_id}_reply.wav").write_bytes(reply_wav)
        lines.append(
            f"응답 오디오: {reply_line}  {meta.get('reply_type') or ''}".rstrip())
    elif SERVER_URL:
        lines.append("응답 오디오: (없음 — 전송 실패이거나 오디오가 아닌 응답)")

    (TURN_DIR / f"{turn_id}.txt").write_text("\n".join(lines) + "\n",
                                             encoding="utf-8")
    peaks = f"발화 peak={sent_peak}"
    if reply_peak is not None:
        peaks += f" → 응답 peak={reply_peak}"
    print(f"□ 턴 저장: {TURN_DIR}/{turn_id}_*  ({peaks})")


def play_wav_bytes(wav_bytes, turn_id):
    """서버가 보낸 WAV를 재생한다.

    출력 장치가 아직 없는 환경(젯슨에 스피커 미장착)에서도 파이프라인이 멈추지
    않도록, 재생에 실패하면 파일로 떨구고 넘어간다.
    MVP라 동기 재생이다 — 재생 동안 마이크 입력은 큐에 쌓이고 호출한 쪽에서 버린다.
    """
    def keep(why):
        """재생하지 못한 응답을 남긴다 (SAVE_TURNS로 이미 저장했으면 이유만 알린다)."""
        path = TURN_DIR / f"{turn_id}_reply.wav"
        if SAVE_TURNS:
            print(f"   재생 못 함: {why} — {path} 확인", file=sys.stderr)
            return
        TURN_DIR.mkdir(exist_ok=True)
        path.write_bytes(wav_bytes)
        print(f"□ 재생 못 한 응답 저장: {path}  ({len(wav_bytes)}B, {why})")

    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            ch, width, rate = wf.getnchannels(), wf.getsampwidth(), wf.getframerate()
            frames = wf.readframes(wf.getnframes())
    except wave.Error as e:
        print(f"[재생 불가] WAV로 읽을 수 없음: {e}", file=sys.stderr)
        if "unknown format: 3" in str(e):
            # wave 모듈은 IEEE float WAV를 못 읽는다. 서버에 16bit PCM을 요청해야 한다.
            print("   32bit float WAV로 보인다 — 서버에 16bit PCM WAV를 요청할 것",
                  file=sys.stderr)
        keep("WAV 파싱 실패")
        return

    audio = to_int16(frames, width, ch)
    if audio is None:
        print(f"[재생 불가] 지원하지 않는 비트심도 (sampwidth={width})", file=sys.stderr)
        keep(f"{width * 8}bit 미지원")
        return
    if width != 2:
        print(f"   {width * 8}bit -> 16bit 변환")
    print(f"♪ 응답 재생 ({rate}Hz {ch}ch, {len(audio) / rate:.1f}s)")
    try:
        sd.play(audio, samplerate=rate, device=resolve_device("OUTPUT_DEVICE"),
                blocking=True)
    except Exception as e:
        print(f"[재생 실패] {e}", file=sys.stderr)
        keep("재생 실패")


def send_utterance(
    wav_bytes,
    dur,
    turn_id,
    utterance_end_ns,
    vad_end_confirmation_ms,
    preprocess_ms,
):
    """확보한 발화 오디오를 서버로 보내고, 응답 오디오와 턴 정보를 함께 반환한다.
    전송 방식은 이 함수 한 곳에서만 바뀐다.
    (추후 WebSocket 등으로 바꿔도 캡처 로직은 건드리지 않는다)
    반환: (응답 오디오 바이트 또는 None, 턴 정보 dict)
    """
    size = len(wav_bytes)
    trace_id = uuid.uuid4().hex
    meta = {"trace_id": trace_id}
    if not SERVER_URL:
        print(f"■ 발화 확보: {size}B, {dur:.1f}s (SERVER_URL 미지정 — 전송 안 함)")
        return None, meta

    # 보내는 파일명에도 턴 ID를 넣는다 — 서버 로그와 엣지 턴 기록을 같은 ID로 맞춘다.
    multipart_started = time.monotonic_ns()
    data, content_type = build_multipart(
        SERVER_FIELD, f"utt_{turn_id}.wav", wav_bytes)
    multipart_ms = (time.monotonic_ns() - multipart_started) / 1_000_000
    request_started_ns = time.monotonic_ns()
    end_to_request_ms = (request_started_ns - utterance_end_ns) / 1_000_000
    emit_event(
        "voice_server_request_started",
        trace_id=trace_id,
        server_url=SERVER_URL,
        bytes=size,
        duration_sec=dur,
        timeout_sec=SERVER_TIMEOUT_S,
    )
    try:
        req = urllib.request.Request(
            SERVER_URL, data=data,
            headers={"Content-Type": content_type,
                     "Accept": "audio/wav, application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=SERVER_TIMEOUT_S) as resp:
            first_response_ns = time.monotonic_ns()
            reply_type = resp.headers.get("Content-Type", "")
            body = resp.read()
            response_done_ns = time.monotonic_ns()
            meta["rtt"] = (response_done_ns - request_started_ns) / 1_000_000_000
            meta["reply_type"] = reply_type
            print(f"→ 서버 전송 완료 ({size}B, {dur:.1f}s) "
                  f"[HTTP {resp.status}] 응답 {len(body)}B {reply_type} "
                  f"(왕복 {meta['rtt']:.2f}s)")
            # 서버가 STT/LLM 결과 텍스트를 헤더로 같이 준다 (percent-encoding).
            # 응답이 이상할 때 STT가 잘못 들었는지 / LLM이 이상하게 답했는지 /
            # TTS가 깨졌는지 — 어느 단계 문제인지 가르는 1차 근거다.
            for hdr, key, tag in (("X-STT-Text", "stt", "들은 말(STT)"),
                                  ("X-LLM-Text", "llm", "답한 말(LLM)")):
                val = resp.headers.get(hdr)
                if val:
                    meta[key] = urllib.parse.unquote(val)
                    print(f"   {tag}: {meta[key]}")
            server_timing = resp.headers.get("Server-Timing")
            # 오디오로 답하면 재생하고, 아니면(JSON 등) 로그만 남긴다.
            # Content-Type만 믿지 않는다 — 서버가 audio/* 를 안 붙이고 보내는 일이
            # 흔하므로(application/octet-stream 등), RIFF 헤더도 같이 본다.
            valid_wav = reply_type.startswith("audio/") and looks_like_wav(body)
            valid_wav = valid_wav or looks_like_wav(body)
            if valid_wav:
                latency = {
                    "trace_id": trace_id,
                    "utterance_end_monotonic_ns": utterance_end_ns,
                    "vad_end_confirmation_ms": round(vad_end_confirmation_ms, 3),
                    "preprocess_ms": round(preprocess_ms, 3),
                    "multipart_build_ms": round(multipart_ms, 3),
                    "end_to_request_start_ms": round(end_to_request_ms, 3),
                    "http_ttfb_ms": round(
                        (first_response_ns - request_started_ns) / 1_000_000, 3
                    ),
                    "http_response_download_ms": round(
                        (response_done_ns - first_response_ns) / 1_000_000, 3
                    ),
                    "server_roundtrip_ms": round(
                        (response_done_ns - request_started_ns) / 1_000_000, 3
                    ),
                    "end_to_server_response_ms": round(
                        (response_done_ns - utterance_end_ns) / 1_000_000, 3
                    ),
                    "server_timing": server_timing,
                }
                emit_event(
                    "voice_server_response_received",
                    trace_id=trace_id,
                    http_status=resp.status,
                    response_bytes=len(body),
                    content_type=reply_type,
                    server_roundtrip_ms=latency["server_roundtrip_ms"],
                )
                forwarded = forward_reply(body, latency)
                emit_event(
                    "voice_reply_ready",
                    trace_id=trace_id,
                    bytes=len(body),
                    phone_forwarded=forwarded,
                )
                return body, meta
            if looks_like_wav(body):
                print(f"   Content-Type이 '{reply_type}' 이지만 WAV로 판단해 재생한다")
            emit_event(
                "voice_server_response_invalid",
                trace_id=trace_id,
                http_status=resp.status,
                content_type=reply_type,
                response_bytes=len(body),
                response_preview=body[:200].decode("utf-8", "replace"),
            )
            print(f"   {body[:500].decode('utf-8', 'replace')}")
    except urllib.error.HTTPError as e:
        response_body = e.read()
        preview = response_body[:500].decode("utf-8", "replace")
        print(f"[전송 실패] HTTP {e.code}: {preview}", file=sys.stderr)
        emit_event(
            "voice_server_request_failed",
            trace_id=trace_id,
            server_url=SERVER_URL,
            error_type=type(e).__name__,
            error=f"HTTP {e.code}",
            http_status=e.code,
            response_preview=preview,
        )
    except Exception as e:
        print(f"[전송 실패] {e}", file=sys.stderr)
        emit_event(
            "voice_server_request_failed",
            trace_id=trace_id,
            server_url=SERVER_URL,
            error_type=type(e).__name__,
            error=str(e),
        )
    return None, meta


def main():
    _install_signal_handlers()
    oww, oww_threshold, label = build_oww()
    vad = SileroVAD(find_silero_onnx())
    audio_q = queue.Queue()

    def cb(indata, frames, time_info, status):
        if status:
            print(f"[오디오 상태] {status}", file=sys.stderr)
        audio_q.put(bytes(indata))

    buf = bytearray()
    state = "WAKE"

    triggered = False
    voiced_run = 0
    silence_run = 0
    wait_run = 0
    preroll = collections.deque(maxlen=START_VOICED_CHUNKS)
    utterance = []
    last_voiced_ns = None
    last_probe_ns = 0

    def enter_listen():
        nonlocal state, triggered, voiced_run, silence_run, wait_run, utterance
        nonlocal last_voiced_ns
        state = "LISTEN"
        buf.clear()
        vad.reset()
        triggered = False
        voiced_run = 0
        silence_run = 0
        wait_run = 0
        preroll.clear()
        utterance = []
        last_voiced_ns = None
        drain(audio_q)
        emit_event(
            "voice_forced_listen",
            timeout_ms=LISTEN_TIMEOUT_MS,
            input_device=input_device,
        )

    def enter_wake(msg):
        nonlocal state
        state = "WAKE"
        buf.clear()
        if hasattr(oww, "reset"):
            oww.reset()
        print(msg)

    print(f"마이크 여는 중... 시동어: '{label}' | 발화감지: silero-VAD "
          f"(thr={SILERO_THRESHOLD}, 침묵끝={END_SILENCE_MS}ms)  (Ctrl+C 종료)")
    input_device = resolve_device("INPUT_DEVICE")
    if input_device is not None:
        input_info = sd.query_devices(input_device)
        print(f"입력 장치 선택: {input_device} ({input_info['name']})")
    with sd.RawInputStream(
        samplerate=SAMPLE_RATE,
        blocksize=OWW_CHUNK_SAMPLES,
        dtype="int16",
        channels=CHANNELS,
        device=input_device,
        callback=cb,
    ):
        emit_event(
            "wake_voice_ready",
            pid=os.getpid(),
            input_device=input_device,
            server_url=SERVER_URL,
            transport="http_wav",
        )
        print("대기 중 — 시동어를 말하세요.")
        while True:
            buf.extend(audio_q.get())
            global _control_request
            signal_action = _control_request
            _control_request = None
            control = _consume_authenticated_control(signal_action)
            if control == "pause":
                state = "PAUSED"
                buf.clear()
                drain(audio_q)
                emit_event("wake_voice_paused")
            elif control == "listen":
                enter_listen()
            elif control == "wake":
                enter_wake("대기 중 — 시동어를 말하세요.")
                emit_event("wake_voice_resumed")

            if state == "WAKE":
                # 80ms(1280샘플) 청크 단위로 시동어 점수 계산
                while len(buf) >= OWW_CHUNK_BYTES:
                    chunk = bytes(buf[:OWW_CHUNK_BYTES])
                    del buf[:OWW_CHUNK_BYTES]
                    audio_int16 = np.frombuffer(chunk, dtype=np.int16)
                    scores = oww.predict(audio_int16)
                    if scores and max(scores.values()) >= oww_threshold:
                        print("★ 시동어 감지! — 이제 말하세요.")
                        enter_listen()
                        break

            elif state == "LISTEN":
                # 32ms(512샘플) 청크 단위로 발화 시작/끝 감지 (silero)
                while len(buf) >= SIL_CHUNK_BYTES:
                    chunk = bytes(buf[:SIL_CHUNK_BYTES])
                    del buf[:SIL_CHUNK_BYTES]
                    audio_int16 = np.frombuffer(chunk, dtype=np.int16)
                    vad_probability = vad.prob(audio_int16)
                    is_speech = vad_probability >= SILERO_THRESHOLD
                    now_ns = time.monotonic_ns()
                    if now_ns - last_probe_ns >= LISTEN_PROBE_MS * 1_000_000:
                        last_probe_ns = now_ns
                        emit_event(
                            "voice_listen_probe",
                            rms=float(np.sqrt(np.mean(audio_int16.astype(np.float32) ** 2)))
                            / 32768.0,
                            peak=int(np.abs(audio_int16.astype(np.int32)).max()),
                            vad_probability=float(vad_probability),
                            vad_threshold=SILERO_THRESHOLD,
                            voiced_run=voiced_run,
                            required_voiced_chunks=START_VOICED_CHUNKS,
                        )

                    if not triggered:
                        preroll.append(chunk)
                        voiced_run = voiced_run + 1 if is_speech else 0
                        wait_run += 1
                        if voiced_run >= START_VOICED_CHUNKS:
                            triggered = True
                            last_voiced_ns = now_ns
                            print("▶ 발화 시작 — 녹음 중...")
                            emit_event("voice_recording_started")
                            utterance = list(preroll)
                            preroll.clear()
                            silence_run = 0
                        elif wait_run >= LISTEN_TIMEOUT_CHUNKS:
                            emit_event(
                                "voice_listen_timeout",
                                timeout_ms=LISTEN_TIMEOUT_MS,
                            )
                            enter_wake("…발화 없음 — 다시 대기. 시동어를 말하세요.")
                            break
                    else:
                        utterance.append(chunk)
                        if is_speech:
                            last_voiced_ns = now_ns
                        silence_run = 0 if is_speech else silence_run + 1
                        too_long = len(utterance) >= MAX_UTTERANCE_CHUNKS
                        if silence_run >= END_SILENCE_CHUNKS or too_long:
                            endpoint_confirmed_ns = time.monotonic_ns()
                            utterance_end_ns = (
                                last_voiced_ns or endpoint_confirmed_ns
                            )
                            vad_end_confirmation_ms = (
                                endpoint_confirmed_ns - utterance_end_ns
                            ) / 1_000_000
                            reason = "최대 길이" if too_long else "침묵"
                            raw_duration = len(utterance) * CHUNK_MS / 1000
                            preprocess_started = time.monotonic_ns()
                            if not too_long:
                                keep_silence = max(
                                    0, VAD_TRIM_PADDING_MS // CHUNK_MS
                                )
                                trim_chunks = max(0, silence_run - keep_silence)
                                if trim_chunks:
                                    utterance = utterance[:-trim_chunks]
                            dur = len(utterance) * CHUNK_MS / 1000
                            print(f"■ 발화 끝 ({reason}) — {dur:.1f}s")
                            wav_bytes = utterance_to_wav_bytes(utterance)
                            preprocess_ms = (
                                time.monotonic_ns() - preprocess_started
                            ) / 1_000_000
                            emit_event(
                                "voice_utterance_captured",
                                bytes=len(wav_bytes),
                                raw_duration_sec=raw_duration,
                                duration_sec=dur,
                                reason=reason,
                                vad_end_confirmation_ms=round(
                                    vad_end_confirmation_ms, 3
                                ),
                            )
                            # 턴 ID를 먼저 만든다 — 보낸 오디오·받은 오디오·텍스트를
                            # 같은 이름으로 묶기 위한 것이다.
                            turn_id = datetime.now(timezone.utc).strftime(
                                "%Y%m%d_%H%M%S")
                            reply, meta = send_utterance(
                                wav_bytes,
                                dur,
                                turn_id,
                                utterance_end_ns,
                                vad_end_confirmation_ms,
                                preprocess_ms,
                            )
                            # 재생보다 먼저 저장한다 — 재생이 멈춰도 확인할 파일은 남는다.
                            save_turn(turn_id, wav_bytes, reply, meta)
                            if reply and not ORIN_CALLBACK_BASE:
                                play_wav_bytes(reply, turn_id)
                            # 전송·재생이 동기라 그동안 입력이 반드시 밀린다. 버리지 않으면
                            # 스피커로 나간 응답이 다음 시동어로 오검출된다.
                            drain(audio_q)
                            enter_wake("대기 중 — 시동어를 말하세요.")
                            break


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n종료합니다.")
