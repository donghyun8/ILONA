"""intervention_request 계약 스모크 테스트 (docs/23 완료검증 1~5, 8).

Orin 없이 서버 단독으로 회귀 확인용. Orin 쪽 probe_server_contract.py 와 같은 것을 본다.

⚠ session_start에 reply_audio_modes를 반드시 실어 보낸다 — 안 보내면 서버가 기본값
  wav_complete로 떨어져 Orin 실제 경로(pcm_stream)와 다른 것을 재게 된다.
  (2026-08-05에 이 실수로 첫 청크 지연을 잘못 측정했다.)

사용: .venv\Scripts\python.exe scripts/smoke_test_server_intervention_contract.py
"""
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import websockets  # noqa: E402

URL = "ws://127.0.0.1:8000/ws/voice-stream"
RID = "d92cc2d9e4324ae99b80a7f1096b8b42"

# Orin이 액션별로 보내는 폴백 문구 (orin_runtime.py:215 / level_alert.py:300, 값 동일).
FALLBACK_BY_ACTION = {
    "INITIAL_ALERT": "졸음 신호가 감지됐어요. 전방에 집중해 주세요.",
    "DIRECT_REMINDER": "졸음 신호가 다시 감지됐어요. 자세를 바로잡아 주세요.",
    "STRONG_REST_RECOMMENDATION": "졸음이 계속되고 있어요. 안전한 곳에서 잠시 쉬어 주세요.",
    "REST_STOP_GUIDANCE": "계속 운전하기 위험해 보여요. 가까운 쉼터를 안내할게요.",
}


def request(action, rid=RID, gen=7, include_rest_area=True):
    """docs/23 "Orin → 서버 요청" 전문 그대로."""
    ctx = {
        "schema_version": 2, "request_kind": "intervention", "request_id": rid,
        "event": "DROWSINESS_RECONFIRMED", "management_active": True,
        "management_session_id": 12, "action_generation_id": gen,
        "intervention_count": 1, "intervention_index": 2,
        "pending_intervention_count_after_delivery": 2,
        "required_action": action, "risk_summary": "경고 이후 졸음 징후가 다시 확인됨",
        "elapsed_since_trigger_sec": 18.4, "recovery_clear_count": 0,
        "last_user_utterance": "나 안 졸려",
        "recent_assistant_utterances": ["졸음 신호가 감지됐어요. 전방에 집중해 주세요."],
        "user_response_type": "DENIES_DROWSINESS",
        # ⚠ 액션별로 달라야 한다. 2026-08-05에 이걸 DIRECT_REMINDER 문구로 하드코딩해
        # 모든 액션에 공통으로 보냈다가, REST_STOP_GUIDANCE가 폴백으로 떨어졌을 때
        # "서버가 엉뚱한 폴백을 쓴다"고 오진했다. 실제로는 서버가 받은 값을 정확히 쓴
        # 것이었고 픽스처가 틀렸다. 매핑은 Orin orin_runtime.py:215 / level_alert.py:300.
        "fallback_speech_text": FALLBACK_BY_ACTION[action],
    }
    if include_rest_area:
        ctx["rest_area"] = {"available": True, "name": "죽암휴게소", "eta_min": 7,
                            "direction_confirmed": True, "stale": False}
    return {
        "type": "intervention_request", "protocol_version": 1,
        "request_id": rid, "utterance_id": rid, "generation_id": gen, "audio_version": 0,
        "required_action": action,
        "speech_constraints": {"max_sentences": 2, "max_characters": 80,
                               "tone": "firm_but_calm", "avoid_repetition": True,
                               "hide_internal_metrics": True},
        "drowsiness_context": ctx,
    }


