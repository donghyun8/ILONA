"""
/ws/voice-stream — 실시간 PCM 수신 + STT 선행 처리 경로 (2026-07-31).

기존 경로(REST /voice, /ws/voice)는 엣지가 발화를 끝낸 뒤 완성 WAV를 한 번에 보내면
그때부터 STT를 시작한다. 이 경로는 엣지가 **말하는 도중** 20ms PCM을 계속 보내고,
서버가 그 사이에 인식 연산을 미리 돌려 발화 종료 후 대기 시간을 줄인다.

    session_start → session_ready
    → utterance_started
    → binary PCM 반복  (+ 그동안 선행 partial STT)
    → soft_endpoint / soft_endpoint_cancelled
    → hard_endpoint
    → stt_final → LLM·TTS
    → reply_start → binary WAV → reply_end

용어 주의: 여기서 말하는 "선행 partial STT"는 누적된 PCM snapshot을 일정 간격으로 다시
인식하는 방식이다. faster-whisper recognizer에 20ms frame을 상태적으로 계속 feed하는
진짜 incremental decoding이 아니다 (CTranslate2 백엔드가 그런 API를 제공하지 않음).
그래서 발표/문서에는 "실시간 PCM 전송 및 STT 선행 처리"로 표현한다.

endpoint 판정은 전적으로 엣지 책임이다. 서버는 자체 VAD를 돌리지 않고 엣지가 보낸
soft/hard endpoint 신호를 그대로 신뢰한다 (엣지가 Silero VAD + 음량 기준으로 차량
소음을 걸러내고, 유효 발화가 없으면 utterance_started 자체를 보내지 않는다).

응답 오디오는 이 문서 기준으로 **완성 WAV 1개**를 보낸다. 첫 PCM부터 흘려보내는
엔드투엔드 출력 스트리밍은 별도 업무 전달 문서(TTS_응답_엔드투엔드_스트리밍)의 범위이며,
그 작업에서 아래 _finish_turn()의 WAV 조립 부분이 reply chunk 반복 송신으로 바뀐다.
"""

import asyncio
import bisect
import io
import json
import struct
import sys
import threading
import time
import uuid
from collections import deque
from typing import NamedTuple, Optional

import numpy as np
import soundfile as sf
from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from server import (driving_context, joke_router, pipeline, session_manager, stt_service,
                    turn_recorder)
from server.context_render import build_rest_stop_alert_text
from server.config import (
    DEFAULT_VOICE_PROFILE_ID,
    REPLY_AUDIO_MODE_DEFAULT,
    REPLY_AUDIO_MODE_PCM,
    REPLY_AUDIO_MODE_WAV,
    STT_PARTIAL_ENABLED,
    STT_PARTIAL_INTERVAL_MS,
    STT_PARTIAL_MIN_AUDIO_MS,
    STT_SPECULATIVE_FINAL_ENABLED,
    TTS_OUTPUT_CHANNELS,
    TTS_OUTPUT_SAMPLE_FORMAT,
    TTS_OUTPUT_SAMPLE_RATE,
    VOICE_STREAM_FRAME_BYTES,
    VOICE_STREAM_FRAME_MS,
    VOICE_STREAM_FRAME_SAMPLES,
    VOICE_STREAM_LOG_EVERY_CHUNK,
    VOICE_STREAM_MAX_UTTERANCE_MS,
    VOICE_STREAM_PCM_REPLY_ENABLED,
    VOICE_STREAM_PROTOCOL_VERSION,
    VOICE_STREAM_REPLY_QUEUE_MAXSIZE,
    VOICE_STREAM_SAMPLE_RATE,
    VOICE_STREAM_STRICT_FRAME_SIZE,
)
from server.utils.logger import get_latency_logger, get_logger

logger = get_logger(__name__)
latency_logger = get_latency_logger()

router = APIRouter()

# --- 바이너리 PCM 프레임 헤더 ---------------------------------------------------
# WebSocket 바이너리 메시지에는 JSON 메타데이터를 같이 실을 수 없는데, 업무 전달
# 문서는 "프레임별 sequence와 캡처 시각"으로 누락·중복·역순을 검증하라고 요구한다.
# 20ms마다 JSON 메시지를 한 번 더 보내는 건(초당 50개 추가) 낭비라, 바이너리 앞에
# 고정 길이 헤더를 붙인다. 상세는 docs/voice-stream-protocol.md 참고.
#
# 두 가지 헤더를 모두 받는다. **ILV1이 엣지(Orin)와 합의된 정식 규격**이고,
# ILPC는 엣지 규격을 받기 전에 서버가 임시로 정의했던 것이라 하위 호환으로만 남긴다.
#
# ILV1 (60 bytes, network byte order = big-endian, struct "!4s16s16sIIQQ"):
#   magic                  4 bytes   b"ILV1"
#   session_id             16 bytes  UUID (raw bytes)
#   utterance_id           16 bytes  UUID (raw bytes)
#   generation_id          uint32
#   audio_version          uint32
#   sequence               uint64
#   captured_monotonic_ns  uint64    엣지 monotonic clock (epoch 아님)
#
# ILPC (16 bytes, little-endian, struct "<4sIQ") — 구버전:
#   magic 4 bytes b"ILPC" / sequence uint32 / capture_ts_us uint64
#
# 어느 쪽이든 헤더 뒤는 전부 int16 mono 16kHz PCM (20ms = 640 bytes).
_ILV1_MAGIC = b"ILV1"
_ILV1_HEADER = struct.Struct("!4s16s16sIIQQ")
_ILV1_HEADER_SIZE = _ILV1_HEADER.size  # 60

_FRAME_MAGIC = b"ILPC"
_FRAME_HEADER = struct.Struct("<4sIQ")
_FRAME_HEADER_SIZE = _FRAME_HEADER.size  # 16

# 발화 하나의 PCM 상한 (엣지가 hard_endpoint를 못 보내고 끊긴 경우 메모리 방어).
_MAX_UTTERANCE_BYTES = VOICE_STREAM_SAMPLE_RATE * 2 * VOICE_STREAM_MAX_UTTERANCE_MS // 1000


class ProtocolError(Exception):
    """클라이언트가 보낸 메시지가 규격을 위반했을 때. 연결은 유지하고 error 이벤트만 보낸다."""


class _Utterance:
    """발화 하나의 수신 상태 + 선행 STT 상태.

    generation_id / audio_version은 엣지가 붙이는 취소 판별용 값이다. 이 발화가
    더 이상 최신이 아니게 되면(새 발화 시작, 연결 종료 등) cancelled를 세우고,
    이후 어떤 결과도 전송하지 않는다."""

    __slots__ = (
        "utterance_id", "generation_id", "audio_version", "context",
        "pcm", "expected_sequence", "base_sequence", "frame_offsets",
        "commit_sequence", "frame_format", "late_pcm_frames",
        "frames_received", "duplicate_frames",
        "out_of_order_frames", "gap_frames", "first_capture_ts_us", "last_capture_ts_us",
        "started_at", "first_pcm_at", "last_pcm_at", "soft_endpoint_at", "hard_endpoint_at",
        "partial_text", "partial_count", "partial_task", "soft_pending", "wake",
        "turn_task", "cancelled", "finished",
        "speculative_epoch", "partial_in_flight", "reply_streamer",
        "spec_final_task", "spec_final_bytes", "spec_final_epoch",
        # intervention_request (docs/23) 전용. 마이크 음성이 없는 선제 경고라
        # preset_text가 있으면 STT를 건너뛴다.
        "request_id", "preset_text", "speech_constraints", "fallback_speech_text",
        "request_kind", "direct_tts_text",
    )

    def __init__(self, utterance_id: str, generation_id: int, audio_version: int,
                 context: Optional[dict], *, request_id: Optional[str] = None,
                 preset_text: Optional[str] = None,
                 speech_constraints: Optional[dict] = None,
                 fallback_speech_text: Optional[str] = None,
                 request_kind: Optional[str] = None,
                 direct_tts_text: Optional[str] = None):
        self.utterance_id = utterance_id
        self.generation_id = generation_id
        self.audio_version = audio_version
        self.context = context

        # --- intervention_request 전용 ---
        # request_id가 있으면 이 발화는 선제 개입이며, reply_start~reply_end와 error에
        # 요청 ID를 그대로 반사해야 한다 (docs/23 "서버 응답 규격").
        self.request_id = request_id
        # None이 아니면 STT를 돌리지 않고 이 텍스트를 LLM 입력으로 쓴다.
        # 개입은 사용자 발화가 없으므로 보통 빈 문자열("")이다.
        self.preset_text = preset_text
        self.speech_constraints = speech_constraints
        self.fallback_speech_text = fallback_speech_text
        # "intervention" | "rest_stop_alert". 응답 envelope에 반사한다.
        self.request_kind = request_kind
        # 설정되면 STT·LLM을 모두 건너뛰고 이 문장을 그대로 TTS한다 (rest_stop_alert).
        self.direct_tts_text = direct_tts_text

        self.pcm = bytearray()
        # 첫 프레임의 sequence로 기준점을 잡는다. 발화마다 0으로 리셋하는 클라이언트도,
        # 세션 내내 이어서 증가시키는 클라이언트도 둘 다 받기 위함 — 0으로 가정하면
        # 후자에서 첫 프레임이 "엄청난 누락"으로 오판된다.
        self.expected_sequence: Optional[int] = None
        self.base_sequence: Optional[int] = None
        # (sequence, 이 프레임까지 누적된 PCM 바이트 수). commit_sequence로 자를 때 쓴다.
        self.frame_offsets: list = []
        # 엣지가 soft/hard endpoint에 실어 보내는 "여기까지가 이번 발화" 표시.
        # None이면 받은 PCM 전체를 쓴다.
        self.commit_sequence: Optional[int] = None
        self.frame_format: Optional[str] = None
        self.late_pcm_frames = 0
        self.frames_received = 0
        self.duplicate_frames = 0
        self.out_of_order_frames = 0
        self.gap_frames = 0
        self.first_capture_ts_us: Optional[int] = None
        self.last_capture_ts_us: Optional[int] = None

        self.started_at = time.perf_counter()
        self.first_pcm_at: Optional[float] = None
        self.last_pcm_at: Optional[float] = None
        self.soft_endpoint_at: Optional[float] = None
        self.hard_endpoint_at: Optional[float] = None

        self.partial_text = ""
        self.partial_count = 0
        self.partial_task: Optional[asyncio.Task] = None
        self.soft_pending = False
        # soft_endpoint에서 "지금 바로 한 번 더 인식해서 안정화" 신호를 주기 위한 이벤트.
        # 수신 루프가 STT를 직접 await하면 재발화(soft_endpoint_cancelled)를 제때
        # 처리하지 못하므로, 루프는 신호만 세우고 즉시 반환한다.
        self.wake = asyncio.Event()

        self.turn_task: Optional[asyncio.Task] = None
        self.cancelled = False
        self.finished = False

        # speculative partial STT의 유효성 세대. soft_endpoint 취소나 generation/
        # audio_version 갱신이 있을 때마다 올린다. 이미 스레드풀로 넘어간 partial은
        # 자기가 시작할 때의 epoch를 들고 있다가, 값이 달라졌으면 GPU를 쓰지 않고 빠진다.
        self.speculative_epoch = 0
        self.partial_in_flight = False
        self.reply_streamer = None  # pcm_stream 모드에서만 생성

        # soft endpoint에서 beam=5로 미리 돌려두는 "선행 확정". hard endpoint 때
        # 커밋 오디오가 그대로면 이 결과를 그대로 final로 쓴다(재계산 생략).
        self.spec_final_task: Optional[asyncio.Task] = None
        self.spec_final_bytes: Optional[int] = None   # 시작 시점의 커밋 바이트 수
        self.spec_final_epoch: Optional[int] = None   # 시작 시점의 speculative_epoch

    @property
    def duration_sec(self) -> float:
        """commit_sequence를 반영한, 실제로 인식에 쓰는 오디오 길이."""
        return self.committed_bytes() / 2 / VOICE_STREAM_SAMPLE_RATE

    @property
    def received_duration_sec(self) -> float:
        """commit과 무관하게 실제로 받은 전체 PCM 길이 (진단용)."""
        return len(self.pcm) / 2 / VOICE_STREAM_SAMPLE_RATE

    def committed_bytes(self) -> int:
        """commit_sequence까지의 PCM 바이트 수.

        엣지가 뒤쪽 무음을 잘라낸(trimmed) commit_sequence를 보내는 것이 정상 동작이다.
        commit 이후에도 버퍼가 남아 있다는 이유로 오류를 내면 안 된다 — 그냥 잘라 쓴다.
        commit_sequence를 안 보냈거나 아직 못 받았으면 받은 전체를 쓴다."""
        if self.commit_sequence is None or not self.frame_offsets:
            return len(self.pcm)

        # frame_offsets는 sequence 오름차순(역순 프레임은 버림)이라 이진 탐색이 안전하다.
        index = bisect.bisect_right(self.frame_offsets, (self.commit_sequence, sys.maxsize))
        if index == 0:
            # commit_sequence가 첫 프레임보다도 앞이다 — 정상적으로는 없는 상황.
            # 여기서 0을 돌려주면 발화가 통째로 사라지므로 전체를 쓰고 경고만 남긴다.
            logger.warning(
                f"commit_sequence={self.commit_sequence}가 첫 프레임 sequence="
                f"{self.frame_offsets[0][0]}보다 앞입니다 — 받은 PCM 전체를 사용합니다."
            )
            return len(self.pcm)
        return self.frame_offsets[index - 1][1]

    def audio_float32(self) -> np.ndarray:
        """commit_sequence까지의 int16 PCM을 STT가 기대하는 float32([-1,1])로 변환한다.

        bytearray를 복사해서 frombuffer에 넘긴다 — 수신 루프가 같은 bytearray에 계속
        append하는 중이라, 복사 없이 뷰를 만들면 추론 도중 버퍼가 재할당되면서
        데이터가 바뀔 수 있다."""
        samples = np.frombuffer(bytes(self.pcm[: self.committed_bytes()]), dtype=np.int16)
        return (samples.astype(np.float32) / 32768.0).clip(-1.0, 1.0)


