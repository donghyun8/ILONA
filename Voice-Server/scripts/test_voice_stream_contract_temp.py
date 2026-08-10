"""
/ws/voice-stream 계약 검증 스크립트 (임시 검증용).

업무 전달 문서의 완료 기준을 항목별로 실제 서버에 대고 확인한다.

  1. /ws/voice-stream 연결 → session_ready 수신
  2. 발화 중 PCM 수신하면서 hard endpoint 이전에 partial STT가 시작됨
  3. 100~600ms 사이 재발화 시 같은 발화로 이어지고 이전 speculative 결과가 폐기됨
  4. hard endpoint에서만 final transcript와 LLM·TTS 응답이 확정됨
  5. 유효 발화가 없으면 STT·LLM·TTS가 실행되지 않음
  6. context가 LLM 답변과 TTS 어조까지 전달됨
  7. sequence 무결성 (누락·중복·역순 검증)

사용:
    python scripts/test_voice_stream_contract_temp.py --server-url ws://127.0.0.1:8000
    python scripts/test_voice_stream_contract_temp.py --wav ../stt음성파일.wav --only 1,2,4
    python scripts/test_voice_stream_contract_temp.py --bench 30      # REST/Streaming 30회 비교
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import statistics
import struct
import sys
import time
import uuid
import wave
from pathlib import Path
from typing import Optional

import numpy as np
import soundfile as sf
import websockets

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# ILV1 — 엣지(Orin)와 합의된 정식 프레임 규격 (60 bytes, network byte order)
ILV1_HEADER = struct.Struct("!4s16s16sIIQQ")
ILV1_MAGIC = b"ILV1"
# ILPC — 구버전 하위 호환 (16 bytes, little-endian)
FRAME_HEADER = struct.Struct("<4sIQ")
FRAME_MAGIC = b"ILPC"

# --frame-format으로 바꾼다. 기본은 ILV1.
FRAME_FORMAT = "ILV1"
# ILV1 헤더에 들어갈 UUID. 테스트 utterance_id는 UUID 형식이 아니라 uuid5로 만든다.
_SESSION_UUID = uuid.uuid5(uuid.NAMESPACE_OID, "contract-test-session")
_CURRENT_UTTERANCE_UUID = uuid.uuid5(uuid.NAMESPACE_OID, "contract-test-utterance")
_CURRENT_GENERATION_ID = 0
_CURRENT_AUDIO_VERSION = 0

SAMPLE_RATE = 16000
FRAME_MS = 20
FRAME_SAMPLES = SAMPLE_RATE * FRAME_MS // 1000  # 320
FRAME_BYTES = FRAME_SAMPLES * 2  # 640

SAMPLE_CONTEXT = {
    "schema_version": 1,
    "drowsiness_level": 2,
    "previous_drowsiness_level": 1,
    "warning_count_in_episode": 2,
    "conversation_mode": "drowsiness_followup",
    "response_goal": "recommend_rest",
}


# --------------------------------------------------------------------------- 유틸
def _color(ok: bool) -> str:
    return "PASS" if ok else "FAIL"


class Result:
    def __init__(self) -> None:
        self.rows: list = []

    def add(self, name: str, ok: bool, detail: str = "") -> None:
        self.rows.append((name, ok, detail))
        print(f"  [{_color(ok)}] {name}" + (f" — {detail}" if detail else ""))

    @property
    def all_ok(self) -> bool:
        return all(ok for _, ok, _ in self.rows)


def load_pcm_frames(wav_path: Optional[Path], seconds: float, offset: float = 0.0) -> list:
    """WAV(또는 합성 신호)를 16kHz mono int16으로 만들어 20ms 프레임 리스트로 자른다."""
    if wav_path is not None:
        audio, sr = sf.read(str(wav_path), dtype="float32")
        if audio.ndim > 1:
            audio = audio.mean(axis=1)
        if sr != SAMPLE_RATE:
            from scipy.signal import resample_poly
            from math import gcd

            g = gcd(sr, SAMPLE_RATE)
            audio = resample_poly(audio, SAMPLE_RATE // g, sr // g)
        start = int(SAMPLE_RATE * offset)
        audio = audio[start : start + int(SAMPLE_RATE * seconds)]
    else:
        # WAV가 없으면 무음을 쓴다 — 프로토콜 검증은 되지만 STT 결과는 빈 문자열이 된다.
        audio = np.zeros(int(SAMPLE_RATE * seconds), dtype=np.float32)

    pcm = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
    n = len(pcm) // FRAME_BYTES
    return [pcm[i * FRAME_BYTES : (i + 1) * FRAME_BYTES] for i in range(n)]


def set_frame_identity(utterance_id: str, generation_id: int = 0, audio_version: int = 0) -> None:
    """이후 make_frame()이 ILV1 헤더에 실을 식별자를 지정한다."""
    global _CURRENT_UTTERANCE_UUID, _CURRENT_GENERATION_ID, _CURRENT_AUDIO_VERSION
    _CURRENT_UTTERANCE_UUID = uuid.uuid5(uuid.NAMESPACE_OID, utterance_id)
    _CURRENT_GENERATION_ID = generation_id
    _CURRENT_AUDIO_VERSION = audio_version


def make_frame(sequence: int, payload: bytes) -> bytes:
    """FRAME_FORMAT에 맞는 바이너리 PCM 프레임을 만든다."""
    if FRAME_FORMAT == "ILV1":
        return ILV1_HEADER.pack(
            ILV1_MAGIC,
            _SESSION_UUID.bytes,
            _CURRENT_UTTERANCE_UUID.bytes,
            _CURRENT_GENERATION_ID,
            _CURRENT_AUDIO_VERSION,
            sequence,
            time.monotonic_ns(),
        ) + payload
    if FRAME_FORMAT == "ILPC":
        return FRAME_HEADER.pack(FRAME_MAGIC, sequence, time.time_ns() // 1000) + payload
    return payload  # raw: 헤더 없음


def silence_frames(count: int) -> list:
    return [b"\x00" * FRAME_BYTES] * count


class Collector:
    """수신 이벤트를 종류별로 모아둔다."""

    def __init__(self) -> None:
        self.events: list = []
        self.binaries: list = []
        self.binary_times: list = []
        self.timeline: list = []

    def add_event(self, msg: dict) -> None:
        self.events.append(msg)
        self.timeline.append((time.perf_counter(), msg.get("type")))

    def add_binary(self, data: bytes) -> None:
        self.binaries.append(data)
        self.binary_times.append(time.perf_counter())

    def event_time(self, type_: str) -> Optional[float]:
        for ts, t in self.timeline:
            if t == type_:
                return ts
        return None

    def of(self, type_: str) -> list:
        return [e for e in self.events if e.get("type") == type_]

    def first(self, type_: str) -> Optional[dict]:
        got = self.of(type_)
        return got[0] if got else None


async def recv_until(ws, collector: Collector, stop_types: set, timeout: float) -> Optional[str]:
    """stop_types 중 하나가 올 때까지 수신한다. 받은 type을 반환(타임아웃이면 None)."""
    deadline = time.perf_counter() + timeout
    while True:
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            return None
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
        except asyncio.TimeoutError:
            return None
        if isinstance(raw, bytes):
            collector.add_binary(raw)
            continue
        msg = json.loads(raw)
        collector.add_event(msg)
        if msg.get("type") in stop_types:
            return msg["type"]


async def drain(ws, collector: Collector, seconds: float) -> None:
    """seconds 동안 들어오는 이벤트만 흡수한다."""
    deadline = time.perf_counter() + seconds
    while True:
        remaining = deadline - time.perf_counter()
        if remaining <= 0:
            return
        try:
            raw = await asyncio.wait_for(ws.recv(), timeout=remaining)
        except asyncio.TimeoutError:
            return
        if isinstance(raw, bytes):
            collector.add_binary(raw)
        else:
            collector.add_event(json.loads(raw))


async def send_frames(ws, frames: list, start_seq: int, *, realtime: bool) -> int:
    """프레임을 순서대로 보낸다. realtime이면 실제 20ms 간격으로 흘려보낸다."""
    seq = start_seq
    for payload in frames:
        await ws.send(make_frame(seq, payload))
        seq += 1
        if realtime:
            await asyncio.sleep(FRAME_MS / 1000)
    return seq


# --------------------------------------------------------------------------- 테스트
async def test_session_ready(url: str, res: Result) -> Optional[dict]:
    """완료 기준 1: 연결되고 session_ready를 반환한다."""
    print("\n[1] session_ready")
    async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "session_start", "session_id": "contract-test"}))
        c = Collector()
        got = await recv_until(ws, c, {"session_ready"}, timeout=10)
        ready = c.first("session_ready")
        res.add("session_ready 수신", got == "session_ready")
        if ready is None:
            return None
        res.add("frame 규격 20ms/320샘플/640바이트",
                (ready["frame_ms"], ready["frame_samples"], ready["frame_bytes"]) == (20, 320, 640),
                f"{ready['frame_ms']}ms/{ready['frame_samples']}/{ready['frame_bytes']}")
        res.add("partial STT 활성", ready["partial_stt"]["enabled"] is True,
                f"interval={ready['partial_stt']['interval_ms']}ms, mode={ready['partial_stt']['mode']}")
        res.add("protocol_version 통지", "protocol_version" in ready,
                f"v{ready.get('protocol_version')}")

        formats = {f["magic"]: f for f in ready.get("frame_formats", [])}
        ilv1 = formats.get("ILV1")
        res.add("session_ready가 ILV1 지원을 명시", ilv1 is not None,
                f"magic={list(formats)}")
        if ilv1:
            res.add("ILV1 규격 일치 (60B, !4s16s16sIIQQ)",
                    ilv1["size"] == 60 and ilv1["layout"] == "!4s16s16sIIQQ",
                    f"{ilv1['size']}B, {ilv1['layout']}, preferred={ilv1.get('preferred')}")
        res.add("ILPC 하위 호환 유지", "ILPC" in formats,
                f"deprecated={formats.get('ILPC', {}).get('deprecated')}")
        res.add("commit_sequence 지원 명시", ready.get("commit_sequence_supported") is True)
        return ready


async def test_full_turn(url: str, frames: list, res: Result, *, use_context: bool) -> dict:
    """완료 기준 2·4·6: partial이 hard endpoint 이전에 시작되고, 확정은 hard에서만.
    context를 실어 보낸 경우 LLM·TTS까지 전달되는지 확인."""
    label = "context 포함" if use_context else "context 없음"
    print(f"\n[2/4/6] 정상 턴 ({label}, {len(frames)}프레임 = {len(frames) * FRAME_MS}ms)")

    c = Collector()
    async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "session_start", "session_id": "contract-test"}))
        await recv_until(ws, c, {"session_ready"}, timeout=10)

        started = {
            "type": "utterance_started",
            "utterance_id": f"utt-full-{'ctx' if use_context else 'noctx'}",
            "generation_id": 1,
            "audio_version": 0,
        }
        if use_context:
            started["context"] = SAMPLE_CONTEXT
        set_frame_identity(started["utterance_id"], 1, 0)
        await ws.send(json.dumps(started))
        await recv_until(ws, c, {"utterance_accepted"}, timeout=5)

        # 실제 발화처럼 20ms 간격으로 흘려보낸다 — 이래야 발화 중 partial이 의미가 있다.
        send_task = asyncio.create_task(send_frames(ws, frames, 0, realtime=True))
        drain_task = asyncio.create_task(drain(ws, c, len(frames) * FRAME_MS / 1000 + 0.2))
        last_seq = await send_task
        await drain_task

        partials_before_hard = len(c.of("stt_partial"))
        finals_before_hard = len(c.of("stt_final"))
        replies_before_hard = len(c.of("reply_start"))

        last_pcm_at = time.perf_counter()
        commit_seq = last_seq - 1  # 마지막으로 보낸 프레임의 sequence
        await ws.send(json.dumps({
            "type": "soft_endpoint", "utterance_id": started["utterance_id"],
            "commit_sequence": commit_seq,
        }))
        await asyncio.sleep(0.5)  # 문서의 "추가 500ms 재발화 확인" 구간
        await ws.send(json.dumps({
            "type": "hard_endpoint", "utterance_id": started["utterance_id"],
            "commit_sequence": commit_seq,
        }))
        hard_at = time.perf_counter()

        got = await recv_until(ws, c, {"stt_final", "error"}, timeout=120)
        stt_final_at = time.perf_counter()
        if got != "stt_final":
            res.add("stt_final 수신", False, str(c.first("error")))
            return {}

        got = await recv_until(ws, c, {"reply_end", "turn_skipped", "error"}, timeout=180)
        first_wav_at = time.perf_counter() if got == "reply_end" else None

    final = c.first("stt_final")
    accepted = c.first("utterance_accepted")

    res.add("hard endpoint 이전에 partial STT 시작", partials_before_hard > 0,
            f"{partials_before_hard}회")
    res.add("hard endpoint 이전에 final/응답 없음",
            finals_before_hard == 0 and replies_before_hard == 0,
            f"final={finals_before_hard}, reply={replies_before_hard}")
    res.add("stt_final 수신", final is not None, repr(final.get("text") if final else None))
    res.add("프레임 전부 수신", final is not None and final.get("frames") == len(frames),
            f"서버={final.get('frames') if final else '?'} / 보냄={len(frames)}")

    if use_context:
        res.add("context 수신 확인", bool(accepted and accepted.get("context_accepted")),
                f"context_accepted={accepted.get('context_accepted') if accepted else None}")

    if got == "reply_end":
        reply_start = c.first("reply_start")
        reply_end = c.first("reply_end")
        wav = c.binaries[-1] if c.binaries else b""
        res.add("reply_start → WAV → reply_end", True,
                f"{reply_end['total_bytes']} bytes, llm='{reply_end.get('llm_text', '')}'")
        res.add("응답 WAV 유효", wav[:4] == b"RIFF" and len(wav) == reply_start["total_bytes"],
                f"{len(wav)} bytes, RIFF={wav[:4] == b'RIFF'}")
    elif got == "turn_skipped":
        skipped = c.first("turn_skipped")
        res.add("응답 생성", False, f"turn_skipped: {skipped.get('reason')} "
                                  f"(무음 입력이면 정상 — --wav로 실제 발화를 주세요)")
    else:
        res.add("응답 생성", False, f"got={got}, error={c.first('error')}")

    first_wav_at = c.binary_times[0] if c.binary_times else None
    return {
        "last_seq": last_seq,
        "frame_format": final.get("frame_format") if final else None,
        "commit_sequence": final.get("commit_sequence") if final else None,
        "audio_sec": final.get("audio_sec") if final else None,
        "received_audio_sec": final.get("received_audio_sec") if final else None,
        "hard_to_final_ms": (stt_final_at - hard_at) * 1000,
        "last_pcm_to_final_ms": (stt_final_at - last_pcm_at) * 1000,
        "last_pcm_to_first_wav_ms": (first_wav_at - last_pcm_at) * 1000 if first_wav_at else None,
        "hard_to_first_wav_ms": (first_wav_at - hard_at) * 1000 if first_wav_at else None,
        "partial_count": final.get("partial_count") if final else 0,
        "llm_text": (c.first("reply_end") or {}).get("llm_text", ""),
    }


async def test_soft_cancel(url: str, frames: list, res: Result) -> None:
    """완료 기준 3: 100~600ms 사이 재발화 시 같은 발화로 이어지고 speculative 결과 폐기."""
    print("\n[3] soft endpoint 취소(재발화)")
    half = max(1, len(frames) // 2)
    c = Collector()
    uid = "utt-soft-cancel"

    async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "session_start", "session_id": "contract-test"}))
        await recv_until(ws, c, {"session_ready"}, timeout=10)
        await ws.send(json.dumps({
            "type": "utterance_started", "utterance_id": uid,
            "generation_id": 2, "audio_version": 0, "context": SAMPLE_CONTEXT,
        }))
        await recv_until(ws, c, {"utterance_accepted"}, timeout=5)

        # 전반부 → soft endpoint → 재발화 → 후반부 → hard endpoint
        seq = await send_frames(ws, frames[:half], 0, realtime=True)
        await ws.send(json.dumps({"type": "soft_endpoint", "utterance_id": uid}))
        await recv_until(ws, c, {"soft_endpoint_ack"}, timeout=10)

        # soft 시점의 안정화 partial이 실제로 나올 때까지 기다린다 — 그래야 재발화 시
        # "폐기되는 speculative 결과"가 빈 문자열이 아니라 실제 텍스트임을 확인할 수 있다.
        # (실제 엣지는 100~600ms 창 안에서 취소를 보내므로, 이 대기는 검증용 여유다.)
        before = len(c.of("stt_partial"))
        deadline = time.perf_counter() + 5
        while len(c.of("stt_partial")) == before and time.perf_counter() < deadline:
            await drain(ws, c, 0.2)
        speculative = c.of("stt_partial")[-1]["text"] if c.of("stt_partial") else ""

        await ws.send(json.dumps({"type": "soft_endpoint_cancelled", "utterance_id": uid}))
        await recv_until(ws, c, {"soft_endpoint_cancelled_ack"}, timeout=10)

        seq = await send_frames(ws, frames[half:], seq, realtime=True)
        await ws.send(json.dumps({"type": "hard_endpoint", "utterance_id": uid}))
        got = await recv_until(ws, c, {"stt_final", "error"}, timeout=120)
        if got == "stt_final":
            await recv_until(ws, c, {"reply_end", "turn_skipped", "error"}, timeout=180)

    ack = c.first("soft_endpoint_cancelled_ack")
    final = c.first("stt_final")
    finals_all = c.of("stt_final")

    res.add("soft_endpoint_ack 수신", c.first("soft_endpoint_ack") is not None)
    res.add("soft_endpoint_cancelled_ack 수신", ack is not None)
    res.add("같은 utterance_id로 이어짐",
            final is not None and final.get("utterance_id") == uid, uid)
    res.add("soft 시점에 확정되지 않음 (final은 hard 이후 1회뿐)", len(finals_all) == 1,
            f"final {len(finals_all)}회")
    discarded = ack.get("discarded_partial_text") if ack else None
    res.add("이전 speculative partial 폐기됨",
            ack is not None and "discarded_partial_text" in ack and bool(speculative)
            and discarded == speculative,
            f"soft 시점 partial='{speculative}' → 폐기='{discarded}'")
    res.add("전체 프레임 반영", final is not None and final.get("frames") == len(frames),
            f"서버={final.get('frames') if final else '?'} / 보냄={len(frames)}")


async def test_no_speech(url: str, res: Result) -> None:
    """완료 기준 5: 유효 발화가 없으면 LLM·TTS가 실행되지 않는다."""
    print("\n[5] 무음 발화 → LLM·TTS 미실행")
    c = Collector()
    frames = silence_frames(50)  # 1초 무음
    async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "session_start", "session_id": "contract-test"}))
        await recv_until(ws, c, {"session_ready"}, timeout=10)
        await ws.send(json.dumps({
            "type": "utterance_started", "utterance_id": "utt-silence",
            "generation_id": 3, "audio_version": 0,
        }))
        await recv_until(ws, c, {"utterance_accepted"}, timeout=5)
        await send_frames(ws, frames, 0, realtime=False)
        await ws.send(json.dumps({"type": "hard_endpoint", "utterance_id": "utt-silence"}))
        got = await recv_until(ws, c, {"turn_skipped", "reply_end", "error"}, timeout=120)

    final = c.first("stt_final")
    skipped = c.first("turn_skipped")
    text = (final or {}).get("text", "")

    if text.strip():
        res.add("무음 → LLM·TTS 미실행", False,
                f"STT가 무음에서 텍스트를 냄: {text!r} (환경 문제 — 판정 보류)")
        return
    res.add("무음 → turn_skipped", got == "turn_skipped" and skipped is not None,
            f"reason={skipped.get('reason') if skipped else got}")
    res.add("무음 → llm_result 없음", len(c.of("llm_result")) == 0)
    res.add("무음 → reply_start 없음", len(c.of("reply_start")) == 0)


async def test_sequence_integrity(url: str, res: Result) -> None:
    """완료 기준 7: sequence 누락·중복·역순을 서버가 감지하고 턴을 죽이지 않는다."""
    print("\n[7] sequence 무결성")
    c = Collector()
    payload = b"\x00" * FRAME_BYTES
    async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "session_start", "session_id": "contract-test"}))
        await recv_until(ws, c, {"session_ready"}, timeout=10)
        await ws.send(json.dumps({
            "type": "utterance_started", "utterance_id": "utt-seq",
            "generation_id": 4, "audio_version": 0,
        }))
        await recv_until(ws, c, {"utterance_accepted"}, timeout=5)

        # 0..9 정상 → 12(10,11 누락) → 5(역순) → 13 정상. 실제 반영은 12프레임.
        for s in range(10):
            await ws.send(make_frame(s, payload))
        await ws.send(make_frame(12, payload))
        await ws.send(make_frame(5, payload))
        await ws.send(make_frame(13, payload))

        await ws.send(json.dumps({"type": "hard_endpoint", "utterance_id": "utt-seq"}))
        await recv_until(ws, c, {"turn_skipped", "reply_end", "error", "stt_final"}, timeout=120)

    final = c.first("stt_final")
    res.add("누락·역순이 있어도 턴이 죽지 않음", final is not None)
    # 정상 10 + seq12 + seq13 = 12프레임 반영, 역순(5)은 버려짐
    res.add("역순 프레임 폐기 (10+1+1=12프레임 반영)",
            final is not None and final.get("frames") == 12,
            f"서버 집계={final.get('frames') if final else '?'}프레임")
    res.add("연결 유지 (error 없음)", len(c.of("error")) == 0,
            str(c.first("error")) if c.of("error") else "")


async def test_trimmed_commit(url: str, frames: list, res: Result) -> None:
    """Orin이 뒤쪽 무음을 잘라낸 commit_sequence를 보내는 경우.

    commit 이후에도 버퍼가 남아 있다는 이유로 오류를 내면 안 되고, commit까지만
    인식해야 한다."""
    print("\n[9] trimmed commit_sequence")
    trim = 25  # 마지막 25프레임(=500ms)을 잘라낸 commit
    commit_seq = len(frames) - 1 - trim
    uid = "utt-trimmed-commit"
    c = Collector()

    async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "session_start", "session_id": "contract-test"}))
        await recv_until(ws, c, {"session_ready"}, timeout=10)
        set_frame_identity(uid, 9, 0)
        await ws.send(json.dumps({
            "type": "utterance_started", "utterance_id": uid,
            "generation_id": 9, "audio_version": 0,
        }))
        await recv_until(ws, c, {"utterance_accepted"}, timeout=5)
        await send_frames(ws, frames, 0, realtime=False)
        await ws.send(json.dumps({
            "type": "hard_endpoint", "utterance_id": uid, "commit_sequence": commit_seq,
        }))
        got = await recv_until(ws, c, {"stt_final", "error"}, timeout=120)
        if got == "stt_final":
            await recv_until(ws, c, {"reply_end", "turn_skipped", "error"}, timeout=180)

    final = c.first("stt_final")
    expected_sec = round((commit_seq + 1) * FRAME_MS / 1000, 3)
    res.add("trimmed commit에서 오류 없음", len(c.of("error")) == 0,
            str(c.first("error")) if c.of("error") else "")
    res.add("stt_final 수신", final is not None)
    res.add("commit_sequence까지만 인식",
            final is not None and abs(final.get("audio_sec", 0) - expected_sec) < 0.001,
            f"인식 {final.get('audio_sec') if final else '?'}s "
            f"(기대 {expected_sec}s) / 수신 {final.get('received_audio_sec') if final else '?'}s")
    res.add("commit 이후 버퍼는 버려짐",
            final is not None and final.get("received_audio_sec", 0) > final.get("audio_sec", 0),
            f"{final.get('received_audio_sec') if final else '?'}s 수신 → "
            f"{final.get('audio_sec') if final else '?'}s 인식")


async def test_ilpc_compat(url: str, frames: list, res: Result) -> None:
    """ILPC(구버전 헤더) 하위 호환 확인."""
    global FRAME_FORMAT
    print("\n[10] ILPC 하위 호환")
    saved, FRAME_FORMAT = FRAME_FORMAT, "ILPC"
    uid = "utt-ilpc-compat"
    c = Collector()
    try:
        async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
            await ws.send(json.dumps({"type": "session_start", "session_id": "contract-test"}))
            await recv_until(ws, c, {"session_ready"}, timeout=10)
            await ws.send(json.dumps({
                "type": "utterance_started", "utterance_id": uid,
                "generation_id": 10, "audio_version": 0,
            }))
            await recv_until(ws, c, {"utterance_accepted"}, timeout=5)
            await send_frames(ws, frames, 0, realtime=False)
            await ws.send(json.dumps({"type": "hard_endpoint", "utterance_id": uid}))
            got = await recv_until(ws, c, {"stt_final", "error"}, timeout=120)
            if got == "stt_final":
                await recv_until(ws, c, {"reply_end", "turn_skipped", "error"}, timeout=180)
    finally:
        FRAME_FORMAT = saved

    final = c.first("stt_final")
    res.add("ILPC 프레임도 처리됨", final is not None,
            f"frame_format={final.get('frame_format') if final else '?'}, "
            f"frames={final.get('frames') if final else '?'}")
    res.add("서버가 ILPC로 인식", final is not None and final.get("frame_format") == "ILPC")


async def test_generation_churn(url: str, frames: list, res: Result, cycles: int = 5) -> dict:
    """실제 Orin 재현: 같은 발화에서 soft → soft_cancelled(generation/version 증가)를
    여러 번 반복한 뒤 hard endpoint.

    확인 항목:
      - stt_final~reply_end가 전부 **최신** generation/audio_version으로 나온다
      - 이전 generation의 partial/final/reply가 전송되지 않는다
      - 취소된 speculative STT가 쌓여 final을 지연시키지 않는다
    """
    print(f"\n[11] generation/version 갱신 + speculative 누적 ({cycles}회 soft 취소)")
    uid = "utt-gen-churn"
    chunk = max(1, len(frames) // (cycles + 1))
    c = Collector()
    generation, version = 1, 0

    async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "session_start", "session_id": "contract-test"}))
        await recv_until(ws, c, {"session_ready"}, timeout=10)
        set_frame_identity(uid, generation, version)
        await ws.send(json.dumps({
            "type": "utterance_started", "utterance_id": uid,
            "generation_id": generation, "audio_version": version,
            "context": SAMPLE_CONTEXT,
        }))
        await recv_until(ws, c, {"utterance_accepted"}, timeout=5)

        seq = 0
        for i in range(cycles):
            seq = await send_frames(ws, frames[i * chunk : (i + 1) * chunk], seq, realtime=True)
            await ws.send(json.dumps({
                "type": "soft_endpoint", "utterance_id": uid,
                "generation_id": generation, "audio_version": version,
                "commit_sequence": seq - 1,
            }))
            await recv_until(ws, c, {"soft_endpoint_ack"}, timeout=15)
            await asyncio.sleep(0.3)  # 100~600ms 창 안에서 재발화
            generation += 1
            version += 1
            set_frame_identity(uid, generation, version)
            await ws.send(json.dumps({
                "type": "soft_endpoint_cancelled", "utterance_id": uid,
                "generation_id": generation, "audio_version": version,
            }))
            await recv_until(ws, c, {"soft_endpoint_cancelled_ack"}, timeout=15)

        seq = await send_frames(ws, frames[cycles * chunk :], seq, realtime=True)
        last_pcm_at = time.perf_counter()
        await ws.send(json.dumps({
            "type": "hard_endpoint", "utterance_id": uid,
            "generation_id": generation, "audio_version": version,
            "commit_sequence": seq - 1,
        }))
        hard_at = time.perf_counter()
        got = await recv_until(ws, c, {"stt_final", "error"}, timeout=180)
        stt_final_at = time.perf_counter()
        if got != "stt_final":
            res.add("stt_final 수신", False, str(c.first("error")))
            return {}
        await recv_until(ws, c, {"reply_end", "turn_skipped", "error"}, timeout=240)

    first_wav_at = c.binary_times[0] if c.binary_times else None
    final = c.first("stt_final")

    # 최신 값이 실려야 하는 이벤트들
    tracked = ["soft_endpoint_ack", "soft_endpoint_cancelled_ack", "stt_partial",
               "stt_final", "llm_result", "reply_start", "reply_end"]
    latest = {"generation_id": generation, "audio_version": version}

    res.add(f"엣지 최신값 generation={generation}/audio_version={version} 도달",
            final is not None
            and final.get("generation_id") == generation
            and final.get("audio_version") == version,
            f"stt_final: generation={final.get('generation_id') if final else '?'}/"
            f"audio_version={final.get('audio_version') if final else '?'}")

    # stt_final 이후 이벤트는 전부 최신값이어야 한다
    after_final = ["stt_final", "llm_result", "reply_start", "reply_end"]
    bad = [
        f"{t}(g={e.get('generation_id')}/v={e.get('audio_version')})"
        for t in after_final for e in c.of(t)
        if (e.get("generation_id"), e.get("audio_version")) != (latest["generation_id"], latest["audio_version"])
    ]
    res.add("stt_final~reply_end 전부 최신 generation/version", not bad,
            "불일치: " + ", ".join(bad) if bad else
            f"{', '.join(t for t in after_final if c.of(t))} 모두 g={generation}/v={version}")

    # 이전 generation 결과가 새어 나가지 않았는지
    stale = [
        f"{e.get('type')}(g={e.get('generation_id')})"
        for t in tracked for e in c.of(t)
        if e.get("generation_id") is not None and e.get("generation_id") > generation
    ]
    res.add("미래 generation 유출 없음", not stale, ", ".join(stale) if stale else "")

    reply_end = c.first("reply_end")
    res.add("응답 WAV 정상 수신",
            reply_end is not None and first_wav_at is not None
            and c.binaries[0][:4] == b"RIFF",
            f"{reply_end.get('total_bytes') if reply_end else 0} bytes, "
            f"llm='{reply_end.get('llm_text') if reply_end else ''}'")

    stats = {
        "hard_to_final_ms": (stt_final_at - hard_at) * 1000,
        "last_pcm_to_final_ms": (stt_final_at - last_pcm_at) * 1000,
        "last_pcm_to_first_wav_ms": (first_wav_at - last_pcm_at) * 1000 if first_wav_at else None,
        "hard_to_first_wav_ms": (first_wav_at - hard_at) * 1000 if first_wav_at else None,
        "partial_count": final.get("partial_count") if final else 0,
        "final_generation": final.get("generation_id") if final else None,
        "final_version": final.get("audio_version") if final else None,
    }
    res.add("hard_endpoint → stt_final이 2초 이내", stats["hard_to_final_ms"] < 2000,
            f"{stats['hard_to_final_ms']:.0f}ms (기존 실패 사례 18,390ms)")
    return stats


async def test_utterance_cancelled(url: str, frames: list, res: Result) -> None:
    """엣지가 대화 종료/상위 경고 선점으로 utterance_cancelled를 보내는 경우."""
    print("\n[12] utterance_cancelled")
    uid = "utt-cancelled"
    c = Collector()
    async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "session_start", "session_id": "contract-test"}))
        await recv_until(ws, c, {"session_ready"}, timeout=10)
        set_frame_identity(uid, 3, 1)
        await ws.send(json.dumps({
            "type": "utterance_started", "utterance_id": uid,
            "generation_id": 3, "audio_version": 1,
        }))
        await recv_until(ws, c, {"utterance_accepted"}, timeout=5)
        await send_frames(ws, frames[:60], 0, realtime=True)
        await ws.send(json.dumps({
            "type": "utterance_cancelled", "utterance_id": uid,
            "generation_id": 4, "audio_version": 2, "reason": "higher_priority_alert",
        }))
        got = await recv_until(ws, c, {"utterance_cancelled_ack", "error"}, timeout=15)
        # 취소 후 아무 응답도 오지 않아야 한다
        await drain(ws, c, 6.0)

    ack = c.first("utterance_cancelled_ack")
    res.add("utterance_cancelled에 protocol error 없음",
            got == "utterance_cancelled_ack" and not c.of("error"),
            str(c.first("error")) if c.of("error") else "ack 수신")
    res.add("ack가 최신 generation/version 반영",
            ack is not None and ack.get("generation_id") == 4 and ack.get("audio_version") == 2,
            f"g={ack.get('generation_id') if ack else '?'}/v={ack.get('audio_version') if ack else '?'}")
    res.add("취소 후 stt_final·reply 미전송",
            not c.of("stt_final") and not c.of("reply_start") and not c.binaries,
            f"stt_final={len(c.of('stt_final'))}, reply_start={len(c.of('reply_start'))}, "
            f"binary={len(c.binaries)}")


async def test_pcm_reply_stream(url: str, frames: list, res: Result) -> dict:
    """pcm_stream 모드: capability 협상 + 첫 PCM부터 즉시 송신 확인."""
    print("\n[13] pcm_stream 응답 스트리밍")
    uid = "utt-pcm-stream"
    c = Collector()
    async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        await ws.send(json.dumps({
            "type": "session_start", "session_id": "contract-test",
            "reply_audio_modes": ["pcm_stream", "wav_complete"],
        }))
        await recv_until(ws, c, {"session_ready"}, timeout=10)
        ready = c.first("session_ready")
        res.add("session_ready가 pcm_stream 선택",
                ready is not None and ready.get("selected_reply_audio_mode") == "pcm_stream",
                f"selected={ready.get('selected_reply_audio_mode') if ready else '?'}, "
                f"supported={ready.get('supported_reply_audio_modes') if ready else '?'}")

        set_frame_identity(uid, 1, 0)
        await ws.send(json.dumps({
            "type": "utterance_started", "utterance_id": uid,
            "generation_id": 1, "audio_version": 0,
        }))
        await recv_until(ws, c, {"utterance_accepted"}, timeout=5)
        await send_frames(ws, frames, 0, realtime=False)
        await ws.send(json.dumps({
            "type": "hard_endpoint", "utterance_id": uid, "commit_sequence": len(frames) - 1,
        }))
        hard_at = time.perf_counter()
        got = await recv_until(ws, c, {"reply_end", "turn_skipped", "error"}, timeout=240)

    reply_start = c.first("reply_start")
    reply_end = c.first("reply_end")
    first_chunk_at = c.binary_times[0] if c.binary_times else None

    res.add("reply_start content_type=audio/pcm",
            reply_start is not None and reply_start.get("content_type") == "audio/pcm",
            f"{reply_start.get('content_type') if reply_start else '?'}, "
            f"{reply_start.get('sample_rate') if reply_start else '?'}Hz "
            f"{reply_start.get('sample_format') if reply_start else '?'}")
    res.add("reply_start에 total_bytes 없음 (스트리밍이라 미리 알 수 없음)",
            reply_start is not None and "total_bytes" not in reply_start)
    res.add("PCM 청크가 여러 개로 도착", len(c.binaries) > 1,
            f"{len(c.binaries)}개"
            + ("" if len(c.binaries) > 1 else
               " — GPT-SoVITS streaming_mode가 조각 단위(기본 true)라 청크가 1개다. "
               "ILONA_TTS_STREAMING_MODE=3이어야 실제로 쪼개진다"))
    res.add("바이너리에 RIFF 헤더 없음 (raw PCM)",
            bool(c.binaries) and c.binaries[0][:4] != b"RIFF",
            f"첫 4바이트={c.binaries[0][:4] if c.binaries else b''!r}")

    total = sum(len(b) for b in c.binaries)
    res.add("바이너리 합계 == reply_end.total_bytes",
            reply_end is not None and reply_end.get("total_bytes") == total,
            f"수신 {total} / 통보 {reply_end.get('total_bytes') if reply_end else '?'}")
    res.add("청크 개수 == reply_end.total_chunks",
            reply_end is not None and reply_end.get("total_chunks") == len(c.binaries),
            f"수신 {len(c.binaries)} / 통보 {reply_end.get('total_chunks') if reply_end else '?'}")
    res.add("reply_end.timing_ms 포함",
            reply_end is not None and bool(reply_end.get("timing_ms")),
            json.dumps(reply_end.get("timing_ms") if reply_end else {}, ensure_ascii=False))

    # 순서: reply_start → 첫 binary → reply_end
    t_start = c.event_time("reply_start")
    t_end = c.event_time("reply_end")
    res.add("순서: reply_start → 첫 binary → reply_end",
            None not in (t_start, first_chunk_at, t_end) and t_start <= first_chunk_at <= t_end)

    stats = {}
    if reply_end and first_chunk_at and got == "reply_end":
        stats = {
            "hard_to_first_chunk_ms": (first_chunk_at - hard_at) * 1000,
            "hard_to_reply_end_ms": (t_end - hard_at) * 1000,
            "first_chunk_to_end_ms": (t_end - first_chunk_at) * 1000,
            "chunks": len(c.binaries),
            "bytes": total,
            "timing_ms": reply_end.get("timing_ms", {}),
        }
        # 전체 합성이 끝나기 전에 첫 청크가 나갔는지 = 스트리밍이 실제로 동작했는지
        tts_gap = reply_end.get("timing_ms", {}).get("tts_first_pcm_to_end")
        res.add("전체 TTS 완료 전에 첫 binary 송신됨",
                tts_gap is not None and stats["first_chunk_to_end_ms"] > 1,
                f"첫 청크 이후 {stats['first_chunk_to_end_ms']:.0f}ms 동안 계속 전송 "
                f"(TTS 첫PCM→완료 {tts_gap}ms)")
    return stats


async def test_wav_complete_regression(url: str, frames: list, res: Result) -> dict:
    """구버전 클라이언트 회귀: reply_audio_modes를 안 보내면 완성 WAV로 와야 한다."""
    print("\n[14] wav_complete 회귀 (구버전 클라이언트)")
    uid = "utt-wav-regression"
    c = Collector()
    async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        # reply_audio_modes를 일부러 보내지 않는다 (기존 Orin과 동일)
        await ws.send(json.dumps({"type": "session_start", "session_id": "contract-test"}))
        await recv_until(ws, c, {"session_ready"}, timeout=10)
        ready = c.first("session_ready")
        res.add("광고 없는 클라이언트는 wav_complete",
                ready is not None and ready.get("selected_reply_audio_mode") == "wav_complete",
                f"selected={ready.get('selected_reply_audio_mode') if ready else '?'}")

        set_frame_identity(uid, 1, 0)
        await ws.send(json.dumps({
            "type": "utterance_started", "utterance_id": uid,
            "generation_id": 1, "audio_version": 0,
        }))
        await recv_until(ws, c, {"utterance_accepted"}, timeout=5)
        await send_frames(ws, frames, 0, realtime=False)
        await ws.send(json.dumps({
            "type": "hard_endpoint", "utterance_id": uid, "commit_sequence": len(frames) - 1,
        }))
        hard_at = time.perf_counter()
        got = await recv_until(ws, c, {"reply_end", "turn_skipped", "error"}, timeout=240)

    reply_start = c.first("reply_start")
    reply_end = c.first("reply_end")
    res.add("reply_start content_type=audio/wav",
            reply_start is not None and reply_start.get("content_type") == "audio/wav",
            f"{reply_start.get('content_type') if reply_start else '?'}")
    res.add("완성 RIFF WAV 1개 수신",
            len(c.binaries) == 1 and c.binaries[0][:4] == b"RIFF",
            f"{len(c.binaries)}개, 첫 4바이트={c.binaries[0][:4] if c.binaries else b''!r}")
    res.add("total_bytes 일치",
            reply_end is not None and c.binaries
            and reply_end.get("total_bytes") == len(c.binaries[0]),
            f"{reply_end.get('total_bytes') if reply_end else '?'}")

    if got == "reply_end" and c.binary_times:
        return {
            "hard_to_first_chunk_ms": (c.binary_times[0] - hard_at) * 1000,
            "hard_to_reply_end_ms": (c.event_time("reply_end") - hard_at) * 1000,
            "bytes": len(c.binaries[0]),
        }
    return {}


async def test_protocol_errors(url: str, res: Result) -> None:
    """규격 위반이 연결을 끊지 않고 error/protocol만 돌려주는지."""
    print("\n[+] 프로토콜 오류 처리")
    c = Collector()
    async with websockets.connect(f"{url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        # session_start 전 PCM
        await ws.send(b"\x00" * FRAME_BYTES)
        await recv_until(ws, c, {"error"}, timeout=10)
        res.add("session_start 이전 PCM → error", c.first("error") is not None,
                (c.first("error") or {}).get("message", "")[:50])

        # 연결이 살아 있는지 확인
        await ws.send(json.dumps({"type": "session_start"}))
        got = await recv_until(ws, c, {"session_ready"}, timeout=10)
        res.add("오류 후에도 연결 유지", got == "session_ready")

        # utterance_started 없이 PCM
        c2 = Collector()
        await ws.send(b"\x00" * FRAME_BYTES)
        await recv_until(ws, c2, {"error"}, timeout=10)
        res.add("utterance_started 없이 PCM → error", c2.first("error") is not None,
                (c2.first("error") or {}).get("message", "")[:50])

        # 홀수 바이트
        c3 = Collector()
        await ws.send(json.dumps({"type": "utterance_started", "utterance_id": "utt-bad"}))
        await recv_until(ws, c3, {"utterance_accepted"}, timeout=5)
        await ws.send(make_frame(0, b"\x00" * 641))
        await recv_until(ws, c3, {"error"}, timeout=10)
        res.add("홀수 바이트 PCM → error", c3.first("error") is not None,
                (c3.first("error") or {}).get("message", "")[:50])


# --------------------------------------------------------------------------- 벤치
def frames_to_wav(frames: list) -> bytes:
    """REST가 보낼 완성 WAV. 스트리밍이 보내는 PCM과 정확히 같은 오디오여야 한다."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SAMPLE_RATE)
        w.writeframes(b"".join(frames))
    return buf.getvalue()


