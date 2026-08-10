"""rest_stop_alert 스모크 테스트.

앱 푸시 + 네이버지도 intent 시점에 Jetson 스피커로 나갈 음성을 서버가 만들어 주는지
확인한다. STT·LLM을 타지 않으므로 첫 청크까지 TTS 시간만 들어야 한다.

흐름: Orin → EC2(방향 확인·휴게소 확정) → Orin이 앱과 이 서버에 동시 전달.

사용: .venv\\Scripts\\python.exe scripts/smoke_test_rest_stop_alert.py
"""
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import websockets  # noqa: E402

URL = "ws://127.0.0.1:8000/ws/voice-stream"
OUT = ROOT / "logs"

# EC2가 실제로 반환하는 전문 (2026-08-05 확인). 이걸 그대로 실어 보내는 것이 권장 형태다.
EC2_RESPONSE = {
    "rank": 1, "name": "망향(부산)휴게소", "category": "REST_AREA",
    "etaMinutes": 11.0, "etaSeconds": 635.0,
    "distanceMeters": 7289.0, "roadDistanceMeters": 7289.0,
    "directionBand": "FORWARD",
    "latitude": 36.854892, "longitude": 127.181208,
    "reasons": ["자동차로 약 11분 거리", "현재 진행 방향과 가까움", "한국도로공사 공식 휴게소"],
}

CASES = [
    ("EC2 응답 전문 그대로 (최상위)", dict(EC2_RESPONSE)),
    ("EC2 응답을 place로 감싸서", {"place": dict(EC2_RESPONSE)}),
    ("etaMinutes 소수 (6.7분)", dict(EC2_RESPONSE, name="죽암(서울)휴게소", etaMinutes=6.7)),
    ("directionBand=BACKWARD (이름 숨김)", dict(EC2_RESPONSE, directionBand="BACKWARD")),
    ("etaSeconds만 있음", {"name": "행담도휴게소", "etaSeconds": 300.0,
                           "directionBand": "FORWARD"}),
    ("구 형식 (eta_min/available)", {"name": "장안휴게소", "eta_min": 7, "available": True}),
]


async def one(ws, label, payload, idx):
    rid = f"rsa-{idx:02d}"
    req = {"type": "rest_stop_alert", "request_id": rid, "utterance_id": rid,
           "generation_id": 0, "audio_version": 0, **payload}
    t0 = asyncio.get_running_loop().time()
    await ws.send(json.dumps(req))

    text, chunks, nbytes, t_first, rs, re_ = None, 0, 0, None, None, None
    audio = bytearray()
    while True:
        msg = await asyncio.wait_for(ws.recv(), timeout=60)
        now = (asyncio.get_running_loop().time() - t0) * 1000
        if isinstance(msg, bytes):
            chunks += 1
            nbytes += len(msg)
            audio += msg
            if t_first is None:
                t_first = now
            continue
        ev = json.loads(msg)
        t = ev.get("type")
        if t == "llm_result":
            text = ev.get("text")
        elif t == "reply_start":
            rs = ev
        elif t == "stt_final" or t == "stt_partial":
            print("   *** stt 이벤트가 오면 안 됩니다 ***")
        elif t == "reply_end":
            re_ = ev
            break
        elif t in ("error", "turn_skipped"):
            print(f"   ERROR: {ev}")
            return

    ids_ok = rs and rs.get("request_id") == rid and rs.get("request_kind") == "rest_stop_alert"
    print(f"[{label}]")
    print(f"   문구        : {text!r}")
    print(f"   첫 청크     : {t_first:.0f}ms   (STT·LLM 없음)")
    print(f"   오디오      : {chunks} chunks / {nbytes:,} bytes / {nbytes / 2 / 32000:.2f}s")
    print(f"   ID 반사     : {'일치' if ids_ok else '*** 불일치 ***'} "
          f"(request_kind={rs.get('request_kind') if rs else None})")
    print(f"   server_timing: {re_.get('server_timing') if re_ else None}")
    if audio:
        import wave
        OUT.mkdir(exist_ok=True)
        p = OUT / f"rest_stop_alert_{idx:02d}.wav"
        with wave.open(str(p), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(32000)
            w.writeframes(bytes(audio))
        print(f"   저장        : {p.name}")
    print()


async def main():
    async with websockets.connect(URL, max_size=None) as ws:
        await ws.send(json.dumps({"type": "session_start",
                                  "reply_audio_modes": ["pcm_stream", "wav_complete"]}))
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
        print(f"rest_stop_alert_supported = {ready.get('rest_stop_alert_supported')} "
              f"(client_messages 포함: {'rest_stop_alert' in ready.get('client_messages', [])})")
        print(f"응답 모드 = {ready.get('selected_reply_audio_mode')}\n")
        for i, (label, payload) in enumerate(CASES, 1):
            await one(ws, label, payload, i)


asyncio.run(main())
