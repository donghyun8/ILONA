from __future__ import annotations

"""졸음 추론 + 상태머신 + 로컬 경고 + 노트북 음성 통신 통합 진입점."""

import asyncio
import os
import platform
import re
import secrets
import struct
import sys
import threading
import time
import types
from copy import deepcopy
from pathlib import Path
from typing import Any

import uvicorn
import cv2

# MediaPipe 0.10 imports its optional Audio Tasks at package import time.  On
# Jetson, importing PortAudio through sounddevice can block indefinitely even
# though this process only uses MediaPipe Vision.  Microphone streaming runs in
# the separate Edge voice process, so provide a deliberate unavailable stub in
# this process and let the Orin audio wrappers treat it as disabled.
if os.environ.get("ILONA_MEDIAPIPE_SKIP_SOUNDDEVICE", "1").lower() in {
    "1",
    "true",
    "yes",
    "on",
} and "sounddevice" not in sys.modules:
    _sounddevice_stub = types.ModuleType("sounddevice")
    _sounddevice_stub.__ilona_unavailable_stub__ = True
    sys.modules["sounddevice"] = _sounddevice_stub

import mediapipe as mp
from fastapi import HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from dashboard_server import (
    CAMERA_SOURCE,
    app,
    register_session_start_callback,
    shared,
)
from src.orin.edge_voice_service import EdgeVoiceProcess
from src.orin.conversation import ConversationCoordinator
from src.orin.level_alert import LevelAlertCoordinator
from src.orin.location import (
    TEST_ROUTES,
    LocationForwarder,
    build_test_route_samples,
)
from src.orin.phone_audio import PhoneAudioHub
from src.orin.phone_pcm import PhonePcmStreamHub
from src.orin.pico_audio import LED_MODE_WARNING, PicoAudioClient
from src.orin import demo_cues
from src.orin.pico_stream import PicoStreamSink
from src.orin.warning_audio import WarningAudioRouter
from src.orin.rest_area import map_search_name, navigation_payload
from src.orin.supervisor import OrinSupervisor
from src.orin.voice_latency import VoiceLatencyTracker

PROJECT_ROOT = Path(__file__).resolve().parent
POLICY_PATH = Path(os.environ.get("ILONA_ORIN_CONFIG", PROJECT_ROOT / "config" / "orin_mvp.yaml"))
FRONTEND_DIST_PATH = Path(
    os.environ.get("ILONA_FRONTEND_DIST", "/tmp/irona-dist")
).expanduser()
PCM_FRONTEND_PATH = PROJECT_ROOT / "frontend_pcm"
HTTPS_CA_CERT_PATH = Path(
    os.environ.get(
        "ILONA_HTTPS_CA_CERT",
        PROJECT_ROOT / "certs" / "https" / "ilona-local-ca.crt",
    )
).expanduser()
DEBUG_OVERRIDE_ENABLED = os.environ.get("ILONA_DEBUG_RISK_OVERRIDE", "0") == "1"
ORIN_PORT = int(os.environ.get("ILONA_ORIN_PORT", "8000"))
RUNTIME_RUN_ID = os.environ.get("ILONA_RUNTIME_RUN_ID", "")
PCM_REPLY_ENABLED = os.environ.get("ILONA_PCM_REPLY_ENABLED", "0").lower() in {
    "1",
    "true",
    "yes",
    "on",
}
EDGE_VOICE_CALLBACK_TOKEN = secrets.token_urlsafe(24)
_debug_lock = threading.Lock()
_debug_risk_level: int | None = None

phone_audio = PhoneAudioHub()
phone_pcm = PhonePcmStreamHub()
voice_latency = VoiceLatencyTracker()
location = LocationForwarder(
    post_url=os.environ.get(
        "ILONA_LOCATION_POST_URL",
        (
            "http://i15A403.p.ssafy.io:8080"
            "/api/v1/driving/location"
        ),
    ),
    recommendations_url=os.environ.get(
        "ILONA_REST_RECOMMENDATIONS_URL",
        (
            "http://i15A403.p.ssafy.io:8080"
            "/api/v1/driving/recommendations"
        ),
    ),
    send_interval_sec=float(
        os.environ.get("ILONA_LOCATION_FORWARD_INTERVAL_SEC", "1")
    ),
    # The application server needs one coordinate per second to leave
    # COLLECTING, so frontend-bridge.js posts its cached fix at 1 Hz.
    phone_interval_sec=float(
        os.environ.get("ILONA_LOCATION_PHONE_INTERVAL_SEC", "1")
    ),
    recommendation_interval_sec=float(
        os.environ.get("ILONA_REST_RECOMMENDATION_INTERVAL_SEC", "5")
    ),
    window_sec=float(os.environ.get("ILONA_LOCATION_WINDOW_SEC", "15")),
    max_accuracy_m=float(
        os.environ.get("ILONA_LOCATION_MAX_ACCURACY_M", "50")
    ),
    timeout_sec=float(
        os.environ.get("ILONA_LOCATION_REQUEST_TIMEOUT_SEC", "0.8")
    ),
    recommendation_timeout_sec=float(
        os.environ.get("ILONA_REST_RECOMMENDATION_TIMEOUT_SEC", "5")
    ),
    api_token=os.environ.get("ILONA_LOCATION_API_TOKEN"),
    log_path=os.environ.get(
        "ILONA_LOCATION_LOG",
        PROJECT_ROOT / "logs" / "location_events.jsonl",
    ),
)
edge_voice = EdgeVoiceProcess(
    callback_base=f"http://127.0.0.1:{ORIN_PORT}",
    callback_token=EDGE_VOICE_CALLBACK_TOKEN,
)
app.mount(
    "/assets",
    StaticFiles(directory=str(FRONTEND_DIST_PATH / "assets"), check_dir=False),
    name="frontend-assets",
)
# edge2server owns the microphone. Keep the old continuous PCM bridge disabled
# unless it is explicitly requested for a separate compatibility test.
if edge_voice.enabled and os.environ.get("ILONA_LEGACY_VOICE_BRIDGE", "0") != "1":
    os.environ["ILONA_VOICE_WS_URL"] = ""


def detector_status_provider() -> dict | None:
    with _debug_lock:
        debug_level = _debug_risk_level
    if DEBUG_OVERRIDE_ENABLED and debug_level is not None:
        return {
            "escalation_level": debug_level,
            "drowsy": debug_level > 0,
            "face_found": True,
            "intervention_valid": True,
            "is_driving": True,
            "speed_kmh": 60.0,
            "reasons": ["debug_override"],
            "timestamp": time.time(),
        }
    with shared.lock:
        if shared.mode != "monitoring" or shared.status is None:
            return None
        return deepcopy(shared.status)


def _rest_area_snapshot() -> dict[str, Any]:
    """Rest-stop payload for the phone app's notification and map intent.

    ADR-021 §3-4: a recommendation without an applied direction can sit behind
    the driver, so `available` gates navigation the same way it gates speech.
    """
    location_snapshot = location.status()
    place = location_snapshot.get("recommended_rest_place")
    recommendation_snapshot = location_snapshot.get("recommendations") or {}
    direction_applied = bool(recommendation_snapshot.get("direction_applied"))
    has_place = isinstance(place, dict)
    snapshot = {
        "available": has_place and direction_applied,
        "name": place.get("name") if has_place else None,
        "eta_min": place.get("etaMinutes") if has_place else None,
        "distance_m": place.get("distanceMeters") if has_place else None,
        "latitude": place.get("latitude") if has_place else None,
        "longitude": place.get("longitude") if has_place else None,
        "direction_band": place.get("directionBand") if has_place else None,
        "direction_confirmed": direction_applied,
        "stale": bool(recommendation_snapshot.get("stale")),
    }
    # Map search wants the direction-qualified name; speech keeps the plain one.
    snapshot["map_name"] = map_search_name(
        place, location_snapshot.get("recommended_rest_places")
    )
    # Decided here, not in the app: a destination the recommendation API did not
    # vouch for is never handed over as coordinates.
    snapshot["navigation"] = navigation_payload(snapshot)
    return snapshot


supervisor = OrinSupervisor(
    POLICY_PATH,
    detector_status_provider,
    rest_area_provider=_rest_area_snapshot,
)
# 인형 스피커. 연결 실패는 이벤트로만 남고 상태머신에는 영향을 주지 않는다.
pico_audio = PicoAudioClient(
    device=os.environ.get("ILONA_PICO_DEVICE") or None,
    chunk_bytes=int(os.environ.get("ILONA_PICO_CHUNK_BYTES", "1024")),
    # Jetson에서 미리 줄여 보낸다. 펌웨어를 다시 굽거나 MAX98357A의 GAIN 핀을
    # 재배선할 필요가 없고, 감쇠라서 클리핑도 없다.
    volume=float(os.environ.get("ILONA_PICO_VOLUME", "1.0") or 1.0),
    event_sink=supervisor.record_external_event,
)
# 서버가 흘려보내는 TTS PCM을 폰과 같은 시점에 인형으로도 보낸다.
# 기본은 꺼둔 상태다. 폰 경로가 검증된 시연 경로이므로 명시적으로 켤 때만 바뀐다.
pico_stream = PicoStreamSink(
    pico_audio,
    on_playback_event=lambda phase, metadata, interrupted=False: (
        _report_pico_playback(phase, metadata, interrupted=interrupted)
    ),
    enabled=os.environ.get("ILONA_PICO_STREAM", "0") not in ("", "0", "false"),
    mute_phone=os.environ.get("ILONA_PICO_MUTE_PHONE", "1")
    not in ("", "0", "false"),
    event_sink=supervisor.record_external_event,
)
_unsubscribe_pico_stream = phone_pcm.subscribe(pico_stream.on_stream_event)

# 캐시 WAV(경고 폴백)의 출력 대상을 고른다. 인형이 준비돼 있으면 폰이 없어도
# 경고가 나가고, Pico의 PLAY_DONE이 폰의 audio_ended와 동일하게 사다리를 넘긴다.
warning_audio = WarningAudioRouter(
    phone_audio,
    pico_stream,
    on_pico_started=lambda event_id, kind: _report_pico_playback(
        "started", {"event_id": event_id, "kind": kind}
    ),
    on_pico_ended=lambda event_id, kind: _report_pico_playback(
        "ended", {"event_id": event_id, "kind": kind}
    ),
    event_sink=supervisor.record_external_event,
)

level_alert = LevelAlertCoordinator(
    phone_audio=warning_audio,
    edge_voice=edge_voice,
    event_sink=supervisor.record_external_event,
    # LevelAlertCoordinator still selects one of three cached WAV assets.
    # This is an output adapter only; management decisions never read it.
    state_provider=lambda: (
        "LEVEL_"
        + str(
            int(
                supervisor.snapshot()
                .get("control", {})
                .get("accepted_level", 0)
            )
        )
    ),
    intervention_context_provider=lambda: _voice_drowsiness_context(),
    rest_stop_alert_index=(
        supervisor.intervention_control.rest_stop_guidance_index
    ),
)


def _complete_latched_action(event: dict) -> None:
    event_type = event.get("type")
    if event_type == "warning_action_requested":
        phone_pcm.cancel("warning_preempted_dynamic_reply")
    elif event_type == "warning_playback_started":
        # This event means the WAV was queued to the phone socket. The actual
        # intervention count is committed only after the phone's audio_ack.
        supervisor.queue_action(
            level=int(event.get("level", 0)),
            warning_event_id=int(event.get("warning_event_id", 0)),
            generation_id=event.get("action_generation_id"),
            management_session_id=event.get("management_session_id"),
            required_action=event.get("required_action"),
            intervention_index=event.get("intervention_index"),
        )
    elif event_type == "warning_playback_finished":
        supervisor.complete_action(
            int(event.get("level", 0)),
            str(event.get("completion_source", "audio_finished")),
        )
    elif event_type == "drowsiness_management_finished":
        # Recovery is confirmed, so the detector's escalation history has been
        # spent. Clearing it makes the next detection retrace the same path as
        # the first one — accumulate, raise the level, then one trigger span —
        # instead of firing again the moment reentry_cooldown_sec elapses.
        shared.reset_escalation_event.set()