class ParsedFrame(NamedTuple):
    """바이너리 PCM 프레임 하나를 파싱한 결과."""

    sequence: int
    capture_ts: Optional[int]
    payload: bytes
    format: str  # "ILV1" | "ILPC" | "raw"
    session_uuid: Optional[str] = None
    utterance_uuid: Optional[str] = None
    generation_id: Optional[int] = None
    audio_version: Optional[int] = None


def _parse_pcm_frame(data: bytes, fallback_sequence: int) -> ParsedFrame:
    """바이너리 메시지에서 헤더를 벗겨 sequence/캡처시각/PCM을 뽑는다.

    ILV1 → ILPC → 헤더 없음 순으로 판별한다. 매직이 없으면 서버 카운터로 sequence를
    대체하는데, 이 경우 누락·중복·역순 검증이 불가능하다."""
    if len(data) > _ILV1_HEADER_SIZE and data[:4] == _ILV1_MAGIC:
        (_magic, session_raw, utterance_raw, generation_id,
         audio_version, sequence, captured_ns) = _ILV1_HEADER.unpack_from(data, 0)
        return ParsedFrame(
            sequence=sequence,
            capture_ts=captured_ns,
            payload=data[_ILV1_HEADER_SIZE:],
            format="ILV1",
            session_uuid=_uuid_or_none(session_raw),
            utterance_uuid=_uuid_or_none(utterance_raw),
            generation_id=generation_id,
            audio_version=audio_version,
        )

    if len(data) > _FRAME_HEADER_SIZE and data[:4] == _FRAME_MAGIC:
        _magic, sequence, capture_ts_us = _FRAME_HEADER.unpack_from(data, 0)
        return ParsedFrame(
            sequence=sequence,
            capture_ts=capture_ts_us,
            payload=data[_FRAME_HEADER_SIZE:],
            format="ILPC",
        )

    return ParsedFrame(
        sequence=fallback_sequence, capture_ts=None, payload=data, format="raw"
    )


def _uuid_or_none(raw: bytes) -> Optional[str]:
    """16바이트 raw UUID를 문자열로. 전부 0이거나 형식이 깨졌으면 None (진단용이라 실패해도 무해)."""
    if not raw or raw == b"\x00" * 16:
        return None
    try:
        return str(uuid.UUID(bytes=raw))
    except (ValueError, TypeError):
        return None


def _validate_pcm_payload(payload: bytes) -> None:
    if not payload:
        raise ProtocolError("PCM 페이로드가 비어 있습니다.")
    if len(payload) % 2 != 0:
        raise ProtocolError(
            f"PCM 길이가 홀수 바이트입니다({len(payload)}) — int16 정렬이 맞지 않습니다."
        )
    if VOICE_STREAM_STRICT_FRAME_SIZE and len(payload) != VOICE_STREAM_FRAME_BYTES:
        raise ProtocolError(
            f"프레임 크기가 규격과 다릅니다: {len(payload)} bytes "
            f"(기대 {VOICE_STREAM_FRAME_BYTES} bytes = {VOICE_STREAM_FRAME_MS}ms)."
        )


def _apply_generation(utt: "_Utterance", msg: dict, source: str) -> bool:
    """이벤트에 실려온 최신 generation_id / audio_version으로 발화 상태를 갱신한다.

    엣지는 soft endpoint를 취소하고 재발화할 때마다 이 값을 올린다. 서버가
    utterance_started 시점의 값을 계속 들고 있으면, 최종 응답에 옛 값이 실려 나가서
    엣지가 정상 WAV를 stale reply로 보고 버린다 (실측: 엣지 generation=6/version=4인데
    서버가 generation=2/version=0으로 응답 → voice_stream_stale_reply_discarded).

    envelope()와 log_event()가 이 필드를 호출 시점에 읽으므로, 여기서 갱신하면
    이후 나가는 모든 이벤트(ack/partial/final/llm_result/reply_*)에 최신 값이 실린다.

    갱신이 있었으면 True — 호출자는 speculative epoch를 올려 진행 중인 작업을 무효화한다."""
    changed = False
    for field in ("generation_id", "audio_version"):
        raw = msg.get(field)
        if raw is None:
            continue
        try:
            value = int(raw)
        except (TypeError, ValueError):
            logger.warning(f"{source}.{field}가 정수가 아닙니다 (무시): {raw!r}")
            continue
        if getattr(utt, field) != value:
            logger.info(
                f"{source}: {field} {getattr(utt, field)} → {value} "
                f"(utterance_id={utt.utterance_id})"
            )
            setattr(utt, field, value)
            changed = True
    return changed


def _apply_commit_sequence(utt: "_Utterance", msg: dict, source: str) -> None:
    """soft/hard endpoint에 실려온 commit_sequence를 발화 상태에 반영한다.

    엣지가 뒤쪽 무음을 잘라낸 값을 보내는 것이 정상이다 — commit 이후에 버퍼가 남아
    있어도 오류를 내지 않고 그냥 잘라 쓴다. 값이 없으면 받은 PCM 전체를 쓴다."""
    raw = msg.get("commit_sequence")
    if raw is None:
        return
    try:
        commit_sequence = int(raw)
    except (TypeError, ValueError):
        logger.warning(f"{source}.commit_sequence가 정수가 아닙니다 (무시): {raw!r}")
        return

    utt.commit_sequence = commit_sequence
    if utt.expected_sequence is not None and commit_sequence >= utt.expected_sequence:
        # 아직 도착하지 않은 프레임까지 커밋하겠다는 뜻 — 받은 만큼만 쓰면 된다.
        # (엣지가 먼저 보낸 경우로, 오류가 아니다.)
        logger.info(
            f"{source}.commit_sequence={commit_sequence}가 마지막 수신 sequence="
            f"{utt.expected_sequence - 1}보다 뒤입니다 — 받은 PCM 전체를 사용합니다."
        )


def _build_server_timing(utt, times: dict, reply_start_at) -> dict:
    """reply_end에 실을 서버 내부 구간 지연(ms). 핸드오프 24번 문서 7절 요청.

    Orin의 voice_latency.jsonl에서 server_* 구간이 전부 null이라 "폰 재생까지 총 지연"
    중 STT/LLM/TTS 비중을 분리할 수 없었다. REST에는 x-elapsed-sec가 있는데 WS 경로에
    대응 값이 없었기 때문이다.

    ⚠ 키 이름은 docs/17_integrated_api_spec의 server_timing 규격으로 확인해야 한다.
       여기서는 24번 문서 7절이 나열한 Orin 측 컬럼명에서 server_ 접두사를 뗀 형태를
       썼다. 어긋나더라도 Orin은 지금처럼 null을 보게 되므로 회귀는 아니다.

    두 응답 모드(wav_complete / pcm_stream)가 각자 reply_end를 보내므로 공통으로 쓴다 —
    한쪽에만 넣으면 기본 모드인 wav_complete에서 계속 비어 보인다(실측 확인)."""
    timing: dict = {}
    hard = getattr(utt, "hard_endpoint_at", None)
    if hard is not None:
        if "stt_final" in times:
            timing["hard_endpoint_to_stt_final"] = round((times["stt_final"] - hard) * 1000, 1)
        if reply_start_at is not None:
            timing["hard_endpoint_to_reply"] = round((reply_start_at - hard) * 1000, 1)
    last_pcm = getattr(utt, "last_pcm_at", None)
    if last_pcm is not None and reply_start_at is not None:
        timing["last_pcm_to_reply"] = round((reply_start_at - last_pcm) * 1000, 1)
    return timing