def rest_once(http_url: str, wav_bytes: bytes) -> tuple:
    """REST 1회. POST /voice → 응답 수신까지(ms)와 응답 오디오 바이트."""
    import requests

    start = time.perf_counter()
    resp = requests.post(
        f"{http_url}/voice", files={"file": ("utt.wav", wav_bytes, "audio/wav")}, timeout=300
    )
    elapsed = (time.perf_counter() - start) * 1000
    if resp.status_code != 200:
        return float("nan"), 0
    return elapsed, len(resp.content)


async def stream_once(ws, c: Collector, frames: list, index: int) -> tuple:
    """스트리밍 1회. hard_endpoint 송신 → reply_end 수신까지(ms)와 응답 오디오 바이트.

    그 앞의 PCM은 실제 발화처럼 20ms 간격으로 흘려보낸다 — 이 구간에서 partial STT가
    선행 처리되는 것이 이 경로의 이점이므로, 한 번에 몰아 보내면 측정 의미가 없다."""
    uid = f"bench-{index}"
    await ws.send(json.dumps({
        "type": "utterance_started", "utterance_id": uid,
        "generation_id": index, "audio_version": 0,
    }))
    await recv_until(ws, c, {"utterance_accepted"}, timeout=10)
    await send_frames(ws, frames, 0, realtime=True)
    start = time.perf_counter()
    await ws.send(json.dumps({"type": "hard_endpoint", "utterance_id": uid}))
    got = await recv_until(ws, c, {"reply_end", "turn_skipped", "error"}, timeout=300)
    elapsed = (time.perf_counter() - start) * 1000
    if got != "reply_end":
        return float("nan"), 0
    return elapsed, c.of("reply_end")[-1]["total_bytes"]