_unsubscribe_action_completion = supervisor.subscribe_events(
    _complete_latched_action
)


# `/ws/orin` 연결 수. _record_guidance_dispatch가 발행 시점에 읽으므로
# 그 구독자 등록보다 먼저 정의되어야 한다.
orin_ws_clients: dict[str, int] = {"count": 0}


def _record_guidance_dispatch(event: dict[str, Any]) -> None:
    """휴게소 안내가 나가는 순간 `/ws/orin` 구독자 수를 남긴다.

    내비게이션이 안 뜰 때 원인이 세 갈래인데 로그로 구분되지 않았다:
      1) 페이로드가 막힘        -> navigation.allowed=false 로 보인다
      2) 앱이 이벤트를 못 받음  -> 지금까지 구분 수단이 없었다
      3) 앱이 받고도 인텐트 실패 -> rest_stop_guidance_ack 로 보인다

    2번을 갈라내려면 발행 시점의 연결 수가 필요하다. ACK가 없을 때
    connected_clients=0이면 앱 미연결이고, 1 이상이면 앱 안에서 막힌 것이다.
    """
    if event.get("type") != "rest_stop_guidance_started":
        return
    navigation = event.get("navigation")
    supervisor.record_external_event(
        {
            "type": "rest_stop_guidance_dispatched",
            "guidance_id": event.get("guidance_id"),
            "intervention_index": event.get("intervention_index"),
            "orin_ws_clients": orin_ws_clients["count"],
            "navigation_allowed": (
                bool(navigation.get("allowed"))
                if isinstance(navigation, dict)
                else None
            ),
            "blocked_reason": (
                navigation.get("blocked_reason")
                if isinstance(navigation, dict)
                else None
            ),
            "timestamp": time.time(),
        }
    )


_unsubscribe_guidance_dispatch = supervisor.subscribe_events(
    _record_guidance_dispatch
)


def _record_emergency_call_dispatch(event: dict[str, Any]) -> None:
    """긴급 통화 요청이 나가는 순간 `/ws/orin` 구독자 수를 남긴다.

    휴게소 안내와 같은 이유다. ACK 가 없을 때 "앱이 못 받았다"와 "받고도 못
    걸었다"를 구분할 수단이 없으면 시연장에서 원인을 못 찾는다.
    """
    # 앱 계약 변경(2026-08-09)으로 타입이 emergency_call 이 됐다. 구 이름도
    # 함께 받아 예전 로그·테스트가 깨지지 않게 한다.
    if event.get("type") not in ("emergency_call", "emergency_call_requested"):
        return
    supervisor.record_external_event(
        {
            "type": "emergency_call_dispatched",
            "call_id": event.get("call_id"),
            "intervention_count": event.get("intervention_count"),
            "mode": event.get("mode"),
            # 번호는 남기지 않는다. 로그를 공유·발표에 쓰기 때문이다.
            "number_suffix": str(
                event.get("phone_number") or event.get("number") or ""
            )[-4:] or None,
            "orin_ws_clients": orin_ws_clients["count"],
            "timestamp": time.time(),
        }
    )


_unsubscribe_emergency_call_dispatch = supervisor.subscribe_events(
    _record_emergency_call_dispatch
)


# Proactive warning replies, whatever contract produced them. They must be
# routed as intervention playback so the delivery ACK cancels the local-WAV
# fallback timer; a rest_stop_alert reply is still a warning, not a chat turn.
_DYNAMIC_REQUEST_KINDS = frozenset({"intervention", "rest_stop_alert"})

# /ws/orin subscriber count. The phone app's monitoring service is one of them,
# so this is how we tell "app never connected" from "event never fired".

_FALLBACK_WARNING_TEXT = {
    "INITIAL_ALERT": "졸음 신호가 감지됐어요. 전방에 집중해 주세요.",
    "DIRECT_REMINDER": "졸음 신호가 다시 감지됐어요. 자세를 바로잡아 주세요.",
    "STRONG_REST_RECOMMENDATION": (
        "졸음이 계속되고 있어요. 안전한 곳에서 잠시 쉬어 주세요."
    ),
    "REST_STOP_GUIDANCE": (
        "계속 운전하기 위험해 보여요. 가까운 쉼터를 안내할게요."
    ),
}


def _classify_user_response(text: str) -> str:
    normalized = text.replace(" ", "")
    if any(word in normalized for word in ("그만말", "조용히", "그만해")):
        return "STOP_REQUEST"
    if any(word in normalized for word in ("쉼터", "휴게소", "쉴곳")):
        return "REQUESTS_REST_AREA"
    if any(word in normalized for word in ("안졸려", "괜찮아", "멀쩡해")):
        return "DENIES_DROWSINESS"
    if any(word in normalized for word in ("안쉴", "그냥갈", "계속갈")):
        return "REFUSES_REST"
    if any(word in normalized for word in ("쉴게", "쉬어갈", "알겠어")):
        return "ACCEPTS_REST"
    return "CONTINUES_CONVERSATION"


def _voice_drowsiness_context() -> dict[str, Any]:
    detector = detector_status_provider() or {}
    supervisor_snapshot = supervisor.snapshot()
    control = supervisor_snapshot.get("control", {})
    recent_events = supervisor_snapshot.get("recent_events", [])
    accepted_level = int(control.get("accepted_level") or 0)
    model_level = int(
        control.get(
            "model_level",
            detector.get("escalation_level", accepted_level),
        )
        or 0
    )
    last_user_utterance = ""
    recent_assistant_utterances: list[str] = []
    for event in reversed(recent_events):
        event_type = str(event.get("type") or "")
        text = str(event.get("text") or event.get("llm_text") or "").strip()
        if not last_user_utterance and event_type == "stt_final" and text:
            last_user_utterance = text
        if event_type == "llm_result" and text:
            recent_assistant_utterances.append(text)
        if last_user_utterance and len(recent_assistant_utterances) >= 3:
            break
    recent_assistant_utterances.reverse()
    for action in control.get("recent_required_actions") or []:
        fallback = _FALLBACK_WARNING_TEXT.get(str(action))
        if fallback and fallback not in recent_assistant_utterances:
            recent_assistant_utterances.append(fallback)
    recent_assistant_utterances = recent_assistant_utterances[-3:]

    location_snapshot = location.status()
    place = location_snapshot.get("recommended_rest_place")
    recommendation_snapshot = location_snapshot.get("recommendations") or {}
    # ADR-021 §3-4: the recommendation API answers READY as soon as routing
    # succeeds, even before a bearing exists, and a direction-less result can
    # put a rest area behind the driver. Withhold it from the spoken reply
    # until the server confirms the direction was applied.
    direction_applied = bool(recommendation_snapshot.get("direction_applied"))
    rest_area = {
        "available": isinstance(place, dict) and direction_applied,
        "name": place.get("name") if isinstance(place, dict) else None,
        "eta_min": (
            place.get("etaMinutes")
            if isinstance(place, dict)
            else None
        ),
        "direction_confirmed": direction_applied,
        "stale": bool(recommendation_snapshot.get("stale")),
        "snapshot_age_sec": (
            round(recommendation_snapshot["snapshot_age_ms"] / 1000.0, 1)
            if isinstance(
                recommendation_snapshot.get("snapshot_age_ms"), (int, float)
            )
            else None
        ),
    }
    management_active = bool(control.get("management_active", False))
    # 관리 세션이 끝났는데도 next_required_action이 남아 있어서 REST_STOP_GUIDANCE가
    # 평상 대화까지 따라왔다. 실측 2026-08-06 17:32: management_active=false,
    # drowsy=false, drowsy_ratio=0.0, recovery_state=RECOVERED인 맥락이
    # required_action=REST_STOP_GUIDANCE와 risk_summary="졸음 관리 세션 진행 중"을
    #들고 나갔고, "내 말 들려?"에 "위험하다고 느끼면 무조건 멈춰야 돼"가 돌아왔다.
    # 서버는 맥락이 시킨 대로 답한 것이다. 세션이 없으면 지시성 필드를 비운다.
    required_action = (
        (
            control.get("required_action")
            or control.get("next_required_action")
        )
        if management_active
        else None
    )
    if management_active:
        reconfirmed = control.get("last_window_result") == "DROWSY"
        context_event = (
            "DROWSINESS_RECONFIRMED" if reconfirmed else "DROWSINESS_MANAGEMENT"
        )
        risk_summary = (
            "경고 이후 졸음 징후가 다시 확인됨"
            if reconfirmed
            else "졸음 관리 세션 진행 중"
        )
        speech_tone = "firm_but_calm"
    else:
        # docs/23~24 계약에 없는 세 번째 값이다. 서버가 이 값을 몰라도
        # required_action/fallback_speech_text가 null이고 risk_summary가 중립이라
        # 경고 톤으로 끌려가지 않는다.
        context_event = "NORMAL_CONVERSATION"
        risk_summary = "졸음 징후 없음. 평상 대화."
        speech_tone = "warm_casual"
    return {
        "schema_version": 2,
        "source": "orin_live",
        "captured_at": time.time(),
        "event": context_event,
        "management_active": management_active,
        "management_session_id": control.get("management_session_id"),
        "intervention_count": int(control.get("intervention_count") or 0),
        "elapsed_since_trigger_sec": control.get("management_elapsed_sec"),
        "recovery_clear_count": int(
            control.get("recovery_clear_count") or 0
        ),
        "required_action": required_action,
        "risk_summary": risk_summary,
        "last_user_utterance": last_user_utterance,
        "recent_assistant_utterances": recent_assistant_utterances,
        "user_response_type": _classify_user_response(
            last_user_utterance
        ),
        "rest_area": rest_area,
        # Raw recommendation record so a rest_stop_alert can carry the EC2
        # field names (etaMinutes, directionBand, ...) the server reads.
        # 평상 대화에서는 싣지 않는다. 이 레코드의 용도는 휴게소 안내뿐이고,
        # 들어 있으면 모델이 묻지도 않은 휴게소를 권한다.
        "rest_place": (
            deepcopy(place)
            if management_active and isinstance(place, dict)
            else None
        ),
        "speech_constraints": {
            "max_sentences": 2,
            "max_characters": 80,
            "tone": speech_tone,
            "avoid_repetition": True,
            "hide_internal_metrics": True,
        },
        "fallback_speech_text": _FALLBACK_WARNING_TEXT.get(
            str(required_action)
        ),
        "model_level": model_level,
        "accepted_level": accepted_level,
        "risk_level": accepted_level,
        "drowsy": bool(detector.get("drowsy", accepted_level > 0)),
        "drowsy_ratio": detector.get("drowsy_ratio"),
        "perclos": detector.get("perclos"),
        "eye_closed_duration_sec": detector.get(
            "eye_closed_duration",
            detector.get("eye_closed_duration_sec"),
        ),
        "yawning": bool(detector.get("yawning", False)),
        "nod_active": bool(
            detector.get(
                "nod_active",
                detector.get("occluded_head_drop", False),
            )
        ),
        "face_found": bool(detector.get("face_found", False)),
        "recovery_state": str(control.get("recovery_state") or "IDLE"),
        "active_action": deepcopy(control.get("active_action")),
        "reasons": list(detector.get("reasons") or []),
    }


conversation = ConversationCoordinator(
    edge_voice=edge_voice,
    event_sink=supervisor.record_external_event,
    log_path=os.environ.get(
        "ILONA_CONVERSATION_LOG",
        PROJECT_ROOT / "logs" / "conversation_turns.jsonl",
    ),
    drowsiness_context_provider=_voice_drowsiness_context,
)


def _reset_for_new_session(session_id: str) -> None:
    phone_pcm.cancel("new_session")
    conversation.stop()
    level_alert.cancel("new_session", immediate=True)
    edge_voice.resume_wake()
    supervisor.reset_intervention(f"new_session:{session_id}")


register_session_start_callback(_reset_for_new_session)


