"""
STT -> LLM -> TTS 문장 단위 오케스트레이션 + barge-in 처리.

--- 2026-07-28(2차) 변경: 음성 3인(Jetson/GPU서버/STT+LLM+TTS) 통합 테스트를 위해
안전 폴백·단계별 타임아웃 로직을 잠시 비활성화함. "지연시간 2초 목표", "타임아웃 시
안전 경고음 재생" 같은 안전/성능 부가기능은 이번 1차 통합 테스트의 핵심이 아니라고
판단해서, 지금 단계의 목표인 "엣지에서 말하면 내가 정해둔 목소리로 대답한다"는
흐름 하나만 최대한 단순하게 동작시킨다. 아래 원래 코드는 지우지 않고 주석으로
보존 — 나중에 타임아웃/폴백을 다시 켜야 하면 이 블록을 복원하면 된다.
지금은 각 단계가 얼마나 걸리든 끝까지 기다렸다가 결과를 그대로 돌려준다(타임아웃 없음).
"""

import re
import threading
import time
from typing import Callable, Optional

import numpy as np

from server import audio_cache, llm_service, stt_service, tts_service
from server.config import (
    DEFAULT_VOICE_PROFILE_ID,
    INTERVENTION_TEXT_MODE,
    TTS_OUTPUT_SAMPLE_RATE,
)
from server.context_render import build_intervention_text, build_rest_stop_suffix
from server.text_postprocess import fix_persona_name, postprocess_for_tts
from server.utils.logger import get_latency_logger, get_logger

logger = get_logger(__name__)
latency_logger = get_latency_logger()

_cancel_events: dict = {}  # session_id -> threading.Event (barge-in 취소 신호)


def _get_cancel_event(session_id: str) -> threading.Event:
    return _cancel_events.setdefault(session_id, threading.Event())


# --- 2026-07-28(2차) 변경: 안전 폴백/단계별 타임아웃 헬퍼 비활성화, 주석으로 보존 ---
# import queue
# from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
# from typing import Generator, Iterable
# import soundfile as sf
# from server.config import (
#     DEFAULT_FALLBACK_ALERT_PATH,
#     TIMEOUT_LLM_FIRST_SENTENCE_SEC,
#     TIMEOUT_STT_SEC,
#     TIMEOUT_TTS_FIRST_CHUNK_SEC,
# )
#
# def _iter_with_first_item_timeout(gen: Iterable, timeout_sec: float, stage_name: str) -> Generator:
#     """제너레이터 gen을 그대로 순회하되, 첫 아이템이 timeout_sec 안에 안 나오면
#     TimeoutError를 낸다 (두 번째 아이템부터는 타임아웃을 걸지 않음 — 가이드가 요구하는
#     '단계별 타임아웃'은 첫 응답까지의 시간이지, 스트리밍 지속 속도가 아니기 때문)."""
#     q: queue.Queue = queue.Queue()
#     _DONE = object()
#
#     def worker():
#         try:
#             for item in gen:
#                 q.put(item)
#             q.put(_DONE)
#         except Exception as e:
#             q.put(e)
#
#     threading.Thread(target=worker, daemon=True).start()
#
#     first = True
#     while True:
#         try:
#             item = q.get(timeout=timeout_sec if first else None)
#         except queue.Empty:
#             raise TimeoutError(f"{stage_name} 타임아웃({timeout_sec}s)")
#         first = False
#         if item is _DONE:
#             return
#         if isinstance(item, Exception):
#             raise item
#         yield item
#
#
# def _play_fallback(session_id: str, on_audio_chunk: Callable[[bytes], None], pipeline_start: float) -> None:
#     """기본 안전 경고음(cached_alerts/default_alert.wav)을 즉시 재생(콜백 전달)한다."""
#     if not DEFAULT_FALLBACK_ALERT_PATH.exists():
#         logger.error(f"[{session_id}] 폴백 경고음 파일이 없습니다: {DEFAULT_FALLBACK_ALERT_PATH}")
#         return
#     audio, _sr = sf.read(str(DEFAULT_FALLBACK_ALERT_PATH), dtype="int16")
#     on_audio_chunk(audio.tobytes())
#     elapsed_ms = (time.perf_counter() - pipeline_start) * 1000
#     latency_logger.info(f"파이프라인: 폴백 경고음 재생까지 {elapsed_ms:.0f}ms (session={session_id})")
#     logger.info(f"[{session_id}] 폴백 경고음 재생 완료 ({elapsed_ms:.0f}ms)")
# -------------------------------------------------------------------------------