async def bench_interleaved(
    ws_url: str, http_url: str, frames: list, n: int, session_id: str
) -> tuple:
    """REST와 Streaming을 **번갈아** n회씩 측정한다.

    두 경로를 연달아(REST 30회 → Streaming 30회) 재면 안 된다. 실측(2026-07-31)에서
    측정 중간에 머신 전체 처리량이 약 2배로 바뀌는 구간이 관찰됐다 — 같은 길이의 응답
    오디오인데 STT final 935ms→512ms, 턴 전체 4.1s→2.1s로 모든 단계가 함께 빨라졌다
    (GPU 클럭/전력 상태 변화로 추정). 순차로 재면 앞에 잰 경로가 통째로 손해를 보므로
    비교가 무의미해진다. 번갈아 재면 그 드리프트가 양쪽에 고르게 섞인다."""
    wav_bytes = frames_to_wav(frames)
    rest_times, stream_times = [], []

    async with websockets.connect(f"{ws_url}/ws/voice-stream", max_size=64 * 1024 * 1024) as ws:
        await ws.send(json.dumps({"type": "session_start", "session_id": session_id}))
        c = Collector()
        await recv_until(ws, c, {"session_ready"}, timeout=10)

        for i in range(n):
            # requests는 동기라 이벤트 루프를 막지 않도록 스레드로 넘긴다.
            r_ms, r_bytes = await asyncio.to_thread(rest_once, http_url, wav_bytes)
            rest_times.append(r_ms)
            s_ms, s_bytes = await stream_once(ws, c, frames, i)
            stream_times.append(s_ms)
            print(
                f"    {i + 1:2d}/{n}  REST {r_ms:7.0f}ms ({r_bytes} B)   "
                f"Streaming {s_ms:7.0f}ms ({s_bytes} B)"
            )
    return rest_times, stream_times


