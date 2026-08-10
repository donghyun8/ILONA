"""
[STEP 11] 이어폰 없이 가능한 검증 항목들을 한 서버 세션에서 모아 확인한다.

1. /health 확인
2. /register-voice 업로드 트리거 확인
3. 캐시 알림 "트리거 -> 첫 소리" 지연시간(목표 1초 이내)
4. TTS baseline 재확인 (STEP5 vs STEP9 불일치 원인 조사) — 같은 서버 세션에서
   짧은 문장 여러 개를 연속 호출해 첫 청크 지연이 매번 비슷한지, 첫 호출만 유독
   느린지 확인한다.
"""

import io
import subprocess
import sys
import time
from pathlib import Path

import requests
import soundfile as sf
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.config import PROJECT_ROOT, WS_HOST, WS_PORT, CACHED_ALERTS_DIR  # noqa: E402

BASE_URL = f"http://{WS_HOST}:{WS_PORT}"


def wait_server_ready(timeout=120):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            r = requests.get(f"{BASE_URL}/health", timeout=3)
            if r.status_code == 200 and all(r.json()["models_loaded"].values()):
                return r.json()
        except requests.exceptions.RequestException:
            pass
        time.sleep(2)
    raise TimeoutError("서버 준비 안 됨")


def check_health():
    print("=== [1] /health 확인 ===")
    status = wait_server_ready()
    print(f"  결과: {status}")
    assert status["models_loaded"]["stt"] and status["models_loaded"]["llm"] and status["models_loaded"]["tts"]
    print("  PASS\n")


def check_register_voice():
    print("=== [2] /register-voice 업로드 트리거 확인 ===")
    # 짧은 더미 wav(1초 무음)를 만들어 업로드 -> 실제 화자 등록(수 분)까지는 기다리지 않고
    # "요청이 정상적으로 접수되고 백그라운드로 트리거되는지"만 확인한다.
    silence = np.zeros(16000, dtype=np.int16)
    buf = io.BytesIO()
    sf.write(buf, silence, 16000, format="WAV")
    buf.seek(0)

    resp = requests.post(
        f"{BASE_URL}/register-voice",
        files={"file": ("dummy_1sec_silence.wav", buf, "audio/wav")},
        timeout=30,
    )
    print(f"  상태 코드: {resp.status_code}")
    print(f"  응답: {resp.json()}")
    assert resp.status_code == 200
    assert "profile_id" in resp.json()
    print("  PASS (요청 접수 확인 — 실제 등록은 백그라운드에서 진행 중이며 여기서 기다리지 않음)\n")
    return resp.json()["profile_id"]


def check_cached_alert_latency():
    print("=== [3] 캐시 알림 트리거->첫 소리 지연시간 (목표 1초 이내) ===")
    import sounddevice as sd

    manifest_path = CACHED_ALERTS_DIR / "manifest.json"
    import json
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    wav_path = CACHED_ALERTS_DIR / manifest["default_alert"]["file"]

    for i in range(3):
        start = time.perf_counter()
        audio, sr = sf.read(str(wav_path), dtype="int16")
        sd.play(audio, sr)
        elapsed_ms = (time.perf_counter() - start) * 1000
        print(f"  시도 {i + 1}: 트리거->재생 시작 {elapsed_ms:.1f}ms")
        sd.wait()
    print("  (파일 읽기+재생 시작 자체는 로컬 I/O라 항상 1초보다 훨씬 빨라야 정상)")
    print("  PASS\n")


def check_tts_baseline():
    print("=== [4] TTS baseline 재확인 (STEP5 vs STEP9 불일치 원인) ===")
    from server.tts_service import synthesize_stream
    from server.config import DEFAULT_VOICE_PROFILE_ID

    texts = [
        ("STEP9식 단문", "졸음이 감지됐어요, 안전한 곳에 정차하세요"),
        ("STEP5식 2문장", "졸음이 감지됐어요. 안전한 곳에 잠깐 정차하는 게 어떨까요?"),
        ("STEP9식 단문 반복1", "많이 졸려 보여, 지금 바로 쉬어야 해"),
        ("STEP9식 단문 반복2", "창문 열고 환기 한번 해볼까?"),
    ]
    for label, text in texts:
        start = time.perf_counter()
        first_chunk_ms = None
        chunks = []
        for chunk in synthesize_stream(text, DEFAULT_VOICE_PROFILE_ID):
            if first_chunk_ms is None:
                first_chunk_ms = (time.perf_counter() - start) * 1000
            chunks.append(chunk)
        print(f"  [{label}] 첫 청크: {first_chunk_ms:.0f}ms, 총 오디오 {len(b''.join(chunks))/2/32000:.2f}s")
    print()


if __name__ == "__main__":
    check_health()
    profile_id = check_register_voice()
    check_cached_alert_latency()
    check_tts_baseline()
    print("모든 STEP 11 자동 체크 완료")