def runtime_snapshot() -> dict:
    snapshot = supervisor.snapshot()
    with shared.lock:
        calibration = deepcopy(shared.calibration_info)
        pipeline = {
            "mode": shared.mode,
            "session_id": shared.session_id,
            "calibration": calibration,
            "detector_running": shared.detector_running,
            "detector_error": shared.detector_error,
            "speed_kmh": shared.speed_kmh,
            "hand_tracking": deepcopy(shared.hand_tracking),
            "monitoring_video_enabled": shared.monitoring_video_enabled,
        }
    # The safety supervisor intentionally consumes detector data only during
    # monitoring. The frontend, however, must keep showing the stabilized face
    # presence while calibration is waiting or running. Otherwise a null
    # supervisor detector is rendered as "Undetected" between calibration
    # stages even though the camera still sees the driver.
    if (
        snapshot.get("detector") is None
        and calibration is not None
        and calibration.get("face_found") is not None
    ):
        snapshot["detector"] = {
            "escalation_level": 0,
            "drowsy": False,
            "drowsy_ratio": 0.0,
            "face_found": bool(calibration.get("face_found")),
            "raw_face_found": calibration.get("raw_face_found"),
            "detection_source": calibration.get("detection_source"),
            "intervention_valid": False,
            "is_driving": False,
            "speed_kmh": pipeline["speed_kmh"],
            "reasons": ["calibration_face_status"],
            "timestamp": time.time(),
        }
    pipeline["performance"] = shared.performance_snapshot()
    snapshot["pipeline"] = pipeline
    snapshot["frontend"] = {
        "dist_path": str(FRONTEND_DIST_PATH),
        "available": (FRONTEND_DIST_PATH / "index.html").exists(),
    }
    snapshot["wake_voice"] = edge_voice.status()
    snapshot["orin_websocket"] = {
        "connected_clients": orin_ws_clients["count"],
    }
    snapshot["phone_audio"] = phone_audio.status()
    snapshot["phone_pcm"] = {
        "enabled": PCM_REPLY_ENABLED,
        **phone_pcm.status(),
    }
    snapshot["pico_stream"] = pico_stream.status()
    snapshot["warning_audio"] = warning_audio.router_status()
    snapshot["voice_latency"] = voice_latency.status()
    snapshot["location"] = location.status()
    snapshot["level1_alert"] = level_alert.status()
    snapshot["conversation"] = conversation.status()
    snapshot["runtime"] = {
        "run_id": RUNTIME_RUN_ID or None,
        "intervention_event_log": snapshot.get("event_log_path"),
        "voice_latency_log": snapshot["voice_latency"].get("log_path"),
        "conversation_log": snapshot["conversation"].get("log_path"),
        "location_log": snapshot["location"].get("log_path"),
    }
    with _debug_lock:
        snapshot["debug"] = {
            "enabled": DEBUG_OVERRIDE_ENABLED,
            "risk_level": _debug_risk_level,
        }
    return snapshot


LOCATION_SIM_ROUTE = os.environ.get("ILONA_LOCATION_SIM_ROUTE", "").strip()
# Zero means "replay until stopped", so a phone that connects mid-demo never
# gets to put its own coordinates on the server.
LOCATION_SIM_DURATION_SEC = float(
    os.environ.get("ILONA_LOCATION_SIM_DURATION_SEC", "0")
)


def start_configured_location_simulation() -> None:
    if not LOCATION_SIM_ROUTE:
        return
    try:
        simulation = location.start_test_route(
            route_id=LOCATION_SIM_ROUTE,
            duration_sec=LOCATION_SIM_DURATION_SEC,
        )
    except ValueError as exc:
        print(f"GPS 시뮬레이션 경로를 시작할 수 없습니다: {exc}", flush=True)
        return
    print(
        "GPS 시뮬레이션 상시 재생: "
        f"{simulation['route_name']} "
        f"({simulation['route_samples']}초 분량, "
        f"{'무제한 순환' if simulation['unlimited'] else str(simulation['total_samples']) + '초'})"
        " — 폰 GPS는 이 동안 서버로 전달되지 않습니다.",
        flush=True,
    )


@app.on_event("startup")
def start_orin_supervisor() -> None:
    level_alert.start(supervisor.subscribe_events)
    pico_stream.start()
    supervisor.start()
    edge_voice.start()
    location.start()
    start_configured_location_simulation()


@app.on_event("shutdown")
def stop_orin_supervisor() -> None:
    _unsubscribe_action_completion()
    conversation.stop()
    phone_pcm.cancel("runtime_shutdown")
    _unsubscribe_guidance_dispatch()
    _unsubscribe_emergency_call_dispatch()
    _unsubscribe_pico_stream()
    pico_stream.close()
    level_alert.stop()
    edge_voice.stop()
    location.stop()
    supervisor.stop()


@app.get("/", include_in_schema=False)
def frontend_index():
    index_path = FRONTEND_DIST_PATH / "index.html"
    if index_path.exists():
        html = index_path.read_text(encoding="utf-8")
        if "/frontend-bridge.js" not in html:
            script = (
                '<script type="module" '
                'src="/frontend-bridge.js?v=20260807-ui-flow-v3">'
                "</script>"
            )
            html = html.replace("</head>", f"    {script}\n  </head>")
        else:
            html = re.sub(
                r'src="/frontend-bridge\.js(?:\?[^"]*)?"',
                'src="/frontend-bridge.js?v=20260807-ui-flow-v3"',
                html,
                count=1,
            )
        if "/pcm-stream-bootstrap.js" not in html:
            script = (
                '<script type="module" '
                'src="/pcm-stream-bootstrap.js?v=20260805-listen-cue-v1">'
                "</script>"
            )
            html = html.replace("</head>", f"    {script}\n  </head>")
        else:
            html = re.sub(
                r'src="/pcm-stream-bootstrap\.js(?:\?[^\"]*)?"',
                'src="/pcm-stream-bootstrap.js?v=20260805-listen-cue-v1"',
                html,
                count=1,
            )
        if 'rel="manifest"' not in html:
            pwa_head = (
                '<link rel="manifest" href="/manifest.webmanifest">\n'
                '    <meta name="mobile-web-app-capable" content="yes">\n'
                '    <meta name="apple-mobile-web-app-capable" content="yes">\n'
                '    <meta name="apple-mobile-web-app-status-bar-style" '
                'content="black-translucent">'
            )
            html = html.replace("</head>", f"    {pwa_head}\n  </head>")
        if "/pwa-bootstrap.js" not in html:
            script = (
                '<script type="module" '
                'src="/pwa-bootstrap.js?v=20260803-pwa-v2">'
                "</script>"
            )
            html = html.replace("</head>", f"    {script}\n  </head>")
        else:
            html = re.sub(
                r'src="/pwa-bootstrap\.js(?:\?[^\"]*)?"',
                'src="/pwa-bootstrap.js?v=20260803-pwa-v2"',
                html,
                count=1,
            )
        return HTMLResponse(
            html,
            headers={"Cache-Control": "no-store"},
        )
    raise HTTPException(
        status_code=503,
        detail=(
            "team frontend dist is unavailable: "
            f"{FRONTEND_DIST_PATH / 'index.html'}"
        ),
    )


@app.middleware("http")
async def disable_frontend_asset_cache(request: Request, call_next):
    response = await call_next(request)
    if (
        request.url.path == "/"
        or response.headers.get("content-type", "").startswith("text/html")
        or request.url.path.startswith("/assets/")
        or request.url.path
        in {
            "/frontend-bridge.js",
            "/pcm-stream-bootstrap.js",
            "/pcm-player-worklet.js",
            "/manifest.webmanifest",
            "/pwa-bootstrap.js",
            "/pwa-service-worker.js",
        }
    ):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/favicon.svg", include_in_schema=False)
def frontend_favicon():
    favicon_path = FRONTEND_DIST_PATH / "favicon.svg"
    if not favicon_path.exists():
        raise HTTPException(status_code=404, detail="favicon not found")
    return FileResponse(favicon_path, media_type="image/svg+xml")