async def run_case(ws, req, label):
    t0 = asyncio.get_running_loop().time()
    await ws.send(json.dumps(req))
    got = {"llm": None, "reply_start": None, "reply_end": None,
           "chunks": 0, "bytes": 0, "error": None, "stt_seen": False,
           "t_llm": None, "t_reply_start": None, "t_first_chunk": None, "t_end": None}
    while True:
        msg = await asyncio.wait_for(ws.recv(), timeout=60)
        now = (asyncio.get_running_loop().time() - t0) * 1000
        if isinstance(msg, bytes):
            got["chunks"] += 1
            got["bytes"] += len(msg)
            if got["t_first_chunk"] is None:
                got["t_first_chunk"] = now
            continue
        ev = json.loads(msg)
        t = ev.get("type")
        if t == "reply_start":
            got["t_reply_start"] = now
        elif t == "reply_end":
            got["t_end"] = now
        if t == "llm_result":
            got["t_llm"] = now
            got["llm"] = ev.get("text")
        elif t in ("stt_final", "stt_partial"):
            got["stt_seen"] = True
        elif t == "reply_start":
            got["reply_start"] = ev
        elif t == "reply_end":
            got["reply_end"] = ev
            break
        elif t in ("error", "turn_skipped"):
            got["error"] = ev
            break

    print(f"[{label}]")
    print(f"  LLM 출력      : {got['llm']!r}")
    print(f"  오디오        : {got['chunks']} chunks / {got['bytes']:,} bytes")
    def ms(v):
        return f"{v:.0f}ms" if v is not None else "-"
    print(f"  요청→ llm {ms(got['t_llm'])} / reply_start {ms(got['t_reply_start'])} / "
          f"**첫 청크 {ms(got['t_first_chunk'])}** / reply_end {ms(got['t_end'])}   (8초 예산)")
    print(f"  stt 이벤트    : {'*** 보내면 안 됨 ***' if got['stt_seen'] else '없음 (규격 준수)'}")
    rs, re_ = got["reply_start"], got["reply_end"]
    if rs:
        ids_ok = (rs.get("request_id") == req["request_id"]
                  and rs.get("utterance_id") == req["utterance_id"]
                  and rs.get("generation_id") == req["generation_id"]
                  and rs.get("audio_version") == req["audio_version"])
        print(f"  reply_start ID: {'일치' if ids_ok else '*** 불일치 ***'} "
              f"(request_kind={rs.get('request_kind')})")
    if re_:
        ids_ok2 = (re_.get("request_id") == req["request_id"]
                   and re_.get("generation_id") == req["generation_id"])
        print(f"  reply_end ID  : {'일치' if ids_ok2 else '*** 불일치 ***'}")
        print(f"  server_timing : {re_.get('server_timing')}")
    if got["error"]:
        e = got["error"]
        print(f"  ERROR         : code={e.get('code')} stage={e.get('stage')} "
              f"request_kind={e.get('request_kind')} request_id={e.get('request_id')}")
        print(f"                  {e.get('message')}")
    print()
    return got


async def main():
    async with websockets.connect(URL, max_size=None) as ws:
        await ws.send(json.dumps({"type": "session_start", "reply_audio_modes": ["pcm_stream", "wav_complete"], "initial_buffer_ms": 150}))
        ready = json.loads(await asyncio.wait_for(ws.recv(), timeout=30))
        flag = ready.get("intervention_request_supported")
        print(f"[완료검증 1] intervention_request_supported = {flag} "
              f"(키 존재: {'intervention_request_supported' in ready})")
        print(f"             client_messages에 포함: "
              f"{'intervention_request' in ready.get('client_messages', [])}")
        print(f"             선택된 응답 모드: {ready.get('selected_reply_audio_mode')}")
        print()

        await run_case(ws, request("DIRECT_REMINDER", gen=7), "완료검증 3·4·5 — DIRECT_REMINDER (2회차)")
        await run_case(ws, request("STRONG_REST_RECOMMENDATION", rid="a" * 32, gen=8),
                       "완료검증 8 — STRONG_REST_RECOMMENDATION (3회차)")
        await run_case(ws, request("REST_STOP_GUIDANCE", rid="b" * 32, gen=9),
                       "완료검증 8 — REST_STOP_GUIDANCE (4회차, 쉼터 안내 포함해야 함)")
        await run_case(ws, request("INITIAL_ALERT", rid="c" * 32, gen=10),
                       "완료검증 2 — INITIAL_ALERT는 서버 생성 대상 아님 (거부되어야 함)")


asyncio.run(main())