def _server_reply_audio_modes() -> list:
    """서버가 지원하는 응답 오디오 모드. 기능 플래그가 꺼지면 pcm_stream을 광고하지 않는다."""
    modes = []
    if VOICE_STREAM_PCM_REPLY_ENABLED:
        modes.append(REPLY_AUDIO_MODE_PCM)
    modes.append(REPLY_AUDIO_MODE_WAV)
    return modes


def _select_reply_audio_mode(client_modes) -> str:
    """session_start의 reply_audio_modes와 서버 지원 목록의 첫 교집합을 고른다.

    클라이언트가 안 보냈거나(구버전 Orin) 서버 플래그가 꺼졌으면 wav_complete로
    떨어진다 — 서버를 먼저 배포해도 기존 클라이언트가 깨지지 않는 지점이다."""
    supported = _server_reply_audio_modes()
    if not isinstance(client_modes, list) or not client_modes:
        return REPLY_AUDIO_MODE_DEFAULT
    for mode in client_modes:
        if isinstance(mode, str) and mode in supported:
            return mode
    logger.warning(
        f"클라이언트가 요청한 reply_audio_modes={client_modes} 중 지원 가능한 게 없어 "
        f"{REPLY_AUDIO_MODE_DEFAULT}로 처리합니다 (서버 지원={supported})."
    )
    return REPLY_AUDIO_MODE_DEFAULT


class ReplyQueueOverflow(Exception):
    """송신 대기 큐가 상한을 넘었다. TTS 생성 스레드에서 던져 해당 턴을 중단시킨다."""


class _ReplyStreamer:
    """TTS 청크를 받는 즉시 WebSocket으로 흘려보내는 송신기 (pcm_stream 모드).

    구조:
        TTS producer thread → (thread-safe enqueue) → bounded deque
                            → sender task → send_bytes

    producer 스레드에서 절대 직접 송신하지 않는다. 직접 송신하면
    run_coroutine_threadsafe(...).result()로 스레드가 네트워크 완료까지 멈추고,
    그러면 GPT-SoVITS HTTP 스트림 소비가 밀려 합성 자체가 느려진다
    (스트리밍하려다 오히려 손해 보는 구조).

    순서 보장: deque + 단일 sender task라 GPT-SoVITS 콜백 순서가 그대로 유지된다.
    reply_start는 첫 청크를 실제로 보내기 직전에 sender가 보낸다 — 그래야
    "reply_start 다음에 첫 binary"가 항상 성립한다."""

    def __init__(self, utt: "_Utterance", *, envelope: dict, send_json, send_bytes,
                 log_event, loop: asyncio.AbstractEventLoop, maxsize: int):
        self._utt = utt
        self._envelope = envelope
        self._send_json = send_json
        self._send_bytes = send_bytes
        self._log_event = log_event
        self._loop = loop
        self._maxsize = maxsize

        self._buf: deque = deque()
        self._lock = threading.Lock()
        self._wake = asyncio.Event()
        self._producer_done = False
        self.overflow = False
        self.cancelled_reason: Optional[str] = None

        # 취소 판정 기준 — 이 값이 바뀌면 이후 청크를 보내지 않는다.
        self._generation_id = utt.generation_id
        self._audio_version = utt.audio_version

        self.started = False
        self.total_bytes = 0
        self.total_chunks = 0
        self.reply_start_at: Optional[float] = None
        self.first_chunk_sent_at: Optional[float] = None
        self.max_queue_depth = 0

    # ---------------------------------------------------------------- producer
    def enqueue(self, chunk: bytes) -> None:
        """TTS 워커 스레드에서 호출된다. 절대 블로킹하지 않는다."""
        with self._lock:
            if len(self._buf) >= self._maxsize:
                self.overflow = True
                self._loop.call_soon_threadsafe(self._wake.set)
                raise ReplyQueueOverflow(
                    f"응답 송신 큐가 가득 찼습니다 (상한 {self._maxsize}청크) — "
                    f"네트워크가 TTS 생성 속도를 따라가지 못합니다."
                )
            self._buf.append(chunk)
            depth = len(self._buf)
        self.max_queue_depth = max(self.max_queue_depth, depth)
        self._loop.call_soon_threadsafe(self._wake.set)

    def mark_producer_done(self) -> None:
        """TTS 합성이 끝났다. 남은 큐를 비운 뒤 sender가 정상 종료한다."""
        with self._lock:
            self._producer_done = True
        self._loop.call_soon_threadsafe(self._wake.set)

    # ------------------------------------------------------------------ sender
    def _still_valid(self) -> bool:
        """매 청크 직전 검사. 취소된 generation/version의 청크는 내보내지 않는다."""
        return (
            not self._utt.cancelled
            and self._utt.generation_id == self._generation_id
            and self._utt.audio_version == self._audio_version
        )

    def cancel(self, reason: str) -> None:
        """큐를 즉시 비우고 sender를 끝낸다 (utterance_cancelled, 상위 경고 선점 등).

        turn_finished는 정상 종료 후 정리 호출이라 취소로 기록하지 않는다."""
        with self._lock:
            dropped = len(self._buf)
            self._buf.clear()
            self._producer_done = True
        self._loop.call_soon_threadsafe(self._wake.set)

        if reason == "turn_finished" and dropped == 0:
            return
        if self.cancelled_reason is None:
            self.cancelled_reason = reason
            self._log_event("reply_stream_cancelled", self._utt, reason=reason,
                            dropped_chunks=dropped, sent_chunks=self.total_chunks)
        logger.info(f"응답 송신 큐 폐기: {dropped}청크 (사유={reason})")

    async def run(self) -> None:
        try:
            while True:
                chunk = None
                with self._lock:
                    if self._buf:
                        chunk = self._buf.popleft()
                        depth = len(self._buf)
                    elif self._producer_done or self.overflow:
                        return

                if chunk is None:
                    await self._wake.wait()
                    self._wake.clear()
                    continue

                if not self._still_valid():
                    # 매 청크 직전 검사 — 취소된 generation의 청크는 내보내지 않는다.
                    self.cancel("stale_generation")
                    return

                if not self.started:
                    await self._emit_reply_start()

                await self._send_bytes(chunk)
                self.total_bytes += len(chunk)
                self.total_chunks += 1

                if self.first_chunk_sent_at is None:
                    self.first_chunk_sent_at = time.perf_counter()
                    self._log_event("reply_first_chunk_sent", self._utt,
                                    bytes=len(chunk), queue_depth=depth)
                elif VOICE_STREAM_LOG_EVERY_CHUNK:
                    self._log_event("reply_chunk_sent", self._utt,
                                    chunk_sequence=self.total_chunks - 1,
                                    bytes=len(chunk), queue_depth=depth)
        except asyncio.CancelledError:
            self.cancelled_reason = self.cancelled_reason or "task_cancelled"
            raise

    async def _emit_reply_start(self) -> None:
        self.started = True
        self.reply_start_at = time.perf_counter()
        await self._send_json({
            "type": "reply_start", **self._envelope,
            "content_type": "audio/pcm",
            "sample_rate": TTS_OUTPUT_SAMPLE_RATE,
            "channels": TTS_OUTPUT_CHANNELS,
            "sample_format": TTS_OUTPUT_SAMPLE_FORMAT,
        })
        self._log_event("reply_start_sent", self._utt, content_type="audio/pcm")


def _pcm_chunks_to_wav_bytes(chunks: list) -> bytes:
    """TTS raw int16 PCM 청크들을 완성된 WAV 파일 바이트로 조립한다.

    (엔드투엔드 출력 스트리밍 작업에서 이 함수 사용이 제거될 예정 — 모듈 docstring 참고.)"""
    pcm = np.frombuffer(b"".join(chunks), dtype=np.int16)
    buf = io.BytesIO()
    sf.write(buf, pcm, TTS_OUTPUT_SAMPLE_RATE, format="WAV", subtype="PCM_16")
    return buf.getvalue()