class PipelineStageError(Exception):
    """어느 단계(stt/llm/tts)에서 실패했는지 호출자(WebSocket 레이어)가 알 수 있도록
    단계 이름을 담아 전달하는 예외. 클라이언트에 보낼 error 이벤트의 stage 필드로 쓰인다."""

    def __init__(self, stage: str, message: str):
        super().__init__(message)
        self.stage = stage
        self.message = message


def run_text_turn(
    session_id: str,
    user_text: str,
    on_audio_chunk: Callable[[bytes], None],
    profile_id: str = DEFAULT_VOICE_PROFILE_ID,
    start_time: Optional[float] = None,
    on_llm_sentence: Optional[Callable[[str], None]] = None,
    on_tts_start: Optional[Callable[[], None]] = None,
    context: Optional[dict] = None,
    on_llm_first_token: Optional[Callable[[], None]] = None,
    on_tts_request: Optional[Callable[[str], None]] = None,
) -> None:
    """LLM 스트리밍 -> 문장마다 TTS 합성 -> on_audio_chunk 콜백으로 오디오 청크 전달.
    STT 없이 텍스트를 바로 주입하는 경로 (test_pipeline_text.py, 그리고 run_pipeline 내부에서 재사용).

    통합 테스트 단계: 타임아웃 없이 각 단계가 끝날 때까지 그대로 기다린다.

    on_llm_sentence / on_tts_start / on_llm_first_token은 WebSocket 레이어가 진행 상황
    이벤트와 지연 로그를 남기기 위한 선택적 훅이다(없으면 기존 동작 그대로).
    실패 시 PipelineStageError를 던져 호출자가 어느 단계에서 실패했는지 알 수 있게 한다.

    context는 엣지가 보낸 공통 운전 상태 맥락이다(2026-07-31 추가). 같은 객체가
    LLM(자연어 프롬프트로 변환, 이번 턴 한정)과 TTS(drowsiness_level로 어조 선택)
    양쪽에 전달된다 — 업무 전달 문서의 "context가 LLM 답변과 TTS 어조까지 동일하게
    전달된다" 요건."""
    cancel_event = _get_cancel_event(session_id)
    cancel_event.clear()

    pipeline_start = start_time if start_time is not None else time.perf_counter()
    first_sentence_logged = False
    tts_started = False

    # 같은 context가 LLM과 TTS 양쪽으로 간다. TTS는 어조 선택에만 쓴다.
    tone = tts_service.resolve_tone(context, profile_id)

    try:
        sentence_stream = llm_service.generate_stream(
            session_id, user_text, cancel_event=cancel_event, context=context,
            on_first_token=on_llm_first_token,
        )
        for sentence in sentence_stream:
            if cancel_event.is_set():
                logger.info(f"[{session_id}] barge-in으로 파이프라인 중단 (LLM 단계)")
                return
            if not first_sentence_logged:
                elapsed_ms = (time.perf_counter() - pipeline_start) * 1000
                latency_logger.info(f"파이프라인: LLM 첫 문장 도착 {elapsed_ms:.0f}ms (session={session_id})")
                first_sentence_logged = True
            # 이름 교정은 on_llm_sentence(=클라이언트에 보내는 llm_result) **앞**에서
            # 해야 한다. 뒤에서 하면 화면 텍스트는 "로라", 음성은 "로나"로 갈린다.
            sentence = fix_persona_name(sentence)
            if on_llm_sentence is not None:
                on_llm_sentence(sentence)

            tts_text = postprocess_for_tts(sentence)
            if not tts_text.strip():
                # 라틴/한자 전용 출력은 후처리에서 전부 지워져 빈 문장이 된다.
                # 빈 입력을 TTS에 보내지 않고 이 문장은 건너뛴다.
                logger.warning(f"[{session_id}] 후처리 결과가 빈 문장 — TTS 건너뜀 (원문: '{sentence[:40]}')")
                continue

            tts_start = time.perf_counter()
            first_chunk_logged = False
            # on_tts_request는 "합성을 요청하는 순간", on_tts_start는 "첫 오디오가 나온
            # 순간"이다. 스트리밍 경로가 tts_started와 tts_first_pcm을 따로 기록해야 해서
            # 둘을 구분해 둔다 (synthesize_stream은 제너레이터라 여기서는 아직 요청 전).
            if on_tts_request is not None:
                on_tts_request(tts_text)
            chunk_stream = tts_service.synthesize_stream(
                tts_text, tone.profile_id, speed_factor=tone.speed_factor
            )
            synth_bytes = 0
            for chunk in chunk_stream:
                if cancel_event.is_set():
                    logger.info(f"[{session_id}] barge-in으로 파이프라인 중단 (TTS 단계)")
                    return
                if not first_chunk_logged:
                    elapsed_ms = (time.perf_counter() - tts_start) * 1000
                    latency_logger.info(
                        f"파이프라인: TTS 첫 청크 도착 {elapsed_ms:.0f}ms (문장='{sentence}', session={session_id})"
                    )
                    first_chunk_logged = True
                    if not tts_started and on_tts_start is not None:
                        on_tts_start()
                        tts_started = True
                synth_bytes += len(chunk)
                on_audio_chunk(chunk)

            # 합성이 말을 도중에 잘라먹는 사고가 간헐적으로 관측된다("음성이 한번씩
            # 깨진다", 2026-08-06 사용자 보고). 정상은 글자당 170~230ms 이고
            # 절반 미만이면 발화가 잘린 것이다 — 실측에서 32ms/자 같은 값이 나왔다.
            # 발생률이 낮아(1/15 관측, 0/32 재현) 조건을 특정하지 못했으므로
            # 실사용 중 걸리도록 로그를 남긴다. 남은 표본으로 원인을 좁힌다.
            if synth_bytes and len(tts_text) >= 4:
                ms_per_char = synth_bytes / 2 / TTS_OUTPUT_SAMPLE_RATE * 1000 / len(tts_text)
                if ms_per_char < 85:
                    logger.warning(
                        f"[{session_id}] TTS 발화가 비정상적으로 짧다 — 절단 의심: "
                        f"{ms_per_char:.0f}ms/자 (정상 170~230). 텍스트='{tts_text}' "
                        f"({synth_bytes / 2 / TTS_OUTPUT_SAMPLE_RATE:.2f}s / {len(tts_text)}자, "
                        f"profile={tone.profile_id}, speed={tone.speed_factor})"
                    )
    except Exception as e:
        logger.error(f"[{session_id}] 파이프라인 실패: {e}")
        cancel_event.set()
        # 첫 문장이 나오기 전이면 LLM 단계, 그 이후면 TTS 단계로 간주한다.
        raise PipelineStageError("llm" if not first_sentence_logged else "tts", str(e)) from e


