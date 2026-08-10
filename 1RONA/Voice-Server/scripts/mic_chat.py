"""마이크로 직접 말하고 로나 응답을 듣는 테스트 클라이언트 (`/ws/voice-stream`).

기존 `client/mic_client.py` 계열은 **구 라우트 `/ws/voice` 를 씁니다.** 그 라우트는
2026-08-08 에 제거됐으므로(Edge 가 voice-stream 으로 완전히 넘어간 것을 확인) 동작하지
않습니다. 이 스크립트가 대체입니다.

Orin 이 하는 일을 노트북에서 대신합니다.

  - 16kHz mono s16le 20ms 프레임(640B)을 ILV1 헤더와 함께 올린다
  - 에너지 기반 VAD 로 말이 끝나면 `hard_endpoint` 를 보낸다 (Orin 은 자체 VAD 사용)
  - `reply_start` ~ `reply_end` 사이 오디오를 32kHz 로 재생한다

**졸음 상태를 바꿔가며 시험할 수 있는 게 핵심입니다.** 실제로는 Orin 의 트리거 모델이
`drowsiness_context` 를 채우는데, 여기서는 `--state` 로 직접 지정합니다.

사용:
    python scripts/mic_chat.py                    # 평상시 (졸음 0단계)
    python scripts/mic_chat.py --state recovered  # 방금 깬 상태  ← 시연 핵심
    python scripts/mic_chat.py --state drowsy2    # 졸음 2단계, 2차 경고 상황
    python scripts/mic_chat.py --state drowsy3    # 졸음 2단계, 3차(휴식 권고)
    python scripts/mic_chat.py --list-devices     # 마이크 번호 확인
    python scripts/mic_chat.py --device 17        # 마이크 지정

말하면 인식 결과와 로나 응답이 바로 출력됩니다. Ctrl+C 로 종료.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import queue
import struct
import sys
import time
import uuid

import numpy as np
import sounddevice as sd
import websockets

sys.stdout.reconfigure(encoding="utf-8")

IN_RATE, OUT_RATE, FRAME_MS = 16000, 32000, 20
FRAME_SAMPLES = IN_RATE * FRAME_MS // 1000          # 320
FRAME_BYTES = FRAME_SAMPLES * 2                     # 640

#: 말이 끝났다고 볼 침묵 길이. 서버 계약의 hard endpoint 와 같은 600ms.
SILENCE_MS = 600
#: 이보다 조용하면 무음으로 본다 (int16 RMS). 환경에 따라 --threshold 로 조정.
DEFAULT_THRESHOLD = 500
#: 이보다 짧으면 발화로 치지 않는다 (기침·잡음 걸러내기).
MIN_SPEECH_MS = 300

STATES = {
    "idle":      {"schema_version": 2, "drowsiness_level": 0, "recovery_state": "IDLE"},
    "recovered": {"schema_version": 2, "drowsiness_level": 0, "previous_drowsiness_level": 2,
                  "recovery_state": "RECOVERED", "recovery_clear_count": 3},
    "drowsy1":   {"schema_version": 2, "drowsiness_level": 1, "previous_drowsiness_level": 0,
                  "warning_count_in_episode": 1, "management_active": True},
    "drowsy2":   {"schema_version": 2, "drowsiness_level": 2, "previous_drowsiness_level": 2,
                  "warning_count_in_episode": 2, "required_action": "DIRECT_REMINDER",
                  "management_active": True, "event": "DROWSINESS_RECONFIRMED"},
    "drowsy3":   {"schema_version": 2, "drowsiness_level": 2, "previous_drowsiness_level": 2,
                  "warning_count_in_episode": 3, "required_action": "STRONG_REST_RECOMMENDATION",
                  "management_active": True},
}


def ilv1(utt_id: str, seq: int, ts_us: int) -> bytes:
    """ILV1 헤더 60B — session_ready 가 통지하는 !4s16s16sIIQQ 규격."""
    return struct.pack("!4s16s16sIIQQ", b"ILV1", utt_id.encode()[:16].ljust(16, b"\0"),
                       b"\0" * 16, 0, 0, seq, ts_us)


async def run(args) -> int:
    ctx = STATES[args.state]
    mic_q: queue.Queue = queue.Queue()

    def on_mic(indata, frames_n, t, status):
        mic_q.put(bytes(indata))

    url = f"{args.server_url}/ws/voice-stream"
    async with websockets.connect(url, max_size=None) as ws:
        await ws.send(json.dumps({"type": "session_start",
                                  "session_id": args.session,
                                  "reply_audio_modes": ["wav_complete"]}))
        while True:
            m = json.loads(await ws.recv())
            if m.get("type") == "session_ready":
                break

        print(f"세션 {args.session} | 상태 {args.state} → {json.dumps(ctx, ensure_ascii=False)}")
        print(f"마이크 열림 — 말하면 됩니다. 침묵 {SILENCE_MS}ms 면 전송. Ctrl+C 종료.\n")

        stream = sd.RawInputStream(samplerate=IN_RATE, blocksize=FRAME_SAMPLES,
                                   dtype="int16", channels=1, callback=on_mic,
                                   device=args.device)
        stream.start()

        speaking, seq, utt = False, 0, ""
        silence_frames = 0
        speech_frames = 0
        need = SILENCE_MS // FRAME_MS

        try:
            while True:
                try:
                    frame = mic_q.get(timeout=0.1)
                except queue.Empty:
                    await asyncio.sleep(0)
                    continue

                rms = float(np.sqrt(np.mean(
                    np.frombuffer(frame, dtype=np.int16).astype(np.float32) ** 2)))
                loud = rms >= args.threshold

                if not speaking:
                    if not loud:
                        continue
                    speaking, seq, speech_frames, silence_frames = True, 0, 0, 0
                    utt = f"u-{uuid.uuid4().hex[:8]}"
                    await ws.send(json.dumps({"type": "utterance_started",
                                              "utterance_id": utt,
                                              "drowsiness_context": ctx}))
                    print("  🎙 듣는 중…", end="", flush=True)

                await ws.send(ilv1(utt, seq, seq * FRAME_MS * 1000) + frame)
                seq += 1
                speech_frames += 1
                silence_frames = 0 if loud else silence_frames + 1

                if silence_frames < need:
                    continue

                # 말이 끝났다 — 너무 짧으면 잡음으로 보고 버린다.
                speaking = False
                if speech_frames * FRAME_MS < MIN_SPEECH_MS + SILENCE_MS:
                    print("\r  (짧은 소리 무시)          ")
                    await ws.send(json.dumps({"type": "hard_endpoint",
                                              "utterance_id": utt,
                                              "commit_sequence": seq - 1}))
                    continue

                t0 = time.perf_counter()
                await ws.send(json.dumps({"type": "hard_endpoint",
                                          "utterance_id": utt,
                                          "commit_sequence": seq - 1}))
                print("\r  ⏳ 처리 중…            ", end="", flush=True)

                pcm, stt, llm, t_first = bytearray(), None, None, None
                while True:
                    raw = await asyncio.wait_for(ws.recv(), timeout=90)
                    if isinstance(raw, bytes):
                        if t_first is None:
                            t_first = time.perf_counter()
                        pcm += raw
                        continue
                    m = json.loads(raw)
                    t = m.get("type")
                    if t == "stt_final":
                        stt = m.get("text")
                    elif t == "llm_result":
                        llm = m.get("text") or m.get("response_text")
                    elif t == "reply_end":
                        break
                    elif t == "turn_skipped":
                        stt = stt or ""
                        break
                    elif t == "error":
                        print(f"\r  오류: {m}")
                        break

                ms = (t_first - t0) * 1000 if t_first else None
                print(f"\r  아빠 : {stt or '(인식 실패)'}                    ")
                if llm:
                    print(f"  로나 : {llm}" + (f"   [{ms:.0f}ms]" if ms else ""))
                if pcm:
                    a = np.frombuffer(bytes(pcm), dtype=np.int16)
                    # wav_complete 는 WAV 헤더가 붙어 오므로 44B 를 건너뛴다.
                    if bytes(pcm[:4]) == b"RIFF":
                        a = np.frombuffer(bytes(pcm)[44:], dtype=np.int16)
                    sd.play(a, OUT_RATE)
                    sd.wait()
                print()
        except KeyboardInterrupt:
            print("\n종료합니다.")
        finally:
            stream.stop(); stream.close()
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="마이크로 로나와 대화 (voice-stream)")
    ap.add_argument("--server-url", default="ws://127.0.0.1:8000")
    ap.add_argument("--state", default="idle", choices=sorted(STATES),
                    help="졸음 상태 (Orin 트리거 모델 대신 직접 지정)")
    ap.add_argument("--device", type=int, default=None, help="입력 장치 번호")
    ap.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD,
                    help=f"무음 판정 RMS 임계 (기본 {DEFAULT_THRESHOLD})")
    ap.add_argument("--session", default=None, help="세션 ID (아재개그 2턴은 같은 세션이라야 함)")
    ap.add_argument("--list-devices", action="store_true")
    args = ap.parse_args()

    if args.list_devices:
        for i, d in enumerate(sd.query_devices()):
            if d["max_input_channels"] > 0:
                print(f"  [{i}] {d['name']}")
        return 0
    args.session = args.session or f"mic-{uuid.uuid4().hex[:8]}"
    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