def summarize(name: str, times: list) -> None:
    ok = [t for t in times if t == t]  # NaN 제외
    if not ok:
        print(f"  {name}: 성공 0회")
        return
    ok_sorted = sorted(ok)
    p50 = statistics.median(ok_sorted)
    p95 = ok_sorted[min(len(ok_sorted) - 1, int(len(ok_sorted) * 0.95))]
    print(
        f"  {name}: n={len(ok)}/{len(times)}  "
        f"mean={statistics.mean(ok):.0f}ms  p50={p50:.0f}ms  p95={p95:.0f}ms"
    )


# --------------------------------------------------------------------------- main
async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--server-url", default="ws://127.0.0.1:8000",
                        help="ws://호스트:포트 (기본 ws://127.0.0.1:8000)")
    parser.add_argument("--wav", default=None,
                        help="실제 발화 WAV. 없으면 무음으로 프로토콜만 검증한다.")
    parser.add_argument("--seconds", type=float, default=1.8,
                        help="WAV에서 사용할 길이(초). 기본 1.8s = 90프레임")
    parser.add_argument("--offset", type=float, default=0.0,
                        help="WAV에서 잘라낼 시작 위치(초). 앞부분이 무음이면 지정할 것")
    parser.add_argument("--only", default=None, help="실행할 테스트 번호 (예: 1,3,5)")
    parser.add_argument("--frame-format", default="ILV1", choices=["ILV1", "ILPC", "raw"],
                        help="PCM 바이너리 프레임 헤더 형식 (기본 ILV1)")
    parser.add_argument("--bench", type=int, default=0,
                        help="REST/Streaming 각 N회 지연 비교")
    parser.add_argument("--bench-session", default="single-user",
                        help="비교 시 두 경로가 공유할 session_id. REST가 쓰는 "
                             "ILONA_VOICE_SESSION_ID(기본 single-user)와 같아야 조건이 맞는다")
    args = parser.parse_args()

    global FRAME_FORMAT
    FRAME_FORMAT = args.frame_format

    # 지연 측정의 전제 — 배터리 구동이면 GPU 클럭이 최대 8%까지 떨어져 수치가 무의미해진다.
    # (2026-07-31 실측: 전력 한도 80W→35W, SM 클럭 2340→330MHz, STT 3배 지연)
    sys.path.insert(0, str(PROJECT_ROOT))
    from server.utils.gpu_power import warn_if_capped

    capped = warn_if_capped("measure")
    if capped and args.bench:
        print("\n  ⚠ 배터리 구동 상태에서 --bench 지연 비교는 의미가 없습니다. 충전기 연결 후 재실행하세요.\n")

    ws_url = args.server_url.rstrip("/")
    http_url = ws_url.replace("ws://", "http://").replace("wss://", "https://")

    wav_path = Path(args.wav) if args.wav else None
    if wav_path is not None and not wav_path.is_absolute():
        wav_path = (Path.cwd() / wav_path).resolve()
    if wav_path is not None and not wav_path.exists():
        print(f"WAV를 찾을 수 없습니다: {wav_path}")
        return 2

    frames = load_pcm_frames(wav_path, args.seconds, args.offset)
    print(f"입력: {wav_path or '무음(합성)'} → {len(frames)}프레임 "
          f"(sequence 0~{len(frames) - 1}, {len(frames) * FRAME_MS}ms)")
    if wav_path is None:
        print("  ※ 무음 입력이라 STT 결과는 빈 문자열이 됩니다. 실제 발화 검증은 --wav 사용.")

    if args.bench:
        print(f"\n=== 지연 비교 (각 {args.bench}회 번갈아, 세션={args.bench_session}) ===")
        print("  REST     : POST /voice → 응답 수신까지")
        print("  Streaming: hard_endpoint 송신 → reply_end 수신까지 (그 앞 PCM은 20ms 실시간 전송)")
        print("  같은 session_id를 공유해 히스토리 조건을 맞추고, 두 경로를 번갈아 재서")
        print("  측정 중 머신 처리량이 드리프트해도 한쪽만 손해보지 않게 한다.")
        rest_times, stream_times = await bench_interleaved(
            ws_url, http_url, frames, args.bench, args.bench_session
        )
        print()
        summarize("REST     ", rest_times)
        summarize("Streaming", stream_times)
        pairs = [(r, s) for r, s in zip(rest_times, stream_times) if r == r and s == s]
        if pairs:
            diffs = sorted(r - s for r, s in pairs)
            print(f"  쌍별 차이 (REST - Streaming): n={len(diffs)}  "
                  f"mean={statistics.mean(diffs):+.0f}ms  p50={statistics.median(diffs):+.0f}ms  "
                  f"(양수면 Streaming이 빠름)")
        return 0

    only = {s.strip() for s in args.only.split(",")} if args.only else None

    def want(n: str) -> bool:
        return only is None or n in only

    res = Result()
    if want("1"):
        if await test_session_ready(ws_url, res) is None:
            print("\nsession_ready를 못 받아 이후 테스트를 건너뜁니다.")
            return 1
    if want("2") or want("4") or want("6"):
        stats = await test_full_turn(ws_url, frames, res, use_context=True)
        if stats:
            print(f"\n      프레임 형식={stats['frame_format']}  "
                  f"commit_sequence={stats['commit_sequence']}  "
                  f"수신 {stats['received_audio_sec']}s → 인식 {stats['audio_sec']}s  "
                  f"partial {stats['partial_count']}회")
            print("      --- 지연 (클라이언트 실측) ---")
            print(f"      마지막 PCM → stt_final   : {stats['last_pcm_to_final_ms']:8.1f}ms")
            if stats.get("last_pcm_to_first_wav_ms"):
                print(f"      마지막 PCM → 첫 WAV      : {stats['last_pcm_to_first_wav_ms']:8.1f}ms")
                print(f"      hard_endpoint → 첫 WAV   : {stats['hard_to_first_wav_ms']:8.1f}ms")
            print(f"      (참고) hard_endpoint → stt_final: {stats['hard_to_final_ms']:.1f}ms")
            if stats.get("llm_text"):
                print(f"      LLM 응답: {stats['llm_text']}")
    if want("3"):
        await test_soft_cancel(ws_url, frames, res)
    if want("5"):
        await test_no_speech(ws_url, res)
    if want("7"):
        await test_sequence_integrity(ws_url, res)
    if want("8"):
        await test_protocol_errors(ws_url, res)
    if want("9"):
        await test_trimmed_commit(ws_url, frames, res)
    if want("10"):
        await test_ilpc_compat(ws_url, frames, res)
    if want("11"):
        # soft 취소 0회 기준선을 먼저 재고, 5회 반복본과 비교한다.
        baseline = await test_generation_churn(ws_url, frames, res, cycles=0)
        churn = await test_generation_churn(ws_url, frames, res, cycles=5)
        print("\n      --- soft 취소 0회 vs 5회 (hard_endpoint 기준) ---")
        for label, s in (("soft 취소 0회", baseline), ("soft 취소 5회", churn)):
            if not s:
                continue
            print(f"      {label}: hard→stt_final {s['hard_to_final_ms']:7.0f}ms  "
                  f"hard→첫 WAV {s['hard_to_first_wav_ms'] or 0:7.0f}ms  "
                  f"마지막PCM→stt_final {s['last_pcm_to_final_ms']:7.0f}ms  "
                  f"partial {s['partial_count']}회  "
                  f"g={s['final_generation']}/v={s['final_version']}")
        if baseline and churn:
            print(f"      차이: hard→stt_final "
                  f"{churn['hard_to_final_ms'] - baseline['hard_to_final_ms']:+.0f}ms")
    if want("12"):
        await test_utterance_cancelled(ws_url, frames, res)
    if want("13"):
        pcm = await test_pcm_reply_stream(ws_url, frames, res)
        wav = await test_wav_complete_regression(ws_url, frames, res)
        print("\n      --- pcm_stream vs wav_complete (hard_endpoint 기준) ---")
        for label, s in (("pcm_stream  ", pcm), ("wav_complete", wav)):
            if not s:
                continue
            print(f"      {label}: 첫 오디오 {s['hard_to_first_chunk_ms']:7.0f}ms  "
                  f"reply_end {s['hard_to_reply_end_ms']:7.0f}ms  "
                  f"{s.get('chunks', 1)}청크 {s['bytes']}B")
        if pcm and wav:
            print(f"      첫 오디오 도달 차이: "
                  f"{wav['hard_to_first_chunk_ms'] - pcm['hard_to_first_chunk_ms']:+.0f}ms "
                  f"(양수면 pcm_stream이 빠름)")
            print(f"      pcm_stream timing_ms: {pcm.get('timing_ms')}")

    print("\n" + "=" * 60)
    passed = sum(1 for _, ok, _ in res.rows if ok)
    print(f"결과: {passed}/{len(res.rows)} 통과")
    for name, ok, detail in res.rows:
        if not ok:
            print(f"  FAIL  {name}" + (f" — {detail}" if detail else ""))
    return 0 if res.all_ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