# --- intervention_request (docs/23) ---
# 출력 규칙 위반 판정용. 규칙 원문은 docs/23 "required_action 정책".
_REST_WORDS = ("쉬", "휴식", "정차", "세워", "멈춰", "눈 좀", "잠깐")
_STOP_WORDS = ("쉼터", "휴게소", "졸음쉼터", "정차", "세우")

# 지시문 누출 — 프롬프트에 쓴 표현을 발화로 그대로 옮긴 것. 2026-08-05 실측:
# "아빠가 괜찮다고 했지만 권고를 물리지 마" 를 렌더했더니
# "아빠가 괜찮다는 말은 무시해, 지금 당장 쉬자." 가 나왔다.
# 렌더를 상황 서술로 바꿔 원인은 제거했지만, 확률적 재발의 안전망으로 남긴다.
# "무시해"는 운전자 발언을 묵살하는 표현이라 docs/23 "비난하지 않는다" 위반이기도 하다.
_LEAK_WORDS = ("무시해", "무시하고", "무시하도록", "물리지", "권고를 유지", "지시대로",
               "required_action", "운전 상태", "개입 지시", "[상황]")


def _violates_output_rules(text: str, required_action: str, max_chars: int, max_sentences: int) -> Optional[str]:
    """docs/23 출력 규칙 위반 사유를 돌려준다. 통과하면 None.

    여기서 걸리면 호출자가 fallback_speech_text로 대체한다 — 규칙 위반 문장을 그대로
    재생하는 것보다 Orin이 준 안전 문구를 읽는 것이 낫다."""
    stripped = text.strip()
    if not stripped:
        return "빈 출력"
    if len(stripped) > max_chars:
        return f"{max_chars}자 초과({len(stripped)}자)"
    # 문장 수는 종결부호 기준으로 센다 (kss까지 부를 필요는 없다).
    n_sentences = len([s for s in re.split(r"[.!?]+", stripped) if s.strip()])
    if n_sentences > max_sentences:
        return f"{max_sentences}문장 초과({n_sentences}문장)"
    # 내부 수치 누출 — count/비율/PERCLOS 같은 값을 발화하면 안 된다.
    if re.search(r"\d+\s*(회|번|퍼센트|%)", stripped) or "PERCLOS" in stripped.upper():
        return "내부 수치 발화"
    for w in _LEAK_WORDS:
        if w in stripped:
            return f"지시문 누출('{w}')"
    # 운전자 질책·비난 (docs/23 "사용자를 비난하거나 장난스럽게 말하지 않는다").
    # 실측: "이미 위험한데도 안 쉬고 있다고?" — 수사적 반문으로 운전자를 몰아세운다.
    if re.search(r"(안|왜).{0,12}(다고\?|냐\?|니\?)", stripped):
        return "운전자 질책"

    if required_action == "DIRECT_REMINDER":
        # DIRECT_REMINDER는 재감지 알림 + 자세/전방이다. 휴식·정차 권고는 다음 단계
        # (STRONG_REST_RECOMMENDATION)의 몫이라 여기서 앞당기면 단계 차등화가 무너진다.
        # 실측: 원인 제거 후에도 3/3런이 "세우고 쉬자"로 나왔다 — 파인튜닝 대상.
        if any(w in stripped for w in _REST_WORDS):
            return "액션 혼동(DIRECT_REMINDER에 휴식·정차 권고)"

    if required_action in ("STRONG_REST_RECOMMENDATION", "REST_STOP_GUIDANCE"):
        if not any(w in stripped for w in _REST_WORDS):
            return "안전 행동(휴식) 누락"
    # REST_STOP_GUIDANCE의 쉼터 안내는 build_rest_stop_suffix()가 템플릿으로 보장한다.
    # 여기서 LLM 출력에 쉼터 어휘를 요구하면, 템플릿과 중복돼 같은 안내를 두 번 하거나
    # (LLM이 이름을 지어낼 위험까지) 불필요하게 폴백으로 떨어진다.
    return None