@app.get("/manifest.webmanifest", include_in_schema=False)
def pwa_manifest():
    return FileResponse(
        PCM_FRONTEND_PATH / "manifest.webmanifest",
        media_type="application/manifest+json",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/pwa-bootstrap.js", include_in_schema=False)
def pwa_bootstrap():
    return FileResponse(
        PCM_FRONTEND_PATH / "pwa-bootstrap.js",
        media_type="text/javascript",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/pwa-service-worker.js", include_in_schema=False)
def pwa_service_worker():
    return FileResponse(
        PCM_FRONTEND_PATH / "pwa-service-worker.js",
        media_type="text/javascript",
        headers={
            "Cache-Control": "no-cache, no-store, must-revalidate",
            "Service-Worker-Allowed": "/",
        },
    )


@app.get("/api/orin/https/ca.crt", include_in_schema=False)
def https_ca_certificate():
    if not HTTPS_CA_CERT_PATH.exists():
        raise HTTPException(
            status_code=404,
            detail="HTTPS CA certificate has not been generated",
        )
    return FileResponse(
        HTTPS_CA_CERT_PATH,
        media_type="application/x-x509-ca-cert",
        filename="ilona-local-ca.crt",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/frontend-bridge.js", include_in_schema=False)
def frontend_bridge():
    path = PCM_FRONTEND_PATH / "frontend-bridge.js"
    if not path.exists():
        raise HTTPException(status_code=404, detail="frontend bridge not found")
    return FileResponse(
        path,
        media_type="text/javascript",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/pcm-stream-bootstrap.js", include_in_schema=False)
def pcm_stream_bootstrap():
    path = PCM_FRONTEND_PATH / "pcm-stream-bootstrap.js"
    if not path.exists():
        raise HTTPException(status_code=404, detail="PCM bootstrap not found")
    return FileResponse(
        path,
        media_type="text/javascript",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/pcm-player-worklet.js", include_in_schema=False)
def pcm_player_worklet():
    path = PCM_FRONTEND_PATH / "pcm-player-worklet.js"
    if not path.exists():
        raise HTTPException(status_code=404, detail="PCM worklet not found")
    return FileResponse(
        path,
        media_type="text/javascript",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/api/orin/status")
def orin_status():
    return runtime_snapshot()


class LocationSampleInput(BaseModel):
    latitude: float
    longitude: float
    recordedAt: str | float | None = None
    recorded_at: str | float | None = None
    accuracy_m: float | None = None
    speed_mps: float | None = None
    bearing_deg: float | None = None


@app.get("/api/orin/location")
def orin_location():
    return location.status()


@app.post("/api/orin/location")
def receive_location(body: LocationSampleInput):
    payload = body.model_dump(exclude_none=True)
    try:
        status = location.submit(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {
        "ok": True,
        "accepted": status.get("latest_received"),
        "location": status,
    }


@app.post("/api/orin/location/diagnostic")
def receive_location_diagnostic(body: dict[str, Any]):
    return {
        "ok": True,
        "location": location.record_client_diagnostic(body),
    }


@app.get("/api/orin/pico")
def pico_audio_status():
    """인형 스피커(Pico) 연결 상태. 상태머신과 무관한 진단용."""
    return {
        "ok": True,
        "pico": pico_audio.status(),
        "stream": pico_stream.status(),
    }


@app.post("/api/orin/debug/emergency-call")
def debug_emergency_call(number: str | None = None, mode: str | None = None):
    """앱의 통화 인텐트만 따로 시험한다. 졸음을 유발하지 않는다.

    실제 경로는 설정한 개입 횟수에서 자동 발행되지만, 그것을 기다리면 권한
    프롬프트·인텐트·ACK 를 확인하는 데 매번 4단계 개입을 거쳐야 한다.
    """
    control = supervisor.intervention_control
    target = (number or control.emergency_call_number or "").strip()
    if not target:
        raise HTTPException(
            status_code=400,
            detail=(
                "번호가 없습니다. ?number=01012345678 로 주거나 "
                "intervention_control.emergency_call_number 를 설정하세요."
            ),
        )
    resolved_mode = (
        "call" if str(mode or control.emergency_call_mode).lower() == "call" else "dial"
    )
    event = supervisor.record_external_event(
        {
            "type": "emergency_call",
            "phone_number": target,
            "call_id": f"debug-{int(time.time())}",
            "management_session_id": None,
            "intervention_count": None,
            "required_action": None,
            "number": target,
            "label": control.emergency_call_label or None,
            "mode": resolved_mode,
            "source": "debug_endpoint",
            "timestamp": time.time(),
        }
    )
    return {
        "ok": True,
        "call_id": event.get("call_id"),
        "mode": resolved_mode,
        "number_suffix": target[-4:],
        "orin_ws_clients": orin_ws_clients["count"],
    }


# ---------------------------------------------------------------------------
# 시연 큐 (demo mode) - 기본 서비스와 분리된 별도 경로.
#
# 기본값 꺼짐이며, 꺼져 있는 동안 기존 동작은 바이트 단위로 동일하다. 켜면:
#   - 실감지 개입 발화 동결 (level_alert.set_demo_suppression - 관찰 창의
#     pending 이 지도/긴급통화 이벤트까지 자연히 막는다)
#   - 마이크 정지 (keep_playback pause) -> 음성 서버로 나가는 트래픽 0
# 큐 재생은 사전 합성 WAV(assets/demo/)를 인형으로 직접 보낸다. 대사 WAV 가
# 아직 없으면 개입 큐는 기존 레벨 WAV 로 폴백해 타이밍 리허설이 가능하다.
# 운용은 ~/demo_console.sh (터미널 큐 콘솔).

DEMO_ASSET_DIR = PROJECT_ROOT / "assets" / "demo"
_demo_mode_state = {"enabled": False}


class DemoModeInput(BaseModel):
    enabled: bool


def _demo_fallback_paths() -> dict[int, str]:
    return {
        level: str(path) for level, path in level_alert.wav_paths.items()
    }


@app.get("/api/orin/debug/demo")
def demo_mode_status():
    return {
        "ok": True,
        "enabled": _demo_mode_state["enabled"],
        "suppressed_pending": level_alert.demo_suppress_interventions,
        "pico": pico_stream.available(),
        "cues": demo_cues.inventory(DEMO_ASSET_DIR, _demo_fallback_paths()),
    }


@app.post("/api/orin/debug/demo")
def set_demo_mode(body: DemoModeInput):
    if body.enabled:
        level_alert.set_demo_suppression(True)
        phone_pcm.cancel("demo_mode_enabled")
        microphone = edge_voice.pause_listening(keep_playback=True)
        released = None
    else:
        level_alert.set_demo_suppression(False)
        # 시연 중 억제로 pending 에 남은 개입을 해제해 평소 사다리로 복귀.
        released = level_alert.demo_release_suppressed()
        if released is not None:
            supervisor.complete_action(
                int(released.get("level", 0)), "demo_mode_exit"
            )
        microphone = edge_voice.resume_wake()
    _demo_mode_state["enabled"] = bool(body.enabled)
    supervisor.record_external_event(
        {
            "type": "demo_mode_changed",
            "enabled": bool(body.enabled),
            "microphone_controlled": bool(microphone),
            "released_pending": released,
            "timestamp": time.time(),
        }
    )
    return {
        "ok": True,
        "enabled": _demo_mode_state["enabled"],
        "microphone_controlled": bool(microphone),
        "released_pending": released,
    }


@app.post("/api/orin/debug/demo/cue")
def fire_demo_cue(name: str, wait: bool = False):
    cue = demo_cues.CUES_BY_NAME.get(name)
    if cue is None:
        raise HTTPException(status_code=404, detail=f"모르는 큐: {name}")
    path, used_fallback, reason = demo_cues.resolve_wav(
        cue, DEMO_ASSET_DIR, _demo_fallback_paths()
    )
    if path is None:
        return {"ok": False, "cue": name, "reason": reason}
    done = threading.Event()
    queued = pico_stream.play_wav_async(
        path.read_bytes(),
        label=cue.label,
        on_done=done.set,
    )
    if not queued:
        return {"ok": False, "cue": name, "reason": "pico_stream_disabled"}
    waited = done.wait(timeout=20.0) if wait else False
    supervisor.record_external_event(
        {
            "type": "demo_cue_fired",
            "cue": name,
            "scene": cue.scene,
            "label": cue.label,
            "used_fallback": used_fallback,
            "timestamp": time.time(),
        }
    )
    return {
        "ok": True,
        "cue": name,
        "line": cue.line,
        "used_fallback": used_fallback,
        "playback_finished": bool(waited),
    }


@app.post("/api/orin/debug/demo/map")
def fire_demo_map(live: bool = False):
    """시연 큐 6 의 지도 절반 - rest_stop_guidance_started 를 앱으로 발사.

    페이로드는 실제 생산자(intervention_control._rest_stop_guidance_event)와
    같은 필드 구성을 쓴다. /ws/orin 은 타입 필터가 없어 그대로 앱에 도착하고,
    guidance_id 를 매번 새로 만들어 앱의 dedupe 에 걸리지 않는다.
    """
    # 시연은 고정 목적지를 쓴다 - GPS·EC2 추천 사슬을 통째로 뺀다. 그 사슬은
    # stale 추천·EC2 장애로 blocked 가 될 수 있는데, 시연에서 지도가 안 뜨는
    # 것은 곧 실패다. live=true 로 부르면 실제 추천 경로를 쓴다.
    if live:
        snapshot = _rest_area_snapshot()
        navigation = {"allowed": False, "blocked_reason": "rest_area_missing"}
        rest_area_diag = None
        if isinstance(snapshot, dict):
            rest_area_diag = dict(snapshot)
            lifted = rest_area_diag.pop("navigation", None)
            if isinstance(lifted, dict):
                navigation = lifted
    else:
        navigation = demo_cues.fixed_navigation()
        rest_area_diag = {"available": True, "source": "demo_fixed"}
    event = supervisor.record_external_event(
        {
            "type": "rest_stop_guidance_started",
            "guidance_id": f"guidance-demo-{time.time_ns()}",
            "management_session_id": 0,
            "intervention_index": 3,
            "required_action": "STRONG_REST_RECOMMENDATION",
            "source": "demo_console",
            "navigation": navigation,
            "rest_area": rest_area_diag,
        }
    )
    return {
        "ok": bool(navigation.get("allowed")),
        "navigation": navigation,
        "orin_ws_clients": orin_ws_clients["count"],
        "guidance_id": event.get("guidance_id"),
    }


@app.post("/api/orin/debug/demo/call")
def fire_demo_emergency_call():
    """시연 큐 - 긴급 전화. 실서비스 4차 개입과 같은 이벤트를 쏜다.

    앱 계약(2026-08-09): type="emergency_call", phone_number 하나면 발신한다.
    """
    control = supervisor.intervention_control
    number = (control.emergency_call_number or "").strip()
    if not number:
        return {"ok": False, "reason": "emergency_call_number_not_configured"}
    supervisor.record_external_event(
        {
            "type": "emergency_call",
            "phone_number": number,
            # 앱이 call_id 로 중복 실행을 막는다. 초 단위면 연타할 때 같은
            # id 가 나와 두 번째부터 조용히 무시된다 - 시연 리허설에서
            # "왜 안 걸리지"로 오해할 자리다. ns 단위로 매번 새로 만든다.
            "call_id": f"call-demo-{time.time_ns()}",
            "intervention_count": control.emergency_call_index,
            "required_action": "REST_STOP_GUIDANCE",
            "number": number,
            "label": control.emergency_call_label or None,
            "mode": control.emergency_call_mode,
            "source": "demo_console",
        }
    )
    return {
        "ok": True,
        "number_suffix": number[-4:],
        "orin_ws_clients": orin_ws_clients["count"],
    }


@app.post("/api/orin/debug/demo/stop")
def stop_demo_playback():
    phone_pcm.cancel("demo_stop")
    stopped = pico_audio.stop()
    return {"ok": True, "pico_stopped": bool(stopped)}


@app.post("/api/orin/pico/volume")
def pico_volume(level: float):
    """인형 스피커 음량을 재시작 없이 조절한다. 1.0이 원본.

    시연 중 귀로 맞춰야 하는 값이라 런타임 토글로 둔다. 증폭은 int16을 넘겨
    클리핑되므로 1.0 이상은 1.0으로 잘린다 - 더 키우려면 MAX98357A의 GAIN 핀을
    GND에 물려 12dB로 올린다(미연결은 9dB).
    """
    from src.orin.pico_audio import _clamp_volume

    applied = _clamp_volume(level)
    pico_audio.volume = applied
    supervisor.record_external_event(
        {
            "type": "pico_volume_changed",
            "requested": level,
            "applied": applied,
            "timestamp": time.time(),
        }
    )
    return {"ok": True, "volume": applied, "requested": level}


@app.post("/api/orin/pico/stream")
def pico_stream_toggle(
    enabled: bool | None = None, mute_phone: bool | None = None
):
    """음성 출력을 인형 스피커로 넘기거나 되돌린다.

    시연 중에 재시작 없이 폰 경로로 되돌릴 수 있어야 하므로 런타임 토글로 둔다.
    끌 때는 진행 중인 스트림을 정리해서 직렬 잠금을 남기지 않는다.
    """
    if enabled is not None:
        pico_stream.enabled = bool(enabled)
        if not pico_stream.enabled:
            pico_stream.cancel_active("pico_stream_disabled")
    if mute_phone is not None:
        pico_stream.mute_phone = bool(mute_phone)
    status = pico_stream.status()
    supervisor.record_external_event({"type": "pico_stream_toggled", **status})
    return {"ok": True, "stream": status}


@app.post("/api/orin/pico/test-stream")
def pico_stream_self_test(level: int = 1):
    """경고 WAV를 서버 흉내로 허브에 흘려보내 스트리밍 배선 전체를 검증한다.

    `/pico/test`는 완성 클립을 직접 밀어넣어 하드웨어만 본다. 이 경로는
    PhonePcmStreamHub를 통과하므로 구독자 팬아웃, 폰 청크 억제, 리샘플링,
    writer 스레드, PLAY_START(total=0)까지 실제 대화와 같은 길을 지나간다.
    """
    from src.orin.pico_audio import wav_to_pcm

    path = level_alert.wav_paths.get(int(level))
    if path is None or not Path(path).is_file():
        raise HTTPException(
            status_code=404, detail=f"level{level} WAV를 찾을 수 없습니다."
        )
    if not pico_stream.enabled:
        raise HTTPException(
            status_code=409,
            detail=(
                "pico_stream이 꺼져 있습니다. "
                "POST /api/orin/pico/stream?enabled=true 로 먼저 켜세요."
            ),
        )

    pcm, rate = wav_to_pcm(Path(path).read_bytes())
    stream_id = f"pico-selftest-{int(time.time() * 1000)}"
    common = {
        "stream_id": stream_id,
        "utterance_id": stream_id,
        "generation_id": 0,
        "audio_version": 0,
    }
    phone_pcm.start(
        {**common, "sample_rate": rate, "channels": 1, "sample_format": "s16le"}
    )
    # 서버는 TTS가 만드는 대로 보낸다. 한 번에 몰아 넣으면 큐만 채우고 실제
    # 타이밍을 검증하지 못하므로 32ms 분량씩 실시간 속도로 흘린다.
    step = max(2, (rate * 2 * 32) // 1000)
    started = time.monotonic()
    for index, offset in enumerate(range(0, len(pcm), step)):
        due = started + (offset / (rate * 2))
        delay = due - time.monotonic()
        if delay > 0:
            time.sleep(delay)
        phone_pcm.chunk(
            pcm[offset : offset + step], **common, sequence=index
        )
    phone_pcm.end(dict(common))

    # writer 스레드가 PLAY_DONE까지 마칠 시간을 준다.
    deadline = time.monotonic() + 6.0
    while time.monotonic() < deadline:
        if pico_stream.status()["active_stream_id"] is None:
            break
        time.sleep(0.05)

    return {
        "ok": True,
        "level": int(level),
        "stream_id": stream_id,
        "pcm_bytes": len(pcm),
        "sample_rate": rate,
        "stream": pico_stream.status(),
    }


@app.post("/api/orin/pico/test")
def pico_audio_test(level: int = 1):
    """경고 WAV 하나를 Pico로 보내본다.

    졸음을 유발하지 않고 하드웨어만 검증하기 위한 경로다. 실패해도 예외를 던지지
    않고 이유를 돌려주므로, 권한/케이블/펌웨어 중 무엇이 막고 있는지 바로 보인다.
    """
    # level_alert가 ILONA_LEVEL*_WAV를 이미 해석해 두었으니 그것을 쓴다.
    path = level_alert.wav_paths.get(int(level))
    if path is None or not Path(path).is_file():
        raise HTTPException(
            status_code=404, detail=f"level{level} WAV를 찾을 수 없습니다."
        )
    # 레벨 경고 WAV 시험이므로 LED 도 경고(점멸)로 - 육안 검증 겸용.
    result = pico_audio.play_wav(
        Path(path).read_bytes(), led_mode=LED_MODE_WARNING
    )
    supervisor.record_external_event(
        {"type": "pico_audio_test", "level": int(level), **result.as_event()}
    )
    return {"ok": result.ok, "result": result.as_event(), "level": int(level)}


@app.post("/api/orin/app-bridge")
def receive_app_bridge_diagnostic(body: dict[str, Any]):
    """Record whether the phone app's JS bridge and service are actually live.

    Without this, a missing navigation launch is indistinguishable between "the
    app was never installed on this page", "startMonitoring failed" and "the
    service is up but never opened /ws/orin". The web can only report the first
    two; the third shows up as a WebView-only user agent on /ws/orin.
    """
    payload = {
        "type": "app_bridge_reported",
        "bridge_available": bool(body.get("bridge_available")),
        "monitoring_state": body.get("monitoring_state"),
        "started_session_id": body.get("started_session_id"),
        "start_called": body.get("start_called"),
        "error": body.get("error"),
        "page": body.get("page"),
        "timestamp": time.time(),
    }
    return {"ok": True, "recorded": supervisor.record_external_event(payload)}


@app.post("/api/orin/rest-area/test")
def test_rest_area_recommendations():
    """Start a 15-second Gyeongbu Expressway southbound GPS simulation."""
    simulation = location.start_test_route()
    return {
        "ok": True,
        "simulation": simulation,
        "location": location.status(),
    }


@app.get("/api/orin/rest-area/test")
def rest_area_test_status():
    """Return progress and recommendation output for the explicit test route."""
    return {
        "ok": True,
        "simulation": location.test_simulation_status(),
        "location": location.status(),
    }


def location_routes_summary() -> list[dict[str, Any]]:
    summary = []
    for route_id, route in TEST_ROUTES.items():
        samples = build_test_route_samples({**route, "interval_sec": 1.0})
        summary.append(
            {
                "route_id": route_id,
                "route_name": route["route_name"],
                "speed_kmh": round(float(route["speed_mps"]) * 3.6, 1),
                "samples_at_1hz": len(samples),
                "default_run_sec": route.get("default_run_sec") or len(samples),
                "loop": bool(route.get("loop")),
            }
        )
    return summary


@app.post("/api/orin/gps-sim/start")
def start_gps_simulation(
    route: str = "cheonan",
    duration_sec: float | None = None,
    interval_sec: float = 1.0,
    loop: bool | None = None,
):
    """Replay a recorded highway route at 1 Hz for a full demo session.

    Defaults to ten minutes of Gyeongbu Expressway southbound coordinates
    through Cheonan, wrapping to the first coordinate if the run outlives them.
    """

    try:
        simulation = location.start_test_route(
            route_id=route,
            duration_sec=duration_sec,
            interval_sec=interval_sec,
            loop=loop,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "ok": True,
        "simulation": simulation,
        "location": location.status(),
    }


@app.post("/api/orin/gps-sim/arrival")
def jump_gps_simulation_to_arrival():
    """Stop the replay and place the vehicle at the service-area entrance."""
    simulation = location.jump_to_arrival()
    return {
        "ok": True,
        "simulation": simulation,
        "note": (
            "진입 구간 재생을 시작했습니다. 서버 추천 스냅샷은 최대 30초 뒤에 "
            "갱신됩니다."
        ),
        "location": location.status(),
    }


@app.post("/api/orin/gps-sim/stop")
def stop_gps_simulation():
    return {
        "ok": True,
        "simulation": location.stop_test_route(),
        "location": location.status(),
    }


@app.get("/api/orin/gps-sim")
def gps_simulation_status():
    return {
        "ok": True,
        "routes": location_routes_summary(),
        "simulation": location.test_simulation_status(),
        "location": location.status(),
    }


@app.get("/api/orin/performance")
def orin_performance():
    snapshot = runtime_snapshot()
    return {
        "captured_at_epoch": time.time(),
        "environment": {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": sys.version.split()[0],
            "opencv": cv2.__version__,
            "mediapipe": mp.__version__,
            "camera_source": CAMERA_SOURCE,
            "policy_path": str(POLICY_PATH),
            "supervisor_poll_interval_ms": round(supervisor.poll_interval * 1000, 3),
            "phone_snapshot_interval_ms": 200,
            "monitoring_video_enabled": snapshot["pipeline"]["monitoring_video_enabled"],
        },
        "pipeline": snapshot["pipeline"]["performance"],
        "hand_tracking": snapshot["pipeline"].get("hand_tracking"),
        "supervisor": snapshot["performance"],
        "voice": snapshot["voice"].get("mic_callback_to_send"),
        "wake_voice": snapshot["wake_voice"],
        "phone_audio": snapshot["phone_audio"],
        "voice_latency": snapshot["voice_latency"],
        "location": snapshot["location"],
    }


@app.post("/api/orin/state/reset")
def reset_orin_state():
    supervisor.reset()
    return {"ok": True, "intervention": supervisor.snapshot()["intervention"]}


@app.post("/api/orin/policy/reload")
def reload_orin_policy():
    supervisor.reload_policy()
    return {"ok": True, "intervention": supervisor.snapshot()["intervention"]}


class DebugRiskInput(BaseModel):
    risk_level: int | None


class ManualVoiceInput(BaseModel):
    enabled: bool


class ConversationInput(BaseModel):
    enabled: bool


class ConversationContextInput(BaseModel):
    drowsiness_context: dict[str, Any] | None = None


@app.post("/api/orin/debug/risk")
def set_debug_risk(body: DebugRiskInput):
    if not DEBUG_OVERRIDE_ENABLED:
        raise HTTPException(status_code=403, detail="ILONA_DEBUG_RISK_OVERRIDE=1일 때만 사용할 수 있습니다.")
    if body.risk_level is not None and body.risk_level not in {0, 1, 2, 3}:
        raise HTTPException(status_code=422, detail="risk_level은 0~3 또는 null이어야 합니다.")
    global _debug_risk_level
    with _debug_lock:
        _debug_risk_level = body.risk_level
    return {"ok": True, "risk_level": _debug_risk_level}


@app.post("/api/orin/voice/manual")
def set_manual_voice(body: ManualVoiceInput):
    return {"ok": True, "voice": supervisor.set_manual_voice(body.enabled)}


@app.post("/api/orin/conversation")
def set_conversation(body: ConversationInput):
    if not body.enabled:
        phone_pcm.cancel("conversation_stopped")
    result = conversation.set_enabled(body.enabled)
    if not result.get("ok"):
        raise HTTPException(status_code=503, detail=result)
    return result


@app.post("/api/orin/conversation/context")
def set_conversation_context(body: ConversationContextInput):
    context = deepcopy(body.drowsiness_context)
    if context is not None:
        for key in ("model_level", "accepted_level", "risk_level"):
            if key not in context:
                continue
            try:
                level = int(context[key])
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=422,
                    detail=f"{key}은 0~3이어야 합니다.",
                ) from exc
            if level not in {0, 1, 2, 3}:
                raise HTTPException(
                    status_code=422,
                    detail=f"{key}은 0~3이어야 합니다.",
                )
            context[key] = level
        for key in (
            "management_session_id",
            "intervention_count",
            "recovery_clear_count",
        ):
            if key not in context:
                continue
            try:
                value = int(context[key])
            except (TypeError, ValueError) as exc:
                raise HTTPException(
                    status_code=422,
                    detail=f"{key}은 0 이상의 정수여야 합니다.",
                ) from exc
            if value < 0:
                raise HTTPException(
                    status_code=422,
                    detail=f"{key}은 0 이상의 정수여야 합니다.",
                )
            context[key] = value
        if "management_active" in context:
            context["management_active"] = bool(
                context["management_active"]
            )
        if "required_action" in context:
            allowed_actions = {
                "INITIAL_ALERT",
                "DIRECT_REMINDER",
                "STRONG_REST_RECOMMENDATION",
                "REST_STOP_GUIDANCE",
            }
            action = str(context["required_action"])
            if action not in allowed_actions:
                raise HTTPException(
                    status_code=422,
                    detail="required_action 값이 지원되지 않습니다.",
                )
            context["required_action"] = action
        context["schema_version"] = 2
        context["source"] = "conversation_test_override"
        context["captured_at"] = time.time()
    return {
        "ok": True,
        "conversation": conversation.set_drowsiness_context(context),
    }


@app.get("/conversation", include_in_schema=False)
def conversation_ui():
    return FileResponse(
        PROJECT_ROOT / "conversation_ui.html",
        media_type="text/html",
        headers={"Cache-Control": "no-store"},
    )


@app.post("/api/orin/debug/level1-warning")
def test_level1_warning():
    """Play the configured warning and open one forced voice turn.

    This baseline endpoint intentionally works regardless of the current model
    level so the audio/listen/server path can be tested independently.
    """
    voice_status = edge_voice.status()
    if not voice_status.get("running"):
        raise HTTPException(
            status_code=503,
            detail={
                "reason": "edge_voice_process_unavailable",
                "error": voice_status.get("error"),
                "python": voice_status.get("python"),
                "server_url": voice_status.get("server_url"),
            },
        )
    result = level_alert.trigger(
        source="debug_endpoint",
        force=True,
        allow_any_state=True,
    )
    if not result.get("ok"):
        raise HTTPException(status_code=503, detail=result)
    return result


def _verify_edge_voice_callback(request: Request) -> None:
    supplied = request.headers.get("X-Ilona-Token", "")
    if not secrets.compare_digest(supplied, EDGE_VOICE_CALLBACK_TOKEN):
        raise HTTPException(status_code=403, detail="invalid edge voice callback token")


@app.post("/api/orin/edge-voice/event")
async def edge_voice_event(request: Request):
    _verify_edge_voice_callback(request)
    payload = await request.json()
    if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
        raise HTTPException(status_code=422, detail="voice event type is required")
    payload.setdefault("timestamp", time.time())
    payload = conversation.annotate_edge_event(payload)
    edge_voice.note_event(payload)
    voice_latency.note_edge_event(payload)
    event = supervisor.record_external_event(payload)
    return {"ok": True, "event_id": event["event_id"]}


def _optional_float_header(request: Request, name: str) -> float | None:
    raw_value = request.headers.get(name)
    if raw_value is None:
        return None
    try:
        return float(raw_value)
    except ValueError:
        return None


def _optional_int_header(request: Request, name: str) -> int | None:
    raw_value = request.headers.get(name)
    if raw_value is None:
        return None
    try:
        return int(raw_value)
    except ValueError:
        return None


def _require_pcm_reply_enabled() -> None:
    if not PCM_REPLY_ENABLED:
        raise HTTPException(
            status_code=409,
            detail="PCM reply streaming is disabled; use complete WAV mode",
        )


@app.post("/api/orin/edge-voice/stream/start")
async def edge_voice_stream_start(request: Request):
    _verify_edge_voice_callback(request)
    _require_pcm_reply_enabled()
    payload = await request.json()
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="stream metadata is required")
    latency_payload = {
        "trace_id": payload.get("trace_id"),
        "utterance_end_monotonic_ns": payload.get(
            "utterance_end_monotonic_ns"
        ),
        "vad_end_confirmation_ms": payload.get(
            "vad_end_confirmation_ms"
        ),
        "preprocess_ms": 0.0,
        "multipart_build_ms": 0.0,
        "end_to_request_start_ms": payload.get(
            "soft_endpoint_to_request_ms", 0.0
        ),
        "http_ttfb_ms": 0.0,
        "http_response_download_ms": 0.0,
        "server_roundtrip_ms": payload.get("server_roundtrip_ms", 0.0),
        "end_to_server_response_ms": None,
        "server_timing": payload.get("timing_ms"),
        "hard_endpoint_to_stt_final_ms": (
            payload.get("timing_ms", {}).get(
                "hard_endpoint_to_stt_final"
            )
            if isinstance(payload.get("timing_ms"), dict)
            else None
        ),
        "hard_endpoint_to_reply_ms": payload.get(
            "hard_endpoint_to_reply_ms"
        ),
        "last_pcm_to_reply_ms": payload.get("last_pcm_to_reply_ms"),
    }
    request_kind = str(payload.get("request_kind") or "voice_turn")
    dynamic_intervention = request_kind in _DYNAMIC_REQUEST_KINDS
    event = supervisor.record_external_event(
        {
            "type": "voice_pcm_phone_queued",
            "stream_id": payload.get("stream_id"),
            "utterance_id": payload.get("utterance_id"),
            "generation_id": payload.get("generation_id"),
            "audio_version": payload.get("audio_version"),
            "sample_rate": payload.get("sample_rate"),
            "channels": payload.get("channels"),
            "sample_format": payload.get("sample_format"),
            "phone_interrupt": True,
            "request_kind": request_kind,
            "request_id": payload.get("request_id"),
            "management_session_id": payload.get(
                "management_session_id"
            ),
            "action_generation_id": payload.get(
                "action_generation_id"
            ),
            "intervention_index": payload.get("intervention_index"),
            "required_action": payload.get("required_action"),
            "audio_level": payload.get("audio_level"),
            **latency_payload,
            "timestamp": time.time(),
        }
    )
    if dynamic_intervention:
        request_id = str(
            payload.get("request_id")
            or payload.get("utterance_id")
            or ""
        )
        bound = level_alert.accept_dynamic_reply(
            request_id=request_id,
            phone_event_id=int(event["event_id"]),
        )
        if bound is None:
            raise HTTPException(
                status_code=409,
                detail="stale or unknown intervention response",
            )
    queued_trace = voice_latency.phone_queued(
        int(event["event_id"]),
        latency_payload,
    )
    context = queued_trace if isinstance(queued_trace, dict) else {}
    payload.update(
        {
            "event_id": int(event["event_id"]),
            "kind": (
                "intervention_dynamic"
                if dynamic_intervention
                else "voice_reply"
            ),
            "interrupt": True,
            "initial_buffer_ms": int(
                os.environ.get("ILONA_PCM_INITIAL_BUFFER_MS", "150")
            ),
            "conversation_session_id": context.get(
                "conversation_session_id"
            ),
            "conversation_turn_index": context.get(
                "conversation_turn_index"
            ),
        }
    )
    try:
        metadata = phone_pcm.start(payload)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if not dynamic_intervention:
        conversation.expect_reply_delivery(
            event_id=int(event["event_id"]),
            session_id=payload.get("conversation_session_id"),
            turn_index=payload.get("conversation_turn_index"),
            retry=lambda: False,
        )
    return {
        "ok": True,
        **metadata,
        "connected_clients": phone_pcm.status()["connected_clients"],
    }


@app.post("/api/orin/edge-voice/stream/chunk")
async def edge_voice_stream_chunk(request: Request):
    _verify_edge_voice_callback(request)
    _require_pcm_reply_enabled()
    pcm = await request.body()
    if len(pcm) > 1024 * 1024:
        phone_pcm.cancel("pcm_chunk_exceeds_1_mib")
        raise HTTPException(status_code=413, detail="PCM chunk exceeds 1 MiB")
    try:
        metadata = phone_pcm.chunk(
            pcm,
            stream_id=request.headers.get("X-Voice-Stream-Id", ""),
            utterance_id=request.headers.get("X-Voice-Utterance-Id", ""),
            generation_id=int(
                request.headers.get("X-Voice-Generation-Id", "0")
            ),
            audio_version=int(
                request.headers.get("X-Voice-Audio-Version", "0")
            ),
            sequence=int(
                request.headers.get("X-Voice-Chunk-Sequence", "-1")
            ),
        )
    except (TypeError, ValueError) as exc:
        phone_pcm.cancel(f"pcm_integrity_error:{exc}")
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if metadata["sequence"] == 0:
        supervisor.record_external_event(
            {
                "type": "orin_first_pcm_chunk_received",
                **metadata,
                "timestamp": time.time(),
            }
        )
    return {"ok": True, **metadata}


@app.post("/api/orin/edge-voice/stream/end")
async def edge_voice_stream_end(request: Request):
    _verify_edge_voice_callback(request)
    _require_pcm_reply_enabled()
    payload = await request.json()
    try:
        metadata = phone_pcm.end(payload)
    except (TypeError, ValueError) as exc:
        phone_pcm.cancel(f"pcm_end_integrity_error:{exc}")
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    supervisor.record_external_event(
        {
            "type": "voice_pcm_reply_ended",
            "stream_id": metadata.get("stream_id"),
            "audio_event_id": metadata.get("event_id"),
            "total_bytes": metadata.get("total_bytes"),
            "total_chunks": metadata.get("total_chunks"),
            "timestamp": time.time(),
        }
    )
    return {"ok": True, **metadata}


@app.post("/api/orin/edge-voice/stream/cancel")
async def edge_voice_stream_cancel(request: Request):
    _verify_edge_voice_callback(request)
    _require_pcm_reply_enabled()
    payload = await request.json()
    cancelled = phone_pcm.cancel(
        str(payload.get("reason", "edge_cancelled")),
        stream_id=payload.get("stream_id"),
    )
    return {"ok": True, "cancelled": cancelled}


@app.post("/api/orin/edge-voice/reply")
async def edge_voice_reply(request: Request):
    _verify_edge_voice_callback(request)
    wav_bytes = await request.body()
    if len(wav_bytes) > 32 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="voice reply exceeds 32 MiB")
    if len(wav_bytes) < 12 or wav_bytes[:4] != b"RIFF" or wav_bytes[8:12] != b"WAVE":
        raise HTTPException(status_code=422, detail="voice reply is not a RIFF/WAVE file")
    trace_id = request.headers.get("X-Voice-Trace-Id") or None
    latency_payload = {
        "trace_id": trace_id,
        "utterance_end_monotonic_ns": _optional_int_header(
            request, "X-Voice-Utterance-End-Monotonic-Ns"
        ),
        "vad_end_confirmation_ms": _optional_float_header(
            request, "X-Voice-Vad-End-Confirmation-Ms"
        ),
        "preprocess_ms": _optional_float_header(
            request, "X-Voice-Preprocess-Ms"
        ),
        "multipart_build_ms": _optional_float_header(
            request, "X-Voice-Multipart-Build-Ms"
        ),
        "end_to_request_start_ms": _optional_float_header(
            request, "X-Voice-End-To-Request-Ms"
        ),
        "http_ttfb_ms": _optional_float_header(
            request, "X-Voice-Http-Ttfb-Ms"
        ),
        "http_response_download_ms": _optional_float_header(
            request, "X-Voice-Http-Download-Ms"
        ),
        "server_roundtrip_ms": _optional_float_header(
            request, "X-Voice-Roundtrip-Ms"
        ),
        "end_to_server_response_ms": _optional_float_header(
            request, "X-Voice-End-To-Response-Ms"
        ),
        "server_timing": request.headers.get("X-Voice-Server-Timing"),
        "hard_endpoint_to_stt_final_ms": _optional_float_header(
            request, "X-Voice-Hard-Endpoint-To-STT-Final-Ms"
        ),
        "hard_endpoint_to_reply_ms": _optional_float_header(
            request, "X-Voice-Hard-Endpoint-To-Reply-Ms"
        ),
        "last_pcm_to_reply_ms": _optional_float_header(
            request, "X-Voice-Last-PCM-To-Reply-Ms"
        ),
    }
    server_roundtrip_ms = latency_payload["server_roundtrip_ms"]
    request_kind = str(
        request.headers.get("X-Voice-Request-Kind") or "voice_turn"
    )
    dynamic_intervention = request_kind in _DYNAMIC_REQUEST_KINDS
    dynamic_fields = {
        "request_kind": request_kind,
        "request_id": request.headers.get("X-Voice-Request-Id"),
        "management_session_id": _optional_int_header(
            request, "X-Voice-Management-Session-Id"
        ),
        "action_generation_id": _optional_int_header(
            request, "X-Voice-Action-Generation-Id"
        ),
        "intervention_index": _optional_int_header(
            request, "X-Voice-Intervention-Index"
        ),
        "required_action": request.headers.get(
            "X-Voice-Required-Action"
        ),
        "audio_level": _optional_int_header(
            request, "X-Voice-Audio-Level"
        ),
    }
    event = supervisor.record_external_event(
        {
            "type": "voice_reply_phone_queued",
            "bytes": len(wav_bytes),
            "phone_interrupt": True,
            "phone_queue_policy": "replace_same_kind",
            **dynamic_fields,
            **latency_payload,
            "timestamp": time.time(),
        }
    )
    if dynamic_intervention:
        bound = level_alert.accept_dynamic_reply(
            request_id=str(dynamic_fields["request_id"] or ""),
            phone_event_id=int(event["event_id"]),
        )
        if bound is None:
            raise HTTPException(
                status_code=409,
                detail="stale or unknown intervention response",
            )
    queued_trace = voice_latency.phone_queued(
        int(event["event_id"]),
        latency_payload,
    )
    conversation_context = (
        queued_trace if isinstance(queued_trace, dict) else {}
    )
    conversation_session_id = conversation_context.get(
        "conversation_session_id"
    )
    conversation_turn_index = conversation_context.get(
        "conversation_turn_index"
    )

    def publish_reply(delivery_attempt: int) -> dict:
        # 라우터를 거친다. 인형이 출력을 잡고 있으면 폰으로 나가지 않는다.
        return warning_audio.publish(
            wav_bytes,
            event_id=int(event["event_id"]),
            server_roundtrip_ms=server_roundtrip_ms,
            trace_id=trace_id,
            kind=(
                "intervention_dynamic"
                if dynamic_intervention
                else "voice_reply"
            ),
            priority=10,
            interrupt=True,
            queue_policy="replace_same_kind",
            conversation_session_id=conversation_session_id,
            conversation_turn_index=conversation_turn_index,
            delivery_attempt=delivery_attempt,
        )

    metadata = publish_reply(1)
    if not dynamic_intervention:
        conversation.expect_reply_delivery(
            event_id=int(event["event_id"]),
            session_id=conversation_session_id,
            turn_index=conversation_turn_index,
            retry=lambda: bool(
                publish_reply(2).get("delivered_clients", 0)
            ),
        )
    return {
        "ok": True,
        **metadata,
        "connected_clients": phone_audio.status()["connected_clients"],
    }


@app.get("/api/orin/voice/latest.wav")
def latest_voice_reply():
    latest = phone_audio.latest()
    if latest is None:
        raise HTTPException(status_code=404, detail="no voice reply received")
    metadata, wav_bytes = latest
    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={
            "Cache-Control": "no-store",
            "X-Voice-Reply-Id": str(metadata["reply_id"]),
        },
    )


@app.websocket("/ws/audio")
async def ws_audio(websocket: WebSocket):
    await websocket.accept()
    queue: asyncio.Queue[tuple[dict, bytes]] = asyncio.Queue(maxsize=4)
    loop = asyncio.get_running_loop()

    def enqueue(metadata: dict, wav_bytes: bytes) -> None:
        def put_nowait() -> None:
            retained: list[tuple[dict, bytes]] = []
            dropped: list[dict] = []
            while not queue.empty():
                pending_metadata, pending_wav = queue.get_nowait()
                if phone_audio.replaces_pending(
                    pending_metadata,
                    metadata,
                ):
                    dropped.append(pending_metadata)
                else:
                    retained.append((pending_metadata, pending_wav))
            for pending in retained:
                queue.put_nowait(pending)
            if queue.full():
                dropped_metadata, _ = queue.get_nowait()
                dropped.append(dropped_metadata)
            queue.put_nowait((metadata, wav_bytes))
            for dropped_metadata in dropped:
                supervisor.record_external_event(
                    {
                        "type": "phone_audio_pending_replaced",
                        "dropped_event_id": dropped_metadata.get("event_id"),
                        "dropped_reply_id": dropped_metadata.get("reply_id"),
                        "replacement_event_id": metadata.get("event_id"),
                        "replacement_reply_id": metadata.get("reply_id"),
                        "kind": metadata.get("kind"),
                        "timestamp": time.time(),
                    }
                )

        loop.call_soon_threadsafe(put_nowait)

    unsubscribe = phone_audio.subscribe(enqueue)
    supervisor.record_external_event(
        {
            "type": "phone_audio_websocket_connected",
            "client": (
                f"{websocket.client.host}:{websocket.client.port}"
                if websocket.client
                else None
            ),
            "connected_clients": phone_audio.status()["connected_clients"],
            "timestamp": time.time(),
        }
    )

    async def sender() -> None:
        try:
            await websocket.send_json({"type": "audio_ready"})
            while True:
                metadata, wav_bytes = await queue.get()
                await websocket.send_json(metadata)
                await websocket.send_bytes(wav_bytes)
        except (WebSocketDisconnect, RuntimeError):
            return

    async def receiver() -> None:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                return

    try:
        sender_task = asyncio.create_task(sender())
        receiver_task = asyncio.create_task(receiver())
        done, pending = await asyncio.wait(
            {sender_task, receiver_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        for task in done:
            task.result()
    except WebSocketDisconnect:
        pass
    finally:
        unsubscribe()
        supervisor.record_external_event(
            {
                "type": "phone_audio_websocket_disconnected",
                "client": (
                    f"{websocket.client.host}:{websocket.client.port}"
                    if websocket.client
                    else None
                ),
                "connected_clients": phone_audio.status()[
                    "connected_clients"
                ],
                "timestamp": time.time(),
            }
        )


def _playback_started_lifecycle(event_id: int, audio_kind: str) -> None:
    """재생이 시작됐음을 상태머신에 알린다.

    폰이 보고하던 `audio_started`/`pcm_stream_play_started` 처리에서 뽑아냈다.
    출력이 인형 스피커로 가면 폰은 아무것도 재생하지 않으므로 이 신호를 낼 수
    없다. 두 경로가 같은 함수를 쓰지 않으면 한쪽만 조용히 낡는다.
    """
    if audio_kind.startswith("level") and audio_kind.endswith("_warning"):
        try:
            warning_level = int(
                audio_kind.removeprefix("level").removesuffix("_warning")
            )
        except ValueError:
            warning_level = 0
        if warning_level in {1, 2, 3}:
            supervisor.start_action(
                level=warning_level,
                warning_event_id=event_id,
                generation_id=None,
            )
        return
    if audio_kind == "intervention_dynamic":
        context = level_alert.dynamic_playback_started(event_id)
        if context is not None:
            supervisor.start_action(
                level=int(context.get("audio_level") or 2),
                warning_event_id=event_id,
                generation_id=context.get("action_generation_id"),
                management_session_id=context.get("management_session_id"),
                required_action=context.get("required_action"),
                intervention_index=context.get("intervention_index"),
            )


def _playback_ended_lifecycle(
    event_id: int,
    audio_kind: str,
    *,
    interrupted: bool = False,
    source: str = "phone_audio_ended",
) -> None:
    """재생이 끝났음을 알려 개입을 확정하고 다음 관찰 창을 연다."""
    if audio_kind == "intervention_dynamic":
        level_alert.dynamic_audio_ended(
            event_id,
            interrupted=interrupted,
            source=(
                "pico_dynamic_play_done"
                if source == "pico_play_done"
                else "phone_dynamic_audio_ended"
            ),
        )
        return
    if interrupted:
        return
    level_alert.audio_ended(event_id, source=source)
    if audio_kind == "voice_reply":
        conversation.reply_ended(event_id=event_id, interrupted=False)


def _report_pico_playback(
    phase: str, metadata: dict, *, interrupted: bool = False
) -> None:
    """인형 스피커의 재생 경계를 폰과 동일한 생명주기로 흘려보낸다."""
    try:
        event_id = int(metadata.get("event_id", -1))
    except (TypeError, ValueError):
        return
    if event_id < 0:
        return
    audio_kind = str(metadata.get("kind") or "voice_reply")
    supervisor.record_external_event(
        {
            "type": f"pico_playback_{phase}",
            "audio_event_id": event_id,
            "kind": audio_kind,
            "interrupted": bool(interrupted),
            "timestamp": time.time(),
        }
    )
    if phase == "started":
        # 인형이 말하는 동안 마이크를 닫는다.
        #
        # 예전에는 응답이 폰에서 났다. 마이크(Orin USB 웹캠)와 물리적으로 떨어져
        # 있어 자기 목소리를 들을 일이 없었다. 인형으로 옮기면서 스피커가 마이크
        # 바로 옆에 오게 됐고, NO_WAKE(항상 듣기)까지 겹쳐 에코 루프가 생겼다.
        # 실측 2026-08-07 14:55 — 4턴 연속으로 자기 말에 답했다:
        #   답  "응, 우리가 할 수 있는 만큼만 하자."
        #   들음 "할 수 있는 만큼만 하자"
        #   답  "응, 할 수 있는 만큼만 해."
        #   들음 "저는 만큼만 해!"
        #
        # 경고 경로는 level_alert._deliver() 가 이미 멈추지만 대화 응답은
        # 아무도 멈추지 않았다. 재생 종료 후 복귀는 기존 경로가 담당한다:
        #   경고      -> _finish_warning -> 후속 청취
        #   대화 응답 -> conversation.reply_ended -> _request_listen
        # keep_playback=True 가 없으면 capture 가 이 pause 를 경고 선점으로
        # 보고 cancel_active(include_committed=True) 를 실행한다 — 즉 방금
        # 재생을 시작한 바로 그 응답 스트림을 끊는다. wav_complete 시절에는
        # 응답이 이미 통째로 넘어와 있어 티가 안 났지만, pcm_stream 은 아직
        # capture 를 지나는 중이라 실제로 무음이 됐다(2026-08-08 실측:
        # 시작 98ms 만에 취소, received_chunks=0, 4턴 연속).
        if pico_stream.owns_playback():
            edge_voice.pause_listening(keep_playback=True)

        # 폰의 `audio_ack` 처리와 같은 단계를 밟는다. 이걸 빼면 대화 배달
        # 감시견(delivery_ack_timeout_sec 1.0초)이 폰 ACK를 기다리다 재전송해서
        # 같은 답변이 인형에서 두 번 나온다(실측 event_id 645/727/882/1369,
        # 간격 3.1~4.0초). 폰이 음소거된 동안 그 ACK는 영원히 오지 않는다.
        # note_turn_completed는 `_pending_reply_event_id`도 설정하므로
        # 이것 없이는 reply_ended()가 거부되어 대화 턴이 끝나지 않는다.
        supervisor.record_phone_ack(event_id, "audio_scheduled")
        latency_record = voice_latency.phone_stage(
            event_id,
            "phone_play_started",
            {
                # 인형은 폰의 큐/디코드 단계가 없다. 실제 재생 지연은
                # pico_wav_finished/pico_stream_finished의 first_audio_ms에 있다.
                "phone_queue_wait_ms": 0.0,
                "phone_decode_ms": 0.0,
                "phone_received_to_play_start_ms": None,
            },
        )
        if latency_record:
            conversation.note_turn_completed(latency_record)
        _playback_started_lifecycle(event_id, audio_kind)
    else:
        _playback_ended_lifecycle(
            event_id,
            audio_kind,
            interrupted=interrupted,
            source="pico_play_done",
        )


def _handle_pcm_phone_message(message: dict) -> None:
    message_type = str(message.get("type", ""))
    event_id = int(message.get("event_id", -1))
    audio_kind = str(message.get("kind") or "voice_reply")
    common = {
        "audio_event_id": event_id,
        "stream_id": message.get("stream_id"),
        "kind": audio_kind,
        "trace_id": message.get("trace_id"),
        "timestamp": time.time(),
    }
    if message_type == "pcm_stream_received":
        trace = voice_latency.phone_stage(event_id, "phone_received")
        supervisor.record_external_event(
            {
                "type": "phone_first_pcm_received",
                **common,
                "end_to_phone_received_ack_ms": (
                    trace.get("end_to_phone_received_ack_ms")
                    if trace
                    else None
                ),
            }
        )
    elif message_type == "pcm_stream_buffer_ready":
        voice_latency.phone_stage(
            event_id,
            "phone_decoded",
            {
                "phone_queue_wait_ms": message.get("buffer_fill_ms"),
                "phone_decode_ms": 0.0,
            },
        )
        supervisor.record_external_event(
            {
                "type": "phone_pcm_buffer_ready",
                **common,
                "buffered_ms": message.get("buffered_ms"),
                "buffer_fill_ms": message.get("buffer_fill_ms"),
            }
        )
    elif message_type == "pcm_stream_play_started":
        supervisor.record_phone_ack(event_id, "audio_scheduled")
        latency_record = voice_latency.phone_stage(
            event_id,
            "phone_play_started",
            {
                "phone_queue_wait_ms": message.get("buffer_fill_ms"),
                "phone_decode_ms": 0.0,
                "phone_received_to_play_start_ms": message.get(
                    "first_chunk_to_play_ms"
                ),
            },
        )
        accepted = (
            conversation.note_turn_completed(latency_record)
            if latency_record
            else False
        )
        supervisor.record_external_event(
            {
                "type": "phone_pcm_play_started",
                **common,
                "latency": latency_record,
                "accepted_for_continuation": accepted,
                "buffered_ms": message.get("buffered_ms"),
            }
        )
        if audio_kind == "intervention_dynamic":
            context = level_alert.dynamic_playback_started(event_id)
            if context is not None:
                supervisor.start_action(
                    level=int(context.get("audio_level") or 2),
                    warning_event_id=event_id,
                    generation_id=context.get("action_generation_id"),
                    management_session_id=context.get(
                        "management_session_id"
                    ),
                    required_action=context.get("required_action"),
                    intervention_index=context.get(
                        "intervention_index"
                    ),
                )
    elif message_type == "pcm_stream_underrun":
        supervisor.record_external_event(
            {
                "type": "phone_pcm_buffer_underrun",
                **common,
                "underrun_count": message.get("underrun_count"),
                "queued_samples": message.get("queued_samples"),
            }
        )
    elif message_type == "pcm_stream_ended":
        interrupted = bool(message.get("interrupted", False))
        supervisor.record_external_event(
            {
                "type": "phone_pcm_play_ended",
                **common,
                "interrupted": interrupted,
                "underrun_count": message.get("underrun_count", 0),
            }
        )
        if not interrupted:
            if audio_kind == "intervention_dynamic":
                level_alert.dynamic_audio_ended(
                    event_id,
                    interrupted=False,
                )
            else:
                conversation.reply_ended(
                    event_id=event_id,
                    interrupted=False,
                )
        elif audio_kind == "intervention_dynamic":
            level_alert.dynamic_audio_ended(
                event_id,
                interrupted=True,
            )


@app.websocket("/ws/audio-stream")
async def ws_audio_stream(websocket: WebSocket):
    await websocket.accept()
    if not PCM_REPLY_ENABLED:
        await websocket.send_json(
            {"type": "pcm_audio_ready", "enabled": False}
        )
        await websocket.close(code=1000)
        return
    queue: asyncio.Queue[tuple[str, dict, bytes | None]] = asyncio.Queue(
        maxsize=256
    )
    loop = asyncio.get_running_loop()
    blocked_streams: set[str] = set()

    def enqueue(kind: str, metadata: dict, pcm: bytes | None) -> None:
        def put_nowait() -> None:
            stream_id = str(metadata.get("stream_id", ""))
            if stream_id in blocked_streams and kind not in {"start", "cancel"}:
                return
            if kind == "start":
                blocked_streams.discard(stream_id)
            if not pico_stream.should_forward_to_phone(kind):
                # 인형 스피커로 옮긴 동안 폰까지 같은 문장을 내면 겹쳐 들린다.
                # start/end/cancel은 폰 UI 상태 표시용으로 계속 보낸다.
                return
            if queue.full():
                while not queue.empty():
                    queue.get_nowait()
                blocked_streams.add(stream_id)
                queue.put_nowait(
                    (
                        "cancel",
                        {
                            **metadata,
                            "type": "pcm_stream_cancel",
                            "reason": "phone_websocket_queue_overflow",
                        },
                        None,
                    )
                )
                supervisor.record_external_event(
                    {
                        "type": "phone_pcm_send_queue_overflow",
                        "stream_id": stream_id,
                        "queue_size": queue.maxsize,
                        "timestamp": time.time(),
                    }
                )
                return
            queue.put_nowait((kind, metadata, pcm))

        loop.call_soon_threadsafe(put_nowait)

    unsubscribe = phone_pcm.subscribe(enqueue)

    async def sender() -> None:
        try:
            await websocket.send_json(
                {
                    "type": "pcm_audio_ready",
                    "enabled": True,
                    "binary_header": "!4sI",
                    "binary_magic": "IPC1",
                }
            )
            while True:
                kind, metadata, pcm = await queue.get()
                if kind == "chunk":
                    frame = (
                        struct.pack(
                            "!4sI",
                            b"IPC1",
                            int(metadata["sequence"]),
                        )
                        + (pcm or b"")
                    )
                    await websocket.send_bytes(frame)
                else:
                    await websocket.send_json(metadata)
        except (WebSocketDisconnect, RuntimeError):
            return

    async def receiver() -> None:
        try:
            while True:
                message = await websocket.receive_json()
                _handle_pcm_phone_message(message)
        except (WebSocketDisconnect, RuntimeError):
            return

    try:
        sender_task = asyncio.create_task(sender())
        receiver_task = asyncio.create_task(receiver())
        done, pending = await asyncio.wait(
            {sender_task, receiver_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        for task in done:
            task.result()
    except WebSocketDisconnect:
        pass
    finally:
        unsubscribe()


@app.websocket("/ws/orin")
async def ws_orin(websocket: WebSocket):
    await websocket.accept()
    # The phone app's monitoring service consumes rest_stop_guidance_started
    # from this socket. Without a counter there is no way to tell "the app never
    # connected" from "the event never fired", which is the first thing to check
    # when navigation does not launch.
    client = websocket.client
    orin_ws_clients["count"] += 1
    supervisor.record_external_event(
        {
            "type": "orin_websocket_connected",
            "connected_clients": orin_ws_clients["count"],
            "peer": f"{client.host}:{client.port}" if client else None,
            "user_agent": websocket.headers.get("user-agent"),
            # 타임스탬프가 없으면 "이벤트가 나갈 때 앱이 붙어 있었나"를 시간축에서
            # 확인할 수 없다. 내비게이션이 안 뜨는 원인 조사에서 이것이 막혔다.
            "timestamp": time.time(),
        }
    )
    send_lock = asyncio.Lock()
    event_queue: asyncio.Queue[dict] = asyncio.Queue(maxsize=100)
    loop = asyncio.get_running_loop()

    async def send_json(payload: dict) -> None:
        async with send_lock:
            await websocket.send_json(payload)

    def enqueue_event(event: dict) -> None:
        def put_nowait() -> None:
            if event_queue.full():
                event_queue.get_nowait()
            event_queue.put_nowait(event)

        loop.call_soon_threadsafe(put_nowait)

    unsubscribe_events = supervisor.subscribe_events(enqueue_event)

    async def snapshot_sender() -> None:
        try:
            while True:
                await asyncio.sleep(0.2)
                await send_json(runtime_snapshot())
        except (WebSocketDisconnect, RuntimeError):
            return

    async def event_sender() -> None:
        try:
            while True:
                event = await event_queue.get()
                await send_json({"type": "event", "event": event})
        except (WebSocketDisconnect, RuntimeError):
            return

    async def receiver() -> None:
        try:
            while True:
                message = await websocket.receive_json()
                message_type = message.get("type")
                if message_type == "ping":
                    await send_json(
                        {
                            "type": "pong",
                            "id": message.get("id"),
                            "client_send_ms": message.get("client_send_ms"),
                            "server_monotonic_ns": time.monotonic_ns(),
                        }
                    )
                elif message_type == "emergency_call_ack":
                    # 앱이 실제로 발신/다이얼러 표시에 성공했는지 보고한다.
                    #
                    # 앱 계약(2026-08-09)은 휴게소 안내 ACK 와 같은 이름인
                    # `launched` 를 쓴다. 예전 우리 구현은 `placed` 만 읽어서
                    # 성공 ACK 도 전부 실패로 기록됐다 - 시연장에서 "앱이
                    # 못 걸었다"로 오진할 자리였다. 둘 다 받는다.
                    placed = bool(
                        message.get("launched", message.get("placed"))
                    )
                    supervisor.record_external_event(
                        {
                            "type": (
                                "emergency_call_placed"
                                if placed
                                else "emergency_call_failed"
                            ),
                            "call_id": message.get("call_id"),
                            "placed": placed,
                            "launched": placed,
                            "mode": message.get("mode"),
                            "reason": message.get("reason"),
                            "timestamp": time.time(),
                        }
                    )
                elif message_type == "rest_stop_guidance_ack":
                    # The phone app reports whether Naver Map actually opened.
                    # Voice delivery has phone_pcm_play_started; navigation had
                    # no confirmation path until this ACK.
                    launched = bool(message.get("launched"))
                    supervisor.record_external_event(
                        {
                            "type": (
                                "rest_stop_guidance_launched"
                                if launched
                                else "rest_stop_guidance_launch_failed"
                            ),
                            "guidance_id": message.get("guidance_id"),
                            "launched": launched,
                            "reason": message.get("reason"),
                        }
                    )
                elif message_type == "location":
                    payload = message.get("location")
                    if not isinstance(payload, dict):
                        payload = message
                    try:
                        location_status = location.submit(payload)
                    except ValueError as exc:
                        await send_json(
                            {
                                "type": "location_ack",
                                "ok": False,
                                "id": message.get("id"),
                                "error": str(exc),
                            }
                        )
                    else:
                        await send_json(
                            {
                                "type": "location_ack",
                                "ok": True,
                                "id": message.get("id"),
                                "accepted": location_status.get(
                                    "latest_received"
                                ),
                            }
                        )
                elif message_type == "event_ack":
                    supervisor.record_phone_ack(int(message.get("event_id", -1)), "received")
                elif message_type == "audio_received":
                    event_id = int(message.get("event_id", -1))
                    trace = voice_latency.phone_stage(
                        event_id,
                        "phone_received",
                    )
                    supervisor.record_external_event(
                        {
                            "type": "phone_audio_received",
                            "audio_event_id": event_id,
                            "kind": message.get("kind", "voice_reply"),
                            "trace_id": message.get("trace_id"),
                            "end_to_phone_received_ack_ms": (
                                trace.get("end_to_phone_received_ack_ms")
                                if trace
                                else None
                            ),
                            "timestamp": time.time(),
                        }
                    )
                elif message_type == "audio_decoded":
                    event_id = int(message.get("event_id", -1))
                    voice_latency.phone_stage(
                        event_id,
                        "phone_decoded",
                        {
                            "phone_queue_wait_ms": message.get(
                                "phone_queue_wait_ms"
                            ),
                            "phone_decode_ms": message.get("phone_decode_ms"),
                        },
                    )
                elif message_type == "audio_ack":
                    event_id = int(message.get("event_id", -1))
                    audio_kind = str(message.get("kind", "voice_reply"))
                    supervisor.record_phone_ack(event_id, "audio_scheduled")
                    latency_record = voice_latency.phone_stage(
                        event_id,
                        "phone_play_started",
                        {
                            "phone_queue_wait_ms": message.get(
                                "phone_queue_wait_ms"
                            ),
                            "phone_decode_ms": message.get("phone_decode_ms"),
                            "phone_received_to_play_start_ms": message.get(
                                "phone_received_to_play_start_ms"
                            ),
                        },
                    )
                    if latency_record:
                        accepted_for_continuation = (
                            conversation.note_turn_completed(latency_record)
                        )
                        stages = latency_record["stages_ms"]
                        print(
                            "[VOICE LATENCY] "
                            f"trace={latency_record['trace_id']} "
                            f"preprocess={stages['edge_trim_encode']}ms "
                            f"http_ttfb={stages['http_request_to_first_response_byte']}ms "
                            f"download={stages['http_response_download']}ms "
                            f"orin_to_phone={stages['orin_queue_to_phone_received_ack']}ms "
                            f"phone_decode={stages['phone_decode']}ms "
                            f"total_ack={stages['edge_end_to_phone_play_start_ack']}ms"
                        )
                    supervisor.record_external_event(
                        {
                            "type": "phone_audio_started",
                            "audio_event_id": event_id,
                            "kind": audio_kind,
                            "trace_id": message.get("trace_id"),
                            "latency": latency_record,
                            "accepted_for_continuation": (
                                accepted_for_continuation
                                if latency_record
                                else False
                            ),
                            "timestamp": time.time(),
                        }
                    )
                    _playback_started_lifecycle(event_id, audio_kind)
                elif message_type == "audio_ended":
                    event_id = int(message.get("event_id", -1))
                    audio_kind = str(
                        message.get("kind", "voice_reply")
                    )
                    interrupted = bool(
                        message.get("interrupted", False)
                    )
                    supervisor.record_external_event(
                        {
                            "type": "phone_audio_ended",
                            "audio_event_id": event_id,
                            "kind": audio_kind,
                            "interrupted": interrupted,
                            "timestamp": time.time(),
                        }
                    )
                    _playback_ended_lifecycle(
                        event_id,
                        audio_kind,
                        interrupted=interrupted,
                    )
        except (WebSocketDisconnect, RuntimeError):
            return

    try:
        # Establish the baseline before queued live events are delivered.
        await send_json(runtime_snapshot())
        snapshot_task = asyncio.create_task(snapshot_sender())
        event_task = asyncio.create_task(event_sender())
        receiver_task = asyncio.create_task(receiver())
        done, pending = await asyncio.wait(
            {snapshot_task, event_task, receiver_task},
            return_when=asyncio.FIRST_COMPLETED,
        )
        for task in pending:
            task.cancel()
        for task in done:
            task.result()
    except WebSocketDisconnect:
        pass
    finally:
        unsubscribe_events()
        orin_ws_clients["count"] = max(0, orin_ws_clients["count"] - 1)
        supervisor.record_external_event(
            {
                "type": "orin_websocket_disconnected",
                "connected_clients": orin_ws_clients["count"],
                "timestamp": time.time(),
            }
        )


@app.get("/{frontend_path:path}", include_in_schema=False)
def frontend_spa_fallback(frontend_path: str):
    """Serve only the team Vue app for client-side routes such as /test."""
    if frontend_path.startswith(("api/", "ws/", "assets/")):
        raise HTTPException(status_code=404, detail="route not found")
    return frontend_index()


if __name__ == "__main__":
    # uvicorn defaults to ws_ping_timeout=20s. Android suspends a backgrounded
    # WebView's network stack, so the phone stops answering pings the moment the
    # screen turns off or Naver Map covers the page — and the socket carrying
    # rest_stop_guidance_started is dropped 20s later. Hold sessions open long
    # enough to survive that, while still reaping genuinely dead ones so
    # orin_websocket.connected_clients stays meaningful.
    uvicorn.run(
        app,
        host=os.environ.get("ILONA_ORIN_HOST", "0.0.0.0"),
        port=ORIN_PORT,
        ws_ping_interval=float(
            os.environ.get("ILONA_WS_PING_INTERVAL_SEC", "30")
        ),
        ws_ping_timeout=float(
            os.environ.get("ILONA_WS_PING_TIMEOUT_SEC", "300")
        ),
    )