@router.websocket("/ws/voice-stream")
async def voice_stream(websocket: WebSocket) -> None:
    await websocket.accept()

    session_id: Optional[str] = None
    current: Optional[_Utterance] = None
    headerless_warned = False
    # 세션 단위로 한 번 정하고 세션 내내 바꾸지 않는다 (문서 규칙).
    reply_audio_mode: str = REPLY_AUDIO_MODE_DEFAULT

    # 모든 송신(JSON 이벤트 + 바이너리)을 직렬화해 프레임 순서가 깨지지 않게 한다.
    # (/ws/voice와 같은 이유 — partial STT 태스크, 턴 태스크, 수신 루프가 동시에 보낸다.)
    send_lock = asyncio.Lock()

    async def send_json(payload: dict) -> None:
        async with send_lock:
            await websocket.send_json(payload)

    async def send_bytes(data: bytes) -> None:
        async with send_lock:
            await websocket.send_bytes(data)

    def log_event(name: str, utt: Optional[_Utterance] = None, **extra) -> None:
        """업무 전달 문서가 요구한 시각 로그. 항상 같은 키 집합으로 남겨서
        session_id/utterance_id/generation_id/audio_version/sequence로 대조할 수 있게 한다."""
        fields = {
            "session_id": session_id,
            "utterance_id": utt.utterance_id if utt else None,
            "generation_id": utt.generation_id if utt else None,
            "audio_version": utt.audio_version if utt else None,
            "sequence": (utt.expected_sequence - 1) if (utt and utt.frames_received) else None,
        }
        fields.update(extra)
        latency_logger.info(
            f"{name} " + " ".join(f"{k}={v}" for k, v in fields.items() if v is not None)
        )

    def is_live(utt: _Utterance) -> bool:
        """이 발화의 결과를 아직 내보내도 되는지. 취소됐거나 이미 다른 발화로
        교체됐으면 False — 취소된 generation_id/audio_version의 결과는 전송하지 않는다."""
        return (not utt.cancelled) and current is utt

    def envelope(utt: _Utterance) -> dict:
        env = {
            "session_id": session_id,
            "utterance_id": utt.utterance_id,
            "generation_id": utt.generation_id,
            "audio_version": utt.audio_version,
        }
        # intervention_request는 request_id / request_kind 를 reply_start~reply_end 와
        # error 전 구간에 요청과 동일하게 반사해야 한다 (docs/23).
        if utt.request_id is not None:
            env["request_id"] = utt.request_id
            env["request_kind"] = utt.request_kind or "intervention"
        return env

    async def send_if_live(utt: _Utterance, payload: dict) -> bool:
        if not is_live(utt):
            logger.info(
                f"[{session_id}] 취소된 발화의 결과 폐기: type={payload.get('type')} "
                f"utterance_id={utt.utterance_id} generation_id={utt.generation_id} "
                f"audio_version={utt.audio_version}"
            )
            return False
        await send_json(payload)
        return True

    def cancel_utterance(utt: _Utterance, reason: str) -> None:
        utt.cancelled = True
        # 송신 대기 중인 응답 PCM을 즉시 비운다 — 취소 후 이전 청크가 더 나가면 안 된다.
        if utt.reply_streamer is not None:
            utt.reply_streamer.cancel(reason)
        # 스레드풀에 이미 넘어간 STT는 asyncio cancel로 못 멈춘다. epoch를 올려두면
        # 그 작업들이 GPU 추론을 시작하기 전에 스스로 빠진다 (stt_service.should_run).
        utt.speculative_epoch += 1
        utt.wake.clear()
        for task in (utt.partial_task, utt.turn_task, utt.spec_final_task):
            if task is not None and not task.done():
                task.cancel()
        utt.partial_task = None
        utt.turn_task = None
        logger.info(f"[{session_id}] 발화 취소 (utterance_id={utt.utterance_id}, 사유={reason})")

    # ------------------------------------------------------------------ 선행 partial STT
    def invalidate_speculative(utt: _Utterance, reason: str) -> None:
        """진행 중이거나 대기 중인 speculative partial STT를 즉시 무효화한다.

        **끝날 때까지 기다리지 않는다.** 이미 GPU 추론에 들어간 건 멈출 수 없으니
        그대로 두되, 아직 lock을 못 잡은 작업은 stt_service의 should_run 체크에서
        추론을 시작하지도 못하고 빠진다. 결과는 어느 쪽이든 전송하지 않는다."""
        utt.speculative_epoch += 1
        utt.wake.clear()
        # soft에서 돌려둔 선행 확정도 같이 버린다 (오디오가 달라졌으므로 재사용 불가).
        if utt.spec_final_task is not None and not utt.spec_final_task.done():
            utt.spec_final_task.cancel()
        utt.spec_final_task = None
        utt.spec_final_bytes = None
        utt.spec_final_epoch = None
        logger.info(
            f"[{session_id}] speculative STT 무효화 (epoch={utt.speculative_epoch}, "
            f"사유={reason}, utterance_id={utt.utterance_id})"
        )

    async def run_partial_once(utt: _Utterance, *, reason: str) -> None:
        """누적 PCM snapshot을 한 번 인식해서 stt_partial을 보낸다."""
        if utt.duration_sec * 1000 < STT_PARTIAL_MIN_AUDIO_MS:
            return
        # 같은 발화에서 speculative STT는 최대 1개만 in-flight.
        if utt.partial_in_flight:
            logger.info(f"[{session_id}] 이전 partial이 아직 진행 중 — 이번 주기는 건너뜁니다.")
            return

        epoch = utt.speculative_epoch

        def still_valid() -> bool:
            """스레드 안에서 호출된다 — 여기서 False면 GPU 추론을 시작하지 않는다.
            hard endpoint가 도착했으면 final이 최우선이므로 speculative는 전부 포기한다."""
            return (
                utt.speculative_epoch == epoch
                and not utt.cancelled
                and utt.hard_endpoint_at is None
                and current is utt
            )

        audio = utt.audio_float32()
        snapshot_sec = len(audio) / VOICE_STREAM_SAMPLE_RATE

        utt.partial_in_flight = True
        try:
            text = await run_in_threadpool(
                stt_service.transcribe_partial,
                audio,
                log_context=(
                    f" utterance_id={utt.utterance_id} generation_id={utt.generation_id}"
                    f" audio_version={utt.audio_version} epoch={epoch}"
                ),
                should_run=still_valid,
            )
        finally:
            utt.partial_in_flight = False

        # 인식이 도는 동안 취소됐으면 결과를 버린다 (전송하지 않는다).
        if not still_valid():
            logger.info(
                f"[{session_id}] 폐기된 speculative partial 결과 (epoch={epoch} → "
                f"{utt.speculative_epoch}, utterance_id={utt.utterance_id})"
            )
            return
        if not is_live(utt):
            return

        utt.partial_count += 1
        if utt.partial_count == 1:
            log_event(
                "stt_partial_first", utt,
                from_first_pcm_ms=round(
                    (time.perf_counter() - (utt.first_pcm_at or utt.started_at)) * 1000
                ),
            )
        utt.partial_text = text
        await send_if_live(utt, {
            "type": "stt_partial", **envelope(utt),
            "text": text, "index": utt.partial_count,
            "audio_sec": round(snapshot_sec, 3), "reason": reason,
        })

    async def run_speculative_final(utt: _Utterance) -> Optional[str]:
        """soft endpoint 시점의 커밋 오디오를 **final과 같은 beam=5로** 미리 인식한다.

        엣지는 soft(100ms 무음) 뒤 500ms를 더 기다렸다가 hard를 보낸다. 그 창을 놀리지
        않고 확정 품질로 미리 돌려두면, hard에서 오디오가 그대로일 때 재계산 없이
        바로 LLM·TTS로 넘어갈 수 있다.

        일부러 hard_endpoint_at을 유효성 검사에 넣지 않는다 — 다른 speculative 작업과
        달리, hard가 도착하는 것이 이 결과를 **쓰는** 시점이기 때문이다. 무효화는
        재발화(soft 취소)나 발화 취소로만 일어난다."""
        # 스냅샷은 태스크 생성 시점에 handle_soft_endpoint가 이미 기록해뒀다.
        # 여기서 기록하면 태스크가 스케줄되기 전에 finish_turn이 읽어 어긋날 수 있다.
        epoch = utt.spec_final_epoch
        pcm_len = utt.spec_final_bytes
        if not pcm_len:
            return None

        def still_valid() -> bool:
            return (
                not utt.cancelled
                and utt.speculative_epoch == epoch
                and current is utt
            )

        audio = utt.audio_float32()

        text = await run_in_threadpool(
            stt_service.transcribe_final,
            audio,
            kind="final-speculative",
            log_context=(
                f" utterance_id={utt.utterance_id} generation_id={utt.generation_id}"
                f" audio_version={utt.audio_version} epoch={epoch}"
            ),
            should_run=still_valid,
        )
        if not still_valid():
            logger.info(
                f"[{session_id}] 선행 확정 폐기 (epoch={epoch} → {utt.speculative_epoch}, "
                f"utterance_id={utt.utterance_id})"
            )
            return None

        # 안정화된 결과를 partial로 통지한다(클라이언트 계약은 그대로 — 품질만 올라갔다).
        utt.partial_count += 1
        utt.partial_text = text
        await send_if_live(utt, {
            "type": "stt_partial", **envelope(utt),
            "text": text, "index": utt.partial_count,
            "audio_sec": round(pcm_len / 2 / VOICE_STREAM_SAMPLE_RATE, 3),
            "reason": "soft_endpoint",
        })
        log_event("stt_speculative_final", utt,
                  text_len=len(text), audio_bytes=pcm_len)
        return text

    async def partial_loop(utt: _Utterance) -> None:
        """발화가 진행되는 동안 선행 인식을 돌린다.

        태스크 하나가 순차로 돌기 때문에 partial은 항상 한 번에 하나만 in-flight다 —
        인식이 주기보다 오래 걸려도 큐가 쌓이지 않고 '끝나면 다음'으로 자연스럽게 밀린다
        (STT 추론 lock 경합 방지).

        soft_endpoint는 utt.wake로 즉시 한 번 더 돌리게 하고, 그 뒤로는 hard_endpoint나
        재발화(soft_endpoint_cancelled)가 올 때까지 새 partial을 시작하지 않는다."""
        interval = STT_PARTIAL_INTERVAL_MS / 1000
        while True:
            try:
                await asyncio.wait_for(utt.wake.wait(), timeout=interval)
                utt.wake.clear()
                reason = "soft_endpoint"
            except asyncio.TimeoutError:
                reason = "interval"

            if not is_live(utt) or utt.hard_endpoint_at is not None:
                return
            # soft endpoint 이후 주기 partial은 멈춘다 — "STT를 종료하지 않고
            # partial 결과만 안정화한다"에 해당(안정화 1회는 위 wake 경로로 수행).
            if reason == "interval" and utt.soft_pending:
                continue

            try:
                await run_partial_once(utt, reason=reason)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.warning(f"[{session_id}] partial STT 실패(무시하고 계속): {e}")

    # ------------------------------------------------------------------ 턴 확정
    async def finish_turn(utt: _Utterance) -> None:
        """hard endpoint 이후: STT final 확정 → LLM → TTS → 응답 WAV 전송."""
        if utt.partial_task is not None and not utt.partial_task.done():
            utt.partial_task.cancel()
        utt.partial_task = None

        if not is_live(utt):
            # hard_endpoint와 태스크 시작 사이에 취소됐다 — STT/LLM/TTS를 아예 돌리지 않는다.
            return

        # intervention_request: 마이크 음성이 없으므로 PCM 검사와 STT를 건너뛴다.
        # stt_partial / stt_final 도 보내지 않는다 (docs/23 "서버 응답 규격").
        if utt.preset_text is None and utt.duration_sec <= 0:
            await send_if_live(utt, {
                "type": "error", **envelope(utt), "stage": "protocol",
                "message": (
                    "인식할 PCM이 없습니다 "
                    f"(수신 {utt.frames_received}프레임, commit_sequence={utt.commit_sequence})."
                ),
            })
            return

        # --- STT final ---
        # soft endpoint에서 beam=5로 미리 돌려둔 "선행 확정"이 있고 그 사이 오디오가
        # 바뀌지 않았다면 재계산하지 않는다. 아직 돌고 있으면 새로 시작하는 대신
        # 그것을 기다린다 — 500ms 먼저 출발했으므로 남은 시간만 기다리면 된다.
        # 품질은 동일하다(같은 beam=5, 같은 오디오).
        final_start = time.perf_counter()
        # 구간 타임스탬프 모음. STT 완료 시점부터 담아야 reply_end의 server_timing에
        # hard_endpoint_to_stt_final을 채울 수 있어서 LLM·TTS 블록보다 먼저 만든다
        # (핸드오프 24번 문서 7절 요청).
        times: dict = {}
        user_text: Optional[str] = None
        spec = utt.spec_final_task
        committed = utt.committed_bytes()
        spec_usable = (
            spec is not None
            and utt.spec_final_epoch == utt.speculative_epoch
            and utt.spec_final_bytes == committed
        )

        if utt.preset_text is not None:
            # 선제 개입: STT를 돌리지 않고 미리 정해진 텍스트(보통 빈 문자열)를 쓴다.
            # spec_usable 계산은 위에서 이미 끝났지만 어차피 PCM이 없어 False다.
            user_text = utt.preset_text
            times["stt_final"] = time.perf_counter()
            spec_usable = False

        if spec_usable:
            try:
                user_text = await spec
            except asyncio.CancelledError:
                # 선행 확정만 취소된 것이면 재계산으로 떨어지고, 이 턴 자체가 취소된
                # 것이면 그대로 전파해야 한다 — 둘을 구분한다.
                if spec.cancelled():
                    logger.info(f"[{session_id}] 선행 확정이 취소됨 — 재계산합니다.")
                    user_text = None
                else:
                    raise
            except Exception as e:
                logger.warning(f"[{session_id}] 선행 확정 실패 — 재계산합니다: {e}")
                user_text = None
            if user_text is not None:
                log_event(
                    "stt_final_reused_speculative", utt,
                    waited_ms=round((time.perf_counter() - final_start) * 1000),
                    audio_bytes=committed,
                )
        elif spec is not None and not spec.done():
            # 오디오가 달라졌다(재발화 등) — 낡은 선행 확정은 버린다.
            logger.info(
                f"[{session_id}] 선행 확정 무효 (오디오 {utt.spec_final_bytes}→{committed} bytes) "
                f"— 재계산합니다."
            )
            spec.cancel()

        if user_text is None:
            # 주의: 직전 partial이 아직 STT 추론 lock을 쥐고 있으면 여기서 그만큼 기다린다.
            # partial 태스크를 cancel해도 이미 threadpool로 넘어간 추론은 멈출 수 없다.
            try:
                user_text = await run_in_threadpool(
                    stt_service.transcribe_final,
                    utt.audio_float32(),
                    log_context=f" utterance_id={utt.utterance_id} generation_id={utt.generation_id}",
                )
            except Exception as e:
                logger.error(f"[{session_id}] STT final 실패: {e}")
                await send_if_live(utt, {
                    "type": "error", **envelope(utt), "stage": "stt", "message": str(e),
                })
                return

        if not is_live(utt):
            return

        # 선제 개입은 STT를 돌리지 않았으므로 stt_final을 보내지 않는다 (docs/23).
        if utt.preset_text is None:
            times["stt_final"] = time.perf_counter()
            log_event(
                "stt_final", utt, text_len=len(user_text),
                final_stt_ms=round((time.perf_counter() - final_start) * 1000),
                from_hard_endpoint_ms=round((time.perf_counter() - utt.hard_endpoint_at) * 1000),
                from_last_pcm_ms=round((time.perf_counter() - (utt.last_pcm_at or utt.started_at)) * 1000),
                partial_count=utt.partial_count,
            )
            await send_if_live(utt, {
                "type": "stt_final", **envelope(utt),
                "text": user_text,
                "audio_sec": round(utt.duration_sec, 3),
                "received_audio_sec": round(utt.received_duration_sec, 3),
                "frames": utt.frames_received,
                "commit_sequence": utt.commit_sequence,
                "frame_format": utt.frame_format,
                "partial_count": utt.partial_count,
            })

        # 유효 발화가 없으면 LLM·TTS를 실행하지 않는다 (완료 기준 항목).
        # 개입은 사용자 발화가 없는 것이 정상이므로 이 검사에서 제외한다.
        if utt.preset_text is None and not user_text.strip():
            logger.info(f"[{session_id}] STT 결과가 비어 있어 LLM·TTS를 실행하지 않습니다.")
            await send_if_live(utt, {
                "type": "turn_skipped", **envelope(utt),
                "reason": "empty_transcript",
                "message": "인식된 발화가 없어 응답을 생성하지 않았습니다.",
            })
            utt.finished = True
            return

        # --- LLM · TTS ---
        loop = asyncio.get_running_loop()
        chunks: list = []          # wav_complete 모드에서만 사용
        llm_sentences: list = []
        streaming = reply_audio_mode == REPLY_AUDIO_MODE_PCM
        # times는 위(STT final 앞)에서 이미 만들었다 — 여기서 다시 초기화하면
        # stt_final 타임스탬프가 지워져 server_timing이 비게 된다.

        streamer: Optional[_ReplyStreamer] = None
        sender_task: Optional[asyncio.Task] = None
        if streaming:
            streamer = _ReplyStreamer(
                utt, envelope=envelope(utt), send_json=send_json, send_bytes=send_bytes,
                log_event=log_event, loop=loop, maxsize=VOICE_STREAM_REPLY_QUEUE_MAXSIZE,
            )
            utt.reply_streamer = streamer
            sender_task = asyncio.create_task(streamer.run())

        def on_llm_first_token() -> None:
            log_event("lm_first_token", utt)

        def on_llm_sentence(text: str) -> None:
            llm_sentences.append(text)
            asyncio.run_coroutine_threadsafe(
                send_if_live(utt, {"type": "llm_result", **envelope(utt), "text": text}), loop
            ).result(timeout=10)

        def on_tts_request(text: str) -> None:
            times["tts_request"] = time.perf_counter()
            log_event("tts_request_started", utt, text_len=len(text))

        def on_audio_chunk(chunk: bytes) -> None:
            """TTS 워커 스레드에서 호출된다 — 여기서 네트워크 I/O를 기다리면 안 된다."""
            if "tts_first_pcm" not in times:
                times["tts_first_pcm"] = time.perf_counter()
                log_event("tts_first_pcm_generated", utt, bytes=len(chunk))
            if utt.cancelled:
                return  # 취소된 발화의 오디오는 모으지도, 보내지도 않는다.
            if streamer is not None:
                streamer.enqueue(chunk)  # 큐가 가득 차면 ReplyQueueOverflow
            else:
                chunks.append(chunk)

        async def finalize_stream() -> None:
            """sender가 남은 큐를 다 보낼 때까지 기다린다."""
            if streamer is not None:
                streamer.mark_producer_done()
            if sender_task is not None:
                try:
                    await asyncio.wait_for(asyncio.shield(sender_task), timeout=60)
                except asyncio.TimeoutError:
                    logger.error(f"[{session_id}] 응답 송신 태스크가 시간 내 끝나지 않아 취소합니다.")
                    sender_task.cancel()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.error(f"[{session_id}] 응답 송신 태스크 오류: {e}")

        log_event("lm_started", utt, text_len=len(user_text))
        try:
            if utt.direct_tts_text is not None:
                # 휴게소 안내 알림: 템플릿으로 만든 문장을 그대로 합성한다.
                # STT·LLM 둘 다 타지 않아 TTS 시간만 든다.
                await run_in_threadpool(
                    pipeline.run_tts_only_turn,
                    session_id,
                    utt.direct_tts_text,
                    on_audio_chunk,
                    DEFAULT_VOICE_PROFILE_ID,
                    context=utt.context,
                    on_llm_sentence=on_llm_sentence,
                    on_tts_request=on_tts_request,
                )
            elif utt.request_id is not None:
                # 선제 개입: STT 없이 context만으로 경고 문장을 만들고, 규칙 위반이면
                # Orin이 준 fallback_speech_text로 대체한다 (docs/23).
                constraints = utt.speech_constraints or {}
                await run_in_threadpool(
                    pipeline.run_intervention_turn,
                    session_id,
                    utt.context or {},
                    on_audio_chunk,
                    DEFAULT_VOICE_PROFILE_ID,
                    on_llm_sentence=on_llm_sentence,
                    on_tts_request=on_tts_request,
                    max_sentences=min(2, int(constraints.get("max_sentences") or 2)),
                    max_characters=int(constraints.get("max_characters") or 80),
                    fallback_speech_text=utt.fallback_speech_text,
                )
            elif (joke_text := joke_router.handle(session_id, user_text, utt.context)) is not None:
                # 아재개그 문답: 수수께끼 출제와 채점은 1.3B 범위 밖이라 템플릿으로 고정한다.
                # 문장이 고정이므로 audio_cache 에 그대로 적중한다 (개입 템플릿과 같은 구조).
                await run_in_threadpool(
                    pipeline.run_tts_only_turn,
                    session_id,
                    joke_text,
                    on_audio_chunk,
                    DEFAULT_VOICE_PROFILE_ID,
                    context=utt.context,
                    on_llm_sentence=on_llm_sentence,
                    on_tts_request=on_tts_request,
                )
            else:
                await run_in_threadpool(
                    pipeline.run_text_turn,
                    session_id,
                    user_text,
                    on_audio_chunk,
                    DEFAULT_VOICE_PROFILE_ID,
                    on_llm_sentence=on_llm_sentence,
                    context=utt.context,
                    on_llm_first_token=on_llm_first_token,
                    on_tts_request=on_tts_request,
                )
            times["tts_finished"] = time.perf_counter()
            if "tts_first_pcm" in times:
                log_event(
                    "tts_finished", utt,
                    tts_total_ms=round((times["tts_finished"] - times["tts_request"]) * 1000),
                    from_first_pcm_ms=round(
                        (times["tts_finished"] - times["tts_first_pcm"]) * 1000
                    ),
                )
        except pipeline.PipelineStageError as e:
            # 큐 오버플로는 네트워크가 TTS 생성 속도를 못 따라간 것이라 원인을 구분해 알린다.
            overflow = streamer is not None and streamer.overflow
            if overflow:
                log_event("reply_stream_queue_overflow", utt,
                          maxsize=VOICE_STREAM_REPLY_QUEUE_MAXSIZE,
                          sent_chunks=streamer.total_chunks)
            logger.error(f"[{session_id}] 파이프라인 실패 (stage={e.stage}): {e.message}")
            if streamer is not None:
                streamer.cancel("queue_overflow" if overflow else "pipeline_failed")
                if sender_task is not None and not sender_task.done():
                    sender_task.cancel()
            await send_if_live(utt, {
                "type": "error", **envelope(utt), "stage": e.stage,
                "code": "pipeline_failed", "message": e.message,
            })
            return
        except Exception as e:
            logger.error(f"[{session_id}] 예기치 못한 오류: {e}")
            if streamer is not None:
                streamer.cancel("internal_error")
                if sender_task is not None and not sender_task.done():
                    sender_task.cancel()
            await send_if_live(utt, {
                "type": "error", **envelope(utt), "stage": "internal", "message": str(e),
            })
            return

        await finalize_stream()

        if not is_live(utt):
            return

        # --- 응답 마무리 ---
        if streaming:
            if streamer.cancelled_reason is not None:
                logger.info(
                    f"[{session_id}] 응답 스트림이 취소돼 reply_end를 보내지 않습니다 "
                    f"(사유={streamer.cancelled_reason})"
                )
                return
            if streamer.total_chunks == 0:
                await send_if_live(utt, {
                    "type": "turn_skipped", **envelope(utt),
                    "reason": "no_audio_generated",
                    "message": "응답 오디오를 생성하지 못했습니다.",
                })
                utt.finished = True
                return

            timing_ms = {}
            if "tts_request" in times and "tts_first_pcm" in times:
                timing_ms["tts_start_to_first_pcm"] = round(
                    (times["tts_first_pcm"] - times["tts_request"]) * 1000, 1)
            if "tts_first_pcm" in times and "tts_finished" in times:
                timing_ms["tts_first_pcm_to_end"] = round(
                    (times["tts_finished"] - times["tts_first_pcm"]) * 1000, 1)
            if streamer.reply_start_at is not None:
                timing_ms["hard_endpoint_to_reply_start"] = round(
                    (streamer.reply_start_at - utt.hard_endpoint_at) * 1000, 1)

            await send_json({
                "type": "reply_end", **envelope(utt),
                "total_bytes": streamer.total_bytes,
                "total_chunks": streamer.total_chunks,
                "timing_ms": timing_ms,
                "server_timing": _build_server_timing(utt, times, streamer.reply_start_at),
                "llm_text": " ".join(llm_sentences).strip(),
            })
            # 실사용 턴을 학습 형식으로 남긴다 (server/turn_recorder.py 참고).
            # pcm_stream 분기 — wav_complete 분기에도 같은 호출이 있다.
            turn_recorder.record(
                session_id=session_id,
                user_text=user_text,
                assistant_text=" ".join(llm_sentences).strip(),
                context=utt.context,
                kind=utt.request_kind or "conversation",
                turn_ms=timing_ms.get("hard_endpoint_to_reply"),
                audio_sec=utt.duration_sec,
            )
            log_event(
                "reply_end_sent", utt,
                total_bytes=streamer.total_bytes, total_chunks=streamer.total_chunks,
                max_queue_depth=streamer.max_queue_depth,
                turn_ms=round((time.perf_counter() - utt.hard_endpoint_at) * 1000),
            )
            utt.finished = True
            return

        # --- wav_complete (기존 동작, 그대로 유지) ---
        if not chunks:
            await send_if_live(utt, {
                "type": "turn_skipped", **envelope(utt),
                "reason": "no_audio_generated",
                "message": "응답 오디오를 생성하지 못했습니다.",
            })
            utt.finished = True
            return

        wav_bytes = _pcm_chunks_to_wav_bytes(chunks)
        reply_start_at = time.perf_counter()
        if not await send_if_live(utt, {
            "type": "reply_start", **envelope(utt),
            "content_type": "audio/wav",
            "sample_rate": TTS_OUTPUT_SAMPLE_RATE,
            "channels": TTS_OUTPUT_CHANNELS,
            "sample_format": TTS_OUTPUT_SAMPLE_FORMAT,
            "total_bytes": len(wav_bytes),
        }):
            return

        log_event("reply_start_sent", utt, content_type="audio/wav")
        log_event("reply_first_chunk_sent", utt, bytes=len(wav_bytes))
        await send_bytes(wav_bytes)
        # server_timing (핸드오프 24번 문서 7절). 기본 응답 모드가 wav_complete 라서
        # Orin이 실제로 받는 reply_end는 이쪽이다 — PCM 스트리밍 분기에만 넣으면
        # 계속 null로 보인다(실측으로 확인).
        await send_json({
            "type": "reply_end", **envelope(utt),
            "total_bytes": len(wav_bytes),
            "total_chunks": 1,
            "server_timing": _build_server_timing(utt, times, reply_start_at),
            "llm_text": " ".join(llm_sentences).strip(),
        })
        # 실사용 턴 기록 — wav_complete 분기. 현재 Orin 이 이 모드를 쓰고 있으므로
        # 여기가 빠지면 실사용 대화가 통째로 안 남는다.
        _st = _build_server_timing(utt, times, reply_start_at)
        turn_recorder.record(
            session_id=session_id,
            user_text=user_text,
            assistant_text=" ".join(llm_sentences).strip(),
            context=utt.context,
            kind=utt.request_kind or "conversation",
            turn_ms=_st.get("hard_endpoint_to_reply"),
            audio_sec=utt.duration_sec,
        )
        log_event(
            "reply_end_sent", utt, total_bytes=len(wav_bytes), total_chunks=1,
            turn_ms=round((time.perf_counter() - utt.hard_endpoint_at) * 1000),
        )
        utt.finished = True

    async def finish_turn_guarded(utt: _Utterance) -> None:
        """턴 처리를 백그라운드 태스크로 돌릴 때 예외가 조용히 삼켜지지 않게 감싼다."""
        try:
            await finish_turn(utt)
        except asyncio.CancelledError:
            logger.info(f"[{session_id}] 턴 처리 취소됨 (utterance_id={utt.utterance_id})")
            raise
        except Exception as e:
            logger.error(f"[{session_id}] 턴 처리 중 처리되지 않은 오류: {e}")
        finally:
            # 턴이 어떻게 끝났든 송신 태스크를 반드시 정리한다 (태스크/메모리 누수 방지).
            streamer = utt.reply_streamer
            if streamer is not None:
                streamer.cancel("turn_finished")
                utt.reply_streamer = None
            # 성공이든 오류든 이 발화는 끝났다. 다음 utterance_started가 이 발화를
            # "미완료 상태에서 새 발화 시작"으로 오해해 취소 로그를 남기지 않게 한다.
            utt.finished = True

    # ------------------------------------------------------------------ 메시지 핸들러
    async def handle_session_start(msg: dict) -> None:
        nonlocal session_id, reply_audio_mode
        # 클라이언트가 세션 ID를 주면 그대로 쓴다(재연결 시 대화 히스토리 유지 목적).
        # create_session이 아니라 get_history를 쓰는 이유: create_session은 히스토리를
        # 비우기 때문에 재연결마다 LLM이 직전 대화를 잊는다.
        session_id = str(msg.get("session_id") or uuid.uuid4())
        session_manager.get_history(session_id)
        # 아재개그 상태는 한 턴짜리라 재연결에 걸쳐 유지할 이유가 없다. 남겨두면
        # 끊기기 전 낸 문제가 재연결 후 첫 발화를 답으로 오인해 채점해버린다.
        joke_router.reset(session_id)

        reply_audio_mode = _select_reply_audio_mode(msg.get("reply_audio_modes"))
        logger.info(
            f"[{session_id}] voice-stream 세션 시작 "
            f"(reply_audio_mode={reply_audio_mode}, "
            f"클라이언트 요청={msg.get('reply_audio_modes')})"
        )
        latency_logger.info(
            f"reply_audio_mode_selected session_id={session_id} "
            f"mode={reply_audio_mode} client_modes={msg.get('reply_audio_modes')} "
            f"server_pcm_enabled={VOICE_STREAM_PCM_REPLY_ENABLED}"
        )
        await send_json({
            "type": "session_ready",
            "session_id": session_id,
            "protocol_version": VOICE_STREAM_PROTOCOL_VERSION,
            "sample_rate": VOICE_STREAM_SAMPLE_RATE,
            "channels": 1,
            "sample_format": "s16le",
            "frame_ms": VOICE_STREAM_FRAME_MS,
            "frame_samples": VOICE_STREAM_FRAME_SAMPLES,
            "frame_bytes": VOICE_STREAM_FRAME_BYTES,
            # 엣지가 어떤 프레임 형식을 써야 하는지 여기서 알려준다.
            # ILV1이 정식 규격이고, ILPC는 하위 호환으로만 남아 있다.
            "frame_formats": [
                {
                    "magic": _ILV1_MAGIC.decode(),
                    "layout": "!4s16s16sIIQQ",
                    "size": _ILV1_HEADER_SIZE,
                    "byte_order": "big-endian (network)",
                    "fields": [
                        "magic", "session_id_uuid_16b", "utterance_id_uuid_16b",
                        "generation_id_uint32", "audio_version_uint32",
                        "sequence_uint64", "captured_monotonic_ns_uint64",
                    ],
                    "preferred": True,
                },
                {
                    "magic": _FRAME_MAGIC.decode(),
                    "layout": "<4sIQ",
                    "size": _FRAME_HEADER_SIZE,
                    "byte_order": "little-endian",
                    "fields": ["magic", "sequence_uint32_le", "capture_ts_us_uint64_le"],
                    "deprecated": True,
                },
            ],
            # 헤더 없는 raw PCM도 받지만 sequence 검증이 불가능하다.
            "frame_header_optional": True,
            # soft_endpoint / hard_endpoint에 commit_sequence를 실으면 그 sequence까지만
            # 인식한다. 뒤쪽을 잘라낸(trimmed) 값도 정상 입력으로 받는다.
            "commit_sequence_supported": True,
            # 엣지가 보낼 수 있는 메시지. soft_endpoint/soft_endpoint_cancelled/
            # hard_endpoint/utterance_cancelled는 generation_id·audio_version을 실어
            # 보낼 수 있고, 서버는 받는 즉시 그 값으로 갱신해 이후 모든 응답에 반영한다.
            "client_messages": [
                "session_start", "utterance_started", "soft_endpoint",
                "soft_endpoint_cancelled", "hard_endpoint", "utterance_cancelled",
                "intervention_request", "rest_stop_alert",
            ],
            # 휴게소 안내 알림 지원 여부. 앱 푸시 + 네이버지도 intent 시점에 Jetson
            # 스피커로 나갈 음성을 서버가 만들어 준다 (STT·LLM 없이 템플릿+TTS).
            "rest_stop_alert_supported": True,
            # 2차 이후 동적 개입 지원 여부 (docs/23 "capability 협상").
            # 이 값이 없거나 false면 Orin은 요청을 보내지 않고 즉시 로컬 WAV로 폴백한다.
            # ⚠ 처리 로직 없이 이 플래그만 켜면 Orin이 요청을 보내고 서버가 protocol
            #   오류를 반환해 오디오 0바이트가 된다 — 반드시 구현과 함께 켠다.
            "intervention_request_supported": True,
            "generation_tracking": "latest_wins",
            "partial_stt": {
                "enabled": STT_PARTIAL_ENABLED,
                "interval_ms": STT_PARTIAL_INTERVAL_MS,
                "min_audio_ms": STT_PARTIAL_MIN_AUDIO_MS,
                "mode": "accumulated_snapshot_rescore",
            },
            # 응답 오디오 모드 협상 결과. 이 세션에서는 이 모드로 고정된다.
            "selected_reply_audio_mode": reply_audio_mode,
            "supported_reply_audio_modes": _server_reply_audio_modes(),
            "reply": {
                "content_type": (
                    "audio/pcm" if reply_audio_mode == REPLY_AUDIO_MODE_PCM else "audio/wav"
                ),
                "sample_rate": TTS_OUTPUT_SAMPLE_RATE,
                "channels": TTS_OUTPUT_CHANNELS,
                "sample_format": TTS_OUTPUT_SAMPLE_FORMAT,
            },
        })

    async def handle_utterance_started(msg: dict) -> None:
        nonlocal current

        utterance_id = msg.get("utterance_id")
        if not utterance_id:
            raise ProtocolError("utterance_started에 utterance_id가 없습니다.")

        # 앞 발화가 아직 살아 있으면 취소한다 — 결과가 뒤늦게 섞여 나가지 않게.
        if current is not None and not current.finished:
            cancel_utterance(current, f"새 발화 시작({utterance_id})")

        # 필드명 별칭: Orin은 8/4 trigger 모델 전환 이후 `drowsiness_context` 로 보낸다
        # (핸드오프 24번 문서 4절 실측 전문). 서버가 `context` 만 읽고 있었기 때문에
        # 실제 대화 12턴 전부 context=없음 으로 유실됐다 — 2026-08-05 로그 확인.
        # 구 필드명도 계속 받는다(엣지·서버 배포 시점이 어긋나도 상태가 안 사라지게).
        raw_context = msg.get("drowsiness_context")
        if raw_context is None:
            raw_context = msg.get("context")
        context = driving_context.normalize(raw_context)
        utt = _Utterance(
            utterance_id=str(utterance_id),
            generation_id=int(msg.get("generation_id", 0)),
            audio_version=int(msg.get("audio_version", 0)),
            context=context,
        )
        current = utt

        # context 는 "있음/없음"만 찍으면 진단이 안 된다 — 평상 대화가 졸음 대화처럼
        # 응답되는 사고(2026-08-06)의 원인이 이 안의 required_action 이었는데
        # 로그로는 보이지 않았다. 판단에 쓰이는 필드만 골라 남긴다.
        if context:
            ctx_log = " ".join(
                f"{k}={context.get(k)!r}"
                for k in ("drowsiness_level", "required_action", "recovery_state",
                          "management_active", "event")
                if context.get(k) is not None
            ) or "판단필드 없음"
        else:
            ctx_log = "없음"
        logger.info(
            f"[{session_id}] 발화 시작 utterance_id={utt.utterance_id} "
            f"generation_id={utt.generation_id} audio_version={utt.audio_version} "
            f"context({ctx_log})"
        )
        await send_json({
            "type": "utterance_accepted", **envelope(utt),
            "context_accepted": context is not None,
        })

        if STT_PARTIAL_ENABLED:
            utt.partial_task = asyncio.create_task(partial_loop(utt))

    async def handle_pcm(data: bytes) -> None:
        nonlocal headerless_warned

        utt = current
        if utt is None:
            raise ProtocolError("utterance_started 없이 PCM이 도착했습니다.")
        if utt.cancelled:
            # 취소된 발화로 뒤늦게 도착한 PCM — 오류가 아니라 그냥 버린다.
            utt.late_pcm_frames += 1
            return
        if utt.hard_endpoint_at is not None:
            # 엣지가 hard_endpoint를 보낸 뒤에도 파이프에 남아 있던 프레임이 도착할 수 있다.
            # 오류로 처리하면 정상 턴에 error 이벤트가 섞이므로 조용히 버린다.
            utt.late_pcm_frames += 1
            if utt.late_pcm_frames == 1:
                logger.info(
                    f"[{session_id}] hard_endpoint 이후 도착한 PCM은 무시합니다 "
                    f"(utterance_id={utt.utterance_id})."
                )
            return

        frame = _parse_pcm_frame(data, utt.expected_sequence if utt.expected_sequence is not None else 0)

        if utt.frame_format is None:
            utt.frame_format = frame.format
            logger.info(
                f"[{session_id}] PCM 프레임 형식={frame.format} "
                f"(utterance_id={utt.utterance_id}"
                + (f", frame.utterance_uuid={frame.utterance_uuid}" if frame.utterance_uuid else "")
                + (f", frame.generation_id={frame.generation_id}" if frame.generation_id is not None else "")
                + ")"
            )
        if frame.format == "raw" and not headerless_warned:
            logger.warning(
                f"[{session_id}] 헤더 없는 PCM 프레임 수신 — sequence를 서버 카운터로 대체합니다. "
                f"누락·중복·역순 검증이 불가능하니 엣지에 ILV1 헤더를 붙여주세요 "
                f"(docs/voice-stream-protocol.md)."
            )
            headerless_warned = True

        _validate_pcm_payload(frame.payload)

        sequence = frame.sequence
        # 첫 프레임이 기준점 — 발화마다 0으로 리셋하든 세션 내내 이어지든 둘 다 받는다.
        if utt.expected_sequence is None:
            utt.base_sequence = sequence
            utt.expected_sequence = sequence

        # --- sequence 무결성 ---
        if sequence != utt.expected_sequence:
            if sequence < utt.expected_sequence:
                # 이미 지나간 번호 — 중복이거나 역순 도착. 버린다.
                utt.duplicate_frames += 1
                utt.out_of_order_frames += 1
                logger.warning(
                    f"[{session_id}] sequence 역순/중복: 받음={sequence}, 기대={utt.expected_sequence} "
                    f"(utterance_id={utt.utterance_id}) — 이 프레임은 버립니다."
                )
                return
            missing = sequence - utt.expected_sequence
            utt.gap_frames += missing
            logger.warning(
                f"[{session_id}] sequence 누락 {missing}프레임: 받음={sequence}, "
                f"기대={utt.expected_sequence} (utterance_id={utt.utterance_id}) — "
                f"누락분은 무음으로 채우지 않고 그대로 이어붙입니다."
            )

        if len(utt.pcm) + len(frame.payload) > _MAX_UTTERANCE_BYTES:
            raise ProtocolError(
                f"발화가 상한({VOICE_STREAM_MAX_UTTERANCE_MS}ms)을 초과했습니다 — "
                f"엣지가 hard_endpoint를 보내지 않았을 수 있습니다."
            )

        now = time.perf_counter()
        if utt.first_pcm_at is None:
            utt.first_pcm_at = now
            utt.first_capture_ts_us = frame.capture_ts
            log_event(
                "first_pcm_received", utt, sequence=sequence,
                bytes=len(frame.payload), frame_format=frame.format,
            )
        utt.last_pcm_at = now
        utt.last_capture_ts_us = frame.capture_ts

        utt.pcm.extend(frame.payload)
        utt.frames_received += 1
        utt.expected_sequence = sequence + 1
        # commit_sequence로 잘라 쓸 수 있도록 (sequence, 누적 바이트)를 기록해둔다.
        utt.frame_offsets.append((sequence, len(utt.pcm)))

    async def handle_soft_endpoint(msg: dict) -> None:
        utt = current
        if utt is None:
            raise ProtocolError("utterance_started 없이 soft_endpoint가 도착했습니다.")

        utt.soft_endpoint_at = time.perf_counter()
        utt.soft_pending = True
        if _apply_generation(utt, msg, "soft_endpoint"):
            invalidate_speculative(utt, "soft_endpoint에서 generation/version 갱신")
        _apply_commit_sequence(utt, msg, "soft_endpoint")
        log_event(
            "soft_endpoint_received", utt, audio_sec=round(utt.duration_sec, 3),
            commit_sequence=utt.commit_sequence,
        )
        logger.info(f"[{session_id}] soft_endpoint (utterance_id={utt.utterance_id}) — STT는 계속 유지")

        # STT를 종료하지 않는다. 여기서 STT를 직접 await하면 500ms 안에 올 수 있는
        # 재발화(soft_endpoint_cancelled)를 제때 못 받으므로 전부 태스크로 돌린다.
        if STT_SPECULATIVE_FINAL_ENABLED:
            # soft~hard 사이 500ms를 써서 **확정 품질(beam=5)로 미리** 인식해둔다.
            # hard에서 오디오가 그대로면 재계산 없이 이 결과를 쓴다.
            if utt.spec_final_task is not None and not utt.spec_final_task.done():
                utt.spec_final_task.cancel()
            # 스냅샷을 태스크 생성과 같은 이벤트루프 틱에 기록해 어긋날 여지를 없앤다.
            utt.spec_final_epoch = utt.speculative_epoch
            utt.spec_final_bytes = utt.committed_bytes()
            utt.spec_final_task = asyncio.create_task(run_speculative_final(utt))
        else:
            # 기존 동작: beam=1 partial로 안정화만 한다.
            utt.wake.set()

        await send_if_live(utt, {
            "type": "soft_endpoint_ack", **envelope(utt),
            "partial_text": utt.partial_text,
        })

    async def handle_soft_endpoint_cancelled(msg: dict) -> None:
        utt = current
        if utt is None:
            raise ProtocolError("utterance_started 없이 soft_endpoint_cancelled가 도착했습니다.")

        # 재발화 — 같은 utterance_id로 계속 이어간다.
        # 엣지는 취소할 때마다 generation_id/audio_version을 올린다. **먼저 갱신**해야
        # 아래 ack부터 최종 reply_end까지 전부 최신 값으로 나간다 (envelope()가 호출
        # 시점에 읽으므로, 여기서 바꾸면 이후 모든 이벤트에 자동 반영된다).
        _apply_generation(utt, msg, "soft_endpoint_cancelled")
        # generation이 안 올라왔더라도 취소 자체가 speculative 결과를 무효화한다.
        invalidate_speculative(utt, "soft_endpoint 취소(재발화)")

        utt.soft_pending = False
        utt.soft_endpoint_at = None
        # 재발화했으므로 commit도 무효 — 새 hard/soft endpoint가 다시 알려준다.
        utt.commit_sequence = None
        discarded, utt.partial_text = utt.partial_text, ""
        logger.info(
            f"[{session_id}] soft_endpoint 취소 — 같은 발화로 계속 "
            f"(utterance_id={utt.utterance_id}, generation_id={utt.generation_id}, "
            f"audio_version={utt.audio_version}, 폐기한 speculative partial='{discarded}')"
        )
        await send_if_live(utt, {
            "type": "soft_endpoint_cancelled_ack", **envelope(utt),
            "discarded_partial_text": discarded,
        })

    async def handle_hard_endpoint(msg: dict) -> None:
        utt = current
        if utt is None:
            raise ProtocolError("utterance_started 없이 hard_endpoint가 도착했습니다.")
        if utt.hard_endpoint_at is not None:
            raise ProtocolError("이미 hard_endpoint를 받은 발화입니다.")

        # hard_endpoint에 실려온 값이 최신이다. final/LLM/TTS/reply가 전부 이 값으로 나간다.
        _apply_generation(utt, msg, "hard_endpoint")
        # 진행 중인 interval partial(beam=1)은 여기서 포기된다 — 그쪽 still_valid()가
        # hard_endpoint_at을 보기 때문에 아래 대입만으로 자동으로 걸러진다.
        #
        # **여기서 epoch를 올리지 않는다.** 올리면 soft에서 돌려둔 선행 확정까지 무효가
        # 돼서 그걸 재사용할 수 없다. 선행 확정은 hard 도착이 곧 "쓰는 시점"이라
        # 무효화 대상이 아니다 (재발화·발화취소로만 무효가 된다).
        utt.hard_endpoint_at = time.perf_counter()
        utt.soft_pending = False
        _apply_commit_sequence(utt, msg, "hard_endpoint")
        log_event(
            "hard_endpoint_received", utt,
            audio_sec=round(utt.duration_sec, 3), frames=utt.frames_received,
            gap_frames=utt.gap_frames, duplicate_frames=utt.duplicate_frames,
            commit_sequence=utt.commit_sequence,
        )
        logger.info(
            f"[{session_id}] hard_endpoint (utterance_id={utt.utterance_id}, "
            f"{utt.frames_received}프레임, 수신 {utt.received_duration_sec:.2f}s → "
            f"인식 대상 {utt.duration_sec:.2f}s, commit_sequence={utt.commit_sequence}, "
            f"누락={utt.gap_frames}, 중복/역순={utt.duplicate_frames})"
        )
        # 턴 처리(STT final + LLM + TTS)는 수 초가 걸린다. 여기서 await하면 그동안
        # 소켓을 읽지 못해 새 발화나 연결 종료를 감지할 수 없으므로 태스크로 돌린다.
        utt.turn_task = asyncio.create_task(finish_turn_guarded(utt))

    async def handle_utterance_cancelled(msg: dict) -> None:
        """엣지가 대화 종료나 상위 경고 선점으로 발화를 취소한 경우.

        정상적인 프로토콜 메시지다 — 오류를 반환하지 않는다. 대기 중인 partial과
        진행 중인 턴을 폐기하고, 이후 이 발화의 어떤 결과도 전송하지 않는다."""
        utt = current
        if utt is None:
            # 취소할 발화가 없어도 오류가 아니다 (엣지가 중복으로 보냈을 수 있다).
            logger.info(f"[{session_id}] utterance_cancelled — 진행 중인 발화가 없어 무시합니다.")
            await send_json({
                "type": "utterance_cancelled_ack", "session_id": session_id,
                "utterance_id": msg.get("utterance_id"), "was_active": False,
            })
            return

        _apply_generation(utt, msg, "utterance_cancelled")
        reason = msg.get("reason") or "edge_requested"
        payload = {
            "type": "utterance_cancelled_ack", **envelope(utt),
            "was_active": True, "reason": reason,
        }
        # ack는 취소 확정 전에 보낸다 — cancel_utterance 후에는 send_if_live가 막는다.
        await send_json(payload)

        cancel_utterance(utt, f"엣지 요청({reason})")
        utt.finished = True

    async def handle_intervention_request(msg: dict) -> None:
        """2차 이후 동적 개입 (docs/23). 마이크 음성이 없는 선제 경고이므로 STT만
        건너뛰고 기존 LLM→TTS 응답 경로를 그대로 재사용한다.

        일반 발화와 같은 _Utterance로 만들어 turn_task에 태운다 — 취소(utterance_cancelled),
        응답 모드 협상(pcm_stream/wav_complete), server_timing이 전부 공유된다."""
        nonlocal current

        request_id = msg.get("request_id")
        if not request_id:
            raise ProtocolError("intervention_request에 request_id가 없습니다.")
        # utterance_id는 보통 request_id와 같은 값으로 오지만, 없으면 request_id를 쓴다.
        utterance_id = msg.get("utterance_id") or request_id

        raw_context = msg.get("drowsiness_context")
        if raw_context is None:
            raw_context = msg.get("context")
        context = driving_context.normalize(raw_context) or {}

        # required_action / speech_constraints 는 최상위에도 오고 context 안에도 온다
        # (docs/23 요청 예시). 최상위를 우선하고 없으면 context에서 찾는다.
        required_action = msg.get("required_action") or context.get("required_action")
        if required_action:
            context["required_action"] = required_action
        if required_action == "INITIAL_ALERT":
            # 최초 경고는 Orin 로컬 level1.wav 담당이라 서버 생성 대상이 아니다(docs/23 §5).
            # ProtocolError로 올리면 요청 ID가 없는 일반 오류가 되므로, 규격대로
            # request_kind/request_id를 실은 error를 직접 보낸다 (docs/23 "오류 및 취소").
            await send_json({
                "type": "error",
                "session_id": session_id,
                "utterance_id": str(utterance_id),
                "generation_id": int(msg.get("generation_id", 0)),
                "audio_version": int(msg.get("audio_version", 0)),
                "request_id": str(request_id),
                "request_kind": "intervention",
                "code": "unsupported_required_action",
                "stage": "protocol",
                "message": "INITIAL_ALERT는 동적 생성 대상이 아닙니다 (Orin 로컬 level1.wav 사용).",
            })
            return

        constraints = msg.get("speech_constraints") or context.get("speech_constraints") or {}
        fallback = msg.get("fallback_speech_text") or context.get("fallback_speech_text")

        # 앞 발화/개입이 살아 있으면 취소한다 — 결과가 섞여 나가지 않게.
        if current is not None and not current.finished:
            cancel_utterance(current, f"개입 요청 시작({request_id})")

        utt = _Utterance(
            utterance_id=str(utterance_id),
            generation_id=int(msg.get("generation_id", 0)),
            audio_version=int(msg.get("audio_version", 0)),
            context=context,
            request_id=str(request_id),
            preset_text="",              # STT 건너뛰기 신호 (사용자 발화 없음)
            speech_constraints=constraints,
            fallback_speech_text=fallback,
        )
        # finish_turn이 hard_endpoint 기준으로 지연을 재므로 지금 시점을 채워준다.
        utt.hard_endpoint_at = time.perf_counter()
        current = utt

        logger.info(
            f"[{session_id}] 개입 요청 request_id={request_id} "
            f"required_action={required_action} generation_id={utt.generation_id} "
            f"폴백문구={'있음' if fallback else '없음'}"
        )
        log_event("intervention_requested", utt, required_action=str(required_action))
        utt.turn_task = asyncio.create_task(finish_turn_guarded(utt))

    async def handle_rest_stop_alert(msg: dict) -> None:
        """휴게소 안내 알림. 앱이 푸시 + 네이버지도 intent를 보내는 시점에 Jetson
        스피커로 함께 나갈 음성을 만든다.

        흐름: Orin → EC2(방향 확인·휴게소 확정) → Orin이 앱과 이 서버에 동시 전달.
        STT·LLM을 타지 않고 템플릿 문장을 그대로 합성하므로 TTS 시간만 든다.

        요청:
          {"type": "rest_stop_alert", "request_id": "...", "utterance_id": "...",
           "generation_id": 0, "audio_version": 0,
           "name": "장안휴게소", "eta_min": 7, "available": true}

        name / eta_min 은 rest_area 객체로 감싸 보내도 받는다."""
        nonlocal current

        request_id = msg.get("request_id")
        if not request_id:
            raise ProtocolError("rest_stop_alert에 request_id가 없습니다.")
        utterance_id = msg.get("utterance_id") or request_id

        # 최상위 / rest_area / place / drowsiness_context.rest_area 어디로 와도 받는다.
        # EC2 응답을 그대로 실어 보내는 경우(권장)를 포함한다.
        area = None
        for key in ("rest_area", "place", "recommendation"):
            if isinstance(msg.get(key), dict):
                area = msg[key]
                break
        if area is None:
            ctx_raw = msg.get("drowsiness_context") or {}
            if isinstance(ctx_raw, dict) and isinstance(ctx_raw.get("rest_area"), dict):
                area = ctx_raw["rest_area"]
        if area is None:
            area = msg  # 최상위에 EC2 필드가 펼쳐진 경우

        def pick(*keys):
            for k in keys:
                if area.get(k) is not None:
                    return area[k]
                if msg.get(k) is not None:
                    return msg[k]
            return None

        name = pick("name", "placeName")
        # EC2는 etaMinutes(실수)로 준다. eta_min / etaSeconds도 받는다.
        eta_min = pick("etaMinutes", "eta_min", "etaMin")
        if eta_min is None:
            secs = pick("etaSeconds", "eta_sec")
            if secs is not None:
                try:
                    eta_min = float(secs) / 60.0
                except (TypeError, ValueError):
                    eta_min = None

        # 진행 방향. EC2는 directionBand("FORWARD"/그 외)로 준다.
        # FORWARD가 아니면 운전자 뒤에 있을 수 있어 이름을 쓰지 않는다 (ADR-021 §3-4).
        available = pick("available")
        band = pick("directionBand", "direction_band")
        if band is not None:
            forward = str(band).upper() == "FORWARD"
            available = forward if available is None else (available and forward)
        confirmed = pick("direction_confirmed")
        if confirmed is not None:
            available = bool(confirmed) if available is None else (available and bool(confirmed))
        if pick("stale") is True:
            available = False

        text = build_rest_stop_alert_text(name, eta_min, available)

        if current is not None and not current.finished:
            cancel_utterance(current, f"휴게소 알림 시작({request_id})")

        utt = _Utterance(
            utterance_id=str(utterance_id),
            generation_id=int(msg.get("generation_id", 0)),
            audio_version=int(msg.get("audio_version", 0)),
            context=None,
            request_id=str(request_id),
            request_kind="rest_stop_alert",
            preset_text="",              # STT 건너뛰기
            direct_tts_text=text,        # LLM까지 건너뛰기
        )
        utt.hard_endpoint_at = time.perf_counter()
        current = utt

        logger.info(
            f"[{session_id}] 휴게소 알림 request_id={request_id} "
            f"name={name!r} eta_min={eta_min!r} available={available!r} -> '{text}'"
        )
        log_event("rest_stop_alert_requested", utt, text_len=len(text))
        utt.turn_task = asyncio.create_task(finish_turn_guarded(utt))

    _HANDLERS = {
        "utterance_started": handle_utterance_started,
        "rest_stop_alert": handle_rest_stop_alert,
        "soft_endpoint": handle_soft_endpoint,
        "soft_endpoint_cancelled": handle_soft_endpoint_cancelled,
        "hard_endpoint": handle_hard_endpoint,
        "utterance_cancelled": handle_utterance_cancelled,
        "intervention_request": handle_intervention_request,
    }

    # ------------------------------------------------------------------ 수신 루프
    try:
        while True:
            message = await websocket.receive()

            if message.get("type") == "websocket.disconnect":
                raise WebSocketDisconnect(message.get("code", 1000))

            try:
                data = message.get("bytes")
                if data is not None:
                    if session_id is None:
                        raise ProtocolError("session_start 이전에는 PCM을 보낼 수 없습니다.")
                    await handle_pcm(data)
                    continue

                text = message.get("text")
                if text is None:
                    continue

                try:
                    msg = json.loads(text)
                except ValueError as e:
                    raise ProtocolError(f"JSON 파싱 실패: {e}") from e
                if not isinstance(msg, dict):
                    raise ProtocolError("텍스트 메시지는 JSON 객체여야 합니다.")

                msg_type = msg.get("type")
                if msg_type == "session_start":
                    await handle_session_start(msg)
                    continue
                if session_id is None:
                    raise ProtocolError(f"session_start가 먼저 와야 합니다 (받은 type={msg_type!r}).")

                handler = _HANDLERS.get(msg_type)
                if handler is None:
                    raise ProtocolError(f"알 수 없는 메시지 type: {msg_type!r}")
                await handler(msg)

            except ProtocolError as e:
                # 규격 위반은 연결을 끊지 않는다 — error 이벤트만 보내고 계속 받는다.
                logger.warning(f"[{session_id}] 프로토콜 오류: {e}")
                await send_json({
                    "type": "error", "session_id": session_id,
                    "utterance_id": current.utterance_id if current else None,
                    "stage": "protocol", "message": str(e),
                })

    except WebSocketDisconnect:
        logger.info(f"[{session_id}] voice-stream 연결 종료")
    finally:
        if current is not None and not current.finished:
            cancel_utterance(current, "연결 종료")