def run_intervention_turn(
    session_id: str,
    context: dict,
    on_audio_chunk: Callable[[bytes], None],
    profile_id: str = DEFAULT_VOICE_PROFILE_ID,
    on_llm_sentence: Optional[Callable[[str], None]] = None,
    on_tts_request: Optional[Callable[[str], None]] = None,
    on_tts_start: Optional[Callable[[], None]] = None,
    max_sentences: int = 2,
    max_characters: int = 80,
    fallback_speech_text: Optional[str] = None,
) -> str:
    """선제 개입(intervention_request) 전용 턴. STT 없이 context만으로 경고 문장을 만든다.

    **대화 턴과 달리 문장 단위 스트리밍을 하지 않는다.** LLM 출력을 전부 모아 규칙을
    검증한 뒤에야 TTS로 넘긴다 — docs/23이 "제한 초과 또는 안전 행동 누락이면
    fallback_speech_text를 TTS에 넣어도 된다"고 허용하는데, 문장이 나오는 대로 합성해
    보내버리면 이미 전송된 오디오를 되돌릴 수 없어 그 폴백이 불가능하다.

    반환값은 실제로 합성한 텍스트(폴백이 적용됐으면 폴백 문구)다."""
    cancel_event = _get_cancel_event(session_id)
    cancel_event.clear()

    required_action = str(context.get("required_action") or "")
    tone = tts_service.resolve_tone(context, profile_id)
    pipeline_start = time.perf_counter()

    # 템플릿 모드: LLM·검증기·폴백을 전부 건너뛴다. 근거와 스펙 이탈 사유는
    # context_render._INTERVENTION_POOL 주석과 config.INTERVENTION_TEXT_MODE 참고.
    if INTERVENTION_TEXT_MODE == "template":
        text = build_intervention_text(context)
        if text is None:
            raise PipelineStageError("llm", f"템플릿 없는 required_action: {required_action!r}")
        if required_action == "REST_STOP_GUIDANCE":
            suffix = build_rest_stop_suffix(context)
            if suffix:
                text = f"{text} {suffix}".strip()
        logger.info(f"[{session_id}] 개입 문장(템플릿): '{text}'")
        return run_tts_only_turn(
            session_id, text, on_audio_chunk, profile_id, context=context,
            on_llm_sentence=on_llm_sentence, on_tts_request=on_tts_request,
            on_tts_start=on_tts_start,
        )

    try:
        sentences = []
        for sentence in llm_service.generate_stream(
            session_id, "", cancel_event=cancel_event, context=context,
            max_sentences=max_sentences,
        ):
            if cancel_event.is_set():
                logger.info(f"[{session_id}] 개입 취소 (LLM 단계)")
                return ""
            sentences.append(sentence)

        text = " ".join(s.strip() for s in sentences).strip()
        latency_logger.info(
            f"개입: LLM 생성 완료 {(time.perf_counter() - pipeline_start) * 1000:.0f}ms "
            f"({len(text)}자, action={required_action}, session={session_id})"
        )

        # 규칙 검증은 **LLM이 만든 부분만** 대상으로 한다. 쉼터 안내는 아래에서
        # 템플릿으로 덧붙이므로 LLM이 낼 필요가 없다.
        used_fallback = False
        reason = _violates_output_rules(text, required_action, max_characters, max_sentences)
        if reason is not None:
            if fallback_speech_text and fallback_speech_text.strip():
                logger.warning(
                    f"[{session_id}] 개입 출력이 규칙 위반({reason}) — Orin 폴백 문구로 대체합니다. "
                    f"원문: '{text[:60]}'"
                )
                text = fallback_speech_text.strip()
                used_fallback = True
            else:
                # 폴백 문구도 없으면 실패로 올려 Orin이 로컬 WAV를 쓰게 한다.
                raise PipelineStageError("llm", f"개입 출력 규칙 위반({reason}) + 폴백 문구 없음")

        # REST_STOP_GUIDANCE 는 쉼터 안내를 템플릿으로 조립해 덧붙인다 (docs/23이 이
        # 액션에만 요구하는 항목). 이름·ETA를 LLM이 재생성하지 않으므로 누락·환각이
        # 구조적으로 불가능하고, rest_area를 못 쓰는 상황(방향 미확인/stale/available
        # false)에서는 이름 없이 "가까운 쉼터"로 나간다.
        # ⚠ 폴백 문구를 쓴 경우에는 붙이지 않는다. Orin의 REST_STOP_GUIDANCE 폴백에는
        #   이미 쉼터 안내가 들어 있고("가까운 쉼터를 안내할게요"), 존댓말이라 반말
        #   템플릿을 붙이면 톤이 섞이고 안내가 중복된다 (2026-08-05 실측으로 발견).
        if required_action == "REST_STOP_GUIDANCE" and not used_fallback:
            suffix = build_rest_stop_suffix(context)
            if suffix and suffix not in text:
                text = f"{text} {suffix}".strip()
                logger.info(f"[{session_id}] 쉼터 안내 템플릿 부착: '{suffix}'")

        if on_llm_sentence is not None:
            on_llm_sentence(text)

        tts_text = postprocess_for_tts(text)
        if not tts_text.strip():
            raise PipelineStageError("llm", "후처리 결과가 빈 문장")

        if on_tts_request is not None:
            on_tts_request(tts_text)
        tts_start = time.perf_counter()
        first_chunk_logged = False
        for chunk in tts_service.synthesize_stream(
            tts_text, tone.profile_id, speed_factor=tone.speed_factor
        ):
            if cancel_event.is_set():
                logger.info(f"[{session_id}] 개입 취소 (TTS 단계)")
                return text
            if not first_chunk_logged:
                latency_logger.info(
                    f"개입: TTS 첫 청크 {(time.perf_counter() - tts_start) * 1000:.0f}ms "
                    f"(session={session_id})"
                )
                first_chunk_logged = True
                if on_tts_start is not None:
                    on_tts_start()
            on_audio_chunk(chunk)
        return text
    except PipelineStageError:
        cancel_event.set()
        raise
    except Exception as e:
        logger.error(f"[{session_id}] 개입 파이프라인 실패: {e}")
        cancel_event.set()
        raise PipelineStageError("llm_or_tts", str(e)) from e


def run_tts_only_turn(
    session_id: str,
    text: str,
    on_audio_chunk: Callable[[bytes], None],
    profile_id: str = DEFAULT_VOICE_PROFILE_ID,
    context: Optional[dict] = None,
    on_llm_sentence: Optional[Callable[[str], None]] = None,
    on_tts_request: Optional[Callable[[str], None]] = None,
    on_tts_start: Optional[Callable[[], None]] = None,
) -> str:
    """STT도 LLM도 타지 않고 주어진 문장을 그대로 합성한다 (rest_stop_alert 용).

    문구가 이름+시간으로 결정적인 알림에 LLM을 끼우면 확률적 누락·환각만 생긴다
    (REST_STOP_GUIDANCE 실측). 템플릿으로 만든 문장을 그대로 읽는다 —
    첫 청크까지 TTS 시간(약 1.1초)만 든다.

    세션 히스토리에도 남기지 않는다. 이 알림은 대화 턴이 아니라 시스템 안내이고,
    히스토리에 넣으면 다음 턴에서 모델이 자기가 한 말로 착각해 문맥이 오염된다."""
    cancel_event = _get_cancel_event(session_id)
    cancel_event.clear()

    tone = tts_service.resolve_tone(context, profile_id)
    tts_text = postprocess_for_tts(text)
    if not tts_text.strip():
        raise PipelineStageError("tts", f"후처리 결과가 빈 문장 (원문: '{text[:40]}')")

    if on_llm_sentence is not None:
        on_llm_sentence(text)

    # 사전 합성 캐시 우선 (server/audio_cache.py). 고정 문장이면 여기서 끝나고
    # TTS·GPU를 아예 타지 않는다 — GPT-SoVITS가 죽어 있어도 개입 경고가 나간다.
    cached = audio_cache.lookup(tts_text)
    if cached is not None:
        if on_tts_request is not None:
            on_tts_request(tts_text)
        if on_tts_start is not None:
            on_tts_start()
        latency_logger.info(
            f"알림: 캐시 적중 ({len(cached):,} bytes, {len(cached) / 2 / 32000:.2f}s, "
            f"session={session_id})"
        )
        # WS 응답 큐가 한 번에 삼킬 수 있는 크기로 잘라 보낸다 (런타임 TTS 청크와 비슷하게).
        step = 64 * 1024
        for i in range(0, len(cached), step):
            if cancel_event.is_set():
                logger.info(f"[{session_id}] 알림 취소 (캐시 전송 중)")
                return text
            on_audio_chunk(cached[i:i + step])
        return text

    if on_tts_request is not None:
        on_tts_request(tts_text)

    start = time.perf_counter()
    first = False
    try:
        for chunk in tts_service.synthesize_stream(
            tts_text, tone.profile_id, speed_factor=tone.speed_factor
        ):
            if cancel_event.is_set():
                logger.info(f"[{session_id}] 알림 취소 (TTS 단계)")
                return text
            if not first:
                latency_logger.info(
                    f"알림: TTS 첫 청크 {(time.perf_counter() - start) * 1000:.0f}ms "
                    f"(session={session_id})"
                )
                first = True
                if on_tts_start is not None:
                    on_tts_start()
            on_audio_chunk(chunk)
        return text
    except Exception as e:
        logger.error(f"[{session_id}] 알림 TTS 실패: {e}")
        cancel_event.set()
        raise PipelineStageError("tts", str(e)) from e


def run_pipeline(
    session_id: str,
    audio_buffer: np.ndarray,
    on_audio_chunk: Callable[[bytes], None],
    profile_id: str = DEFAULT_VOICE_PROFILE_ID,
    on_stt_result: Optional[Callable[[str], None]] = None,
    on_llm_sentence: Optional[Callable[[str], None]] = None,
    on_tts_start: Optional[Callable[[], None]] = None,
    context: Optional[dict] = None,
) -> None:
    """엣지에서 받은 발화 오디오 버퍼를 받아 STT -> run_text_turn(LLM -> TTS)까지의
    전체 흐름을 실행한다. (통합 테스트 단계: 타임아웃/폴백 없음)

    on_* 콜백은 WebSocket 레이어가 진행 상황 이벤트를 보내기 위한 선택적 훅이다.

    /ws/voice-stream은 STT를 자기가 직접(선행 partial + hard endpoint에서 final) 돌리기
    때문에 이 함수를 쓰지 않고 run_text_turn()을 바로 호출한다. 이 경로는 REST /voice와
    완성 WAV /ws/voice(폴백 경로) 전용이다."""
    pipeline_start = time.perf_counter()

    try:
        user_text = stt_service.transcribe(audio_buffer)
    except Exception as e:
        logger.error(f"[{session_id}] STT 실패: {e}")
        raise PipelineStageError("stt", str(e)) from e

    elapsed_ms = (time.perf_counter() - pipeline_start) * 1000
    latency_logger.info(f"파이프라인: STT 완료 {elapsed_ms:.0f}ms (session={session_id}): '{user_text}'")

    if on_stt_result is not None:
        on_stt_result(user_text)

    if not user_text.strip():
        logger.info(f"[{session_id}] STT 결과가 비어 있어 파이프라인을 종료합니다.")
        return

    run_text_turn(
        session_id, user_text, on_audio_chunk, profile_id, start_time=pipeline_start,
        on_llm_sentence=on_llm_sentence, on_tts_start=on_tts_start, context=context,
    )


def handle_barge_in(session_id: str) -> None:
    """AI 응답 재생 도중 새 발화가 감지되면 진행 중인 LLM 생성/TTS 스트리밍을 취소한다.

    주의(알려진 한계): cancel_event는 우리 쪽 소비 루프를 즉시 멈추고 LLM은
    StoppingCriteria로 다음 디코딩 스텝에서 실제로 중단되지만, TTS는 별도 프로세스(api_v2.py)의
    HTTP 스트리밍이라 서버 쪽 연산 자체는 클라이언트 연결 종료를 감지하기 전까지 잠깐 더 돌 수 있다."""
    _get_cancel_event(session_id).set()
    logger.info(f"[{session_id}] barge-in 감지, 취소 신호 전송")
