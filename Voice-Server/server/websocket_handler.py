"""
/voice REST 엔드포인트(엣지 기본 경로), /ws/voice WebSocket 엔드포인트,
/register-voice REST 엔드포인트.
"""

import asyncio
import io
import json
import threading
import time
import uuid
from typing import Optional
from urllib.parse import quote

import numpy as np
import soundfile as sf
from fastapi import APIRouter, File, Form, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from server import pipeline, session_manager, voice_profile
from server.audio_utils import bytes_to_ndarray, int16_to_float32, resample_audio
from server.config import (
    DEFAULT_VOICE_PROFILE_ID,
    MAX_UPLOAD_SIZE_BYTES,
    MAX_UTTERANCE_BYTES,
    TTS_OUTPUT_CHANNELS,
    TTS_OUTPUT_SAMPLE_FORMAT,
    TTS_OUTPUT_SAMPLE_RATE,
    VAD_FRAME_SAMPLES,
    VAD_SAMPLE_RATE,
)
from server.utils.logger import get_logger
from server.vad import VADState, VoiceActivityDetector

logger = get_logger(__name__)

router = APIRouter()


# --- 2026-07-28 변경: 엣지 디바이스(Jetson)가 연속 raw PCM 스트림이 아니라, 자체 VAD로
# 이미 발화 단위(utterance)를 잘라 완성된 WAV 파일 통째로 보내는 방식으로 확인됨
# (예: utt_20260714_060127_495709.wav, 16kHz mono 16bit). 그래서 서버 쪽 VAD로 프레임을
# 잘라 발화 경계를 판단하던 기존 _VoiceSession 방식은 더 이상 기본 경로가 아님.
# 아래 클래스/엔드포인트 로직은 지우지 않고 주석으로 보존 — 나중에 엣지가 다시 연속
# 스트리밍 방식으로 바뀌면 이 블록을 복원하면 된다.
# ---------------------------------------------------------------------------
# class _VoiceSession:
#     """WebSocket 연결 하나당 VAD 상태 + 발화 구간 오디오 버퍼를 들고 있는다."""
#
#     def __init__(self, session_id: str):
#         self.session_id = session_id
#         self.vad = VoiceActivityDetector(on_speech_start=self._on_speech_start)
#         self._speaking = False
#         self._speech_frames: list = []
#         self._leftover = np.array([], dtype=np.int16)
#
#     def _on_speech_start(self) -> None:
#         self._speaking = True
#         self._speech_frames = []
#
#     def feed(self, chunk_bytes: bytes) -> list:
#         """수신 바이트를 VAD 프레임(512 샘플, int16 PCM) 단위로 잘라 처리한다.
#         SPEECH_ENDED가 감지된 발화 구간마다 float32 오디오 버퍼를 리스트에 담아 반환한다."""
#         new_samples = bytes_to_ndarray(chunk_bytes, dtype=np.int16)
#         pending = np.concatenate([self._leftover, new_samples])
#
#         n_frames = len(pending) // VAD_FRAME_SAMPLES
#         ended_buffers = []
#         for i in range(n_frames):
#             frame_int16 = pending[i * VAD_FRAME_SAMPLES : (i + 1) * VAD_FRAME_SAMPLES]
#             state = self.vad.process_frame(int16_to_float32(frame_int16))
#
#             if self._speaking:
#                 self._speech_frames.append(frame_int16)
#
#             if state == VADState.SPEECH_ENDED:
#                 self._speaking = False
#                 if self._speech_frames:
#                     ended_buffers.append(int16_to_float32(np.concatenate(self._speech_frames)))
#                 self._speech_frames = []
#
#         self._leftover = pending[n_frames * VAD_FRAME_SAMPLES :]
#         return ended_buffers
# ---------------------------------------------------------------------------


class UtteranceDecodeError(Exception):
    """엣지가 보낸 발화 바이너리가 유효한 WAV가 아니거나 제약을 위반했을 때."""


def _decode_utterance_wav(data: bytes) -> Optional[np.ndarray]:
    """엣지 디바이스가 발화 단위로 보낸 완성된 WAV 파일(바이트, 헤더 포함)을 파싱해서
    STT/파이프라인이 기대하는 16kHz mono float32 배열로 반환한다.
    엣지 쪽 샘플레이트가 16kHz가 아니거나 스테레오여도 여기서 맞춰준다.

    (구버전 호환용: 실패 시 None을 반환한다. 새 WebSocket 경로는 실패 이유를
    클라이언트에 알려야 하므로 아래 _decode_utterance_wav_strict를 쓴다.)"""
    try:
        return _decode_utterance_wav_strict(data)
    except UtteranceDecodeError as e:
        logger.error(f"발화 WAV 파일 디코딩 실패: {e}")
        return None


def _decode_utterance_wav_strict(data: bytes) -> np.ndarray:
    """_decode_utterance_wav와 동일하지만, 실패 이유를 UtteranceDecodeError로 던진다.

    MIME 타입 같은 문자열은 신뢰하지 않고 실제 바이트를 파싱해서 검증한다:
    빈 파일 / 크기 초과 / RIFF-WAVE가 아닌 데이터 / 디코딩 결과가 빈 오디오를 모두 거부한다."""
    if not data:
        raise UtteranceDecodeError("빈 파일입니다 (0 bytes).")
    if len(data) > MAX_UTTERANCE_BYTES:
        raise UtteranceDecodeError(
            f"파일이 너무 큽니다: {len(data)} bytes (최대 {MAX_UTTERANCE_BYTES} bytes)."
        )
    # RIFF/WAVE 헤더를 실제로 확인 (raw PCM을 그냥 보내는 잘못된 클라이언트를 명확히 거부)
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise UtteranceDecodeError(
            "RIFF/WAVE 헤더가 아닙니다. 발화 하나를 완성된 WAV 파일로 보내야 합니다 "
            "(raw PCM 스트림은 지원하지 않습니다)."
        )

    try:
        audio, sr = sf.read(io.BytesIO(data), dtype="float32")
    except Exception as e:
        raise UtteranceDecodeError(f"WAV 디코딩 실패: {e}") from e

    if audio.size == 0:
        raise UtteranceDecodeError("오디오 샘플이 없습니다 (길이 0).")

    if audio.ndim > 1:
        audio = audio.mean(axis=1)
    if sr != VAD_SAMPLE_RATE:
        audio = resample_audio(audio, sr, VAD_SAMPLE_RATE)
    return audio


def _pcm_chunks_to_wav_bytes(chunks: list) -> bytes:
    """TTS가 뱉은 raw int16 PCM 청크들을 이어붙여, 헤더가 있는 완성된 WAV 파일 바이트로 만든다.

    REST 응답은 클라이언트(Jetson)가 그대로 파일로 저장해 바로 재생할 수 있어야 하므로
    헤더 없는 raw PCM이 아니라 WAV로 감싸서 돌려준다 (샘플레이트를 따로 알려줄 필요가 없어짐)."""
    pcm = np.frombuffer(b"".join(chunks), dtype=np.int16)
    buf = io.BytesIO()
    sf.write(buf, pcm, TTS_OUTPUT_SAMPLE_RATE, format="WAV", subtype="PCM_16")
    return buf.getvalue()


# REST는 연결 단위가 없으므로 서버 전역으로 동시 추론을 1건으로 제한한다.
# (STT+LLM+TTS가 8GB VRAM을 거의 다 쓰기 때문에 동시 실행하면 서로 느려지거나 OOM 위험)
_rest_inference_lock = asyncio.Lock()


def _parse_context(raw: Optional[str], request_id: str) -> Optional[dict]:
    """multipart `context` 필드(JSON 문자열)를 dict로 파싱한다.

    Orin 상태머신이 확정한 운전 상태를 음성 요청에 첨부하는 선택 필드다
    (2026-07-30 합의: 졸음모델→Orin 상태머신→edge 요청→서버).
    파싱 실패는 요청 거부 사유가 아니다 — 경고만 남기고 context 없이 진행한다
    (상태 없이도 대화는 되어야 하고, 엣지 쪽 버그가 음성 응답을 막으면 안 된다)."""
    if not raw:
        return None
    try:
        ctx = json.loads(raw)
        if not isinstance(ctx, dict):
            raise ValueError("JSON 객체가 아님")
        return ctx
    except (ValueError, json.JSONDecodeError) as e:
        logger.warning(f"[REST {request_id}] context 파싱 실패 — 무시하고 진행: {e}")
        return None


@router.post("/voice")
async def voice_rest(file: UploadFile = File(...), context: Optional[str] = Form(None)):
    """[엣지 기본 경로] 발화 WAV 파일을 업로드받아 STT→LLM→TTS를 수행하고,
    합성된 음성을 완성된 WAV 파일로 그대로 응답한다.

    요청 : multipart/form-data, 필드명 `file`
           (RIFF WAV, PCM 16bit, mono, 16000Hz — Jetson이 만드는 형식 그대로)
           `context` (선택): Orin 상태머신의 운전 상태 JSON 문자열.
           예: {"schema_version":1,"drowsiness_level":2,"previous_level":1,
                "warning_count":2,"conversation_mode":"drowsiness_followup",
                "response_goal":"recommend_rest"}
           없으면 기존과 동일하게 동작한다 (하위 호환).
    응답 : audio/wav 바이너리 (32000Hz mono 16bit)
           STT/LLM 텍스트는 X-STT-Text / X-LLM-Text 헤더에 percent-encoding으로 담아준다.

    WebSocket(/ws/voice)과 동일한 파이프라인을 쓰지만, 중간 진행 이벤트 없이
    "요청 1번 → 응답 1번"으로 끝나는 단순한 형태다."""
    request_id = str(uuid.uuid4())
    ctx = _parse_context(context, request_id)

    data = await file.read(MAX_UTTERANCE_BYTES + 1)
    try:
        audio_buffer = _decode_utterance_wav_strict(data)
    except UtteranceDecodeError as e:
        logger.warning(f"[REST {request_id}] 발화 입력 거부: {e}")
        return JSONResponse(
            status_code=400,
            content={"error": "invalid_audio", "stage": "protocol", "message": str(e), "request_id": request_id},
        )

    duration_sec = len(audio_buffer) / VAD_SAMPLE_RATE
    logger.info(f"[REST {request_id}] 발화 수신 ({len(data)} bytes, {duration_sec:.2f}s, filename={file.filename})")

    if _rest_inference_lock.locked():
        logger.info(f"[REST {request_id}] 다른 요청 처리 중 -> 429 반환")
        return JSONResponse(
            status_code=429,
            content={
                "error": "busy",
                "message": "다른 요청을 처리 중입니다. 잠시 후 다시 시도하세요.",
                "request_id": request_id,
            },
        )

    async with _rest_inference_lock:
        session_id = f"rest_{request_id}"
        session_manager.create_session(session_id)

        chunks: list = []
        texts = {"stt": "", "llm": []}
        start = time.perf_counter()

        def on_stt_result(text: str) -> None:
            texts["stt"] = text

        def on_llm_sentence(text: str) -> None:
            texts["llm"].append(text)

        try:
            await run_in_threadpool(
                pipeline.run_pipeline, session_id, audio_buffer, chunks.append,
                DEFAULT_VOICE_PROFILE_ID, on_stt_result, on_llm_sentence, None, ctx,
            )
        except pipeline.PipelineStageError as e:
            logger.error(f"[REST {request_id}] 실패 (stage={e.stage}): {e.message}")
            return JSONResponse(
                status_code=500,
                content={"error": "pipeline_failed", "stage": e.stage, "message": e.message, "request_id": request_id},
            )
        except Exception as e:
            logger.error(f"[REST {request_id}] 예기치 못한 오류: {e}")
            return JSONResponse(
                status_code=500,
                content={"error": "internal", "stage": "internal", "message": str(e), "request_id": request_id},
            )
        finally:
            session_manager.reset_history(session_id)

    llm_text = " ".join(texts["llm"]).strip()

    if not chunks:
        # STT 결과가 비어 있으면(무음 등) 파이프라인이 조용히 끝나 오디오가 없다.
        logger.info(f"[REST {request_id}] 생성된 오디오 없음 (STT='{texts['stt']}')")
        return JSONResponse(
            status_code=422,
            content={
                "error": "no_audio_generated",
                "message": "음성을 인식하지 못했거나 응답을 생성하지 못했습니다.",
                "stt_text": texts["stt"],
                "request_id": request_id,
            },
        )

    wav_bytes = _pcm_chunks_to_wav_bytes(chunks)
    elapsed = time.perf_counter() - start
    logger.info(
        f"[REST {request_id}] 완료 ({elapsed:.2f}s, 응답 WAV {len(wav_bytes)} bytes) "
        f"STT='{texts['stt']}' LLM='{llm_text}'"
    )

    return Response(
        content=wav_bytes,
        media_type="audio/wav",
        headers={
            # HTTP 헤더는 ASCII만 안전하므로 한국어는 percent-encoding해서 넣는다.
            # 클라이언트는 urllib.parse.unquote로 복원한다.
            "X-Request-Id": request_id,
            "X-STT-Text": quote(texts["stt"]),
            "X-LLM-Text": quote(llm_text),
            "X-Elapsed-Sec": f"{elapsed:.2f}",
            "Content-Disposition": f'attachment; filename="response_{request_id}.wav"',
        },
    )


# --- 구 WebSocket 라우트 /ws/voice 제거 (2026-08-07) ---
#
# "바이너리 메시지 1개 = 완성된 발화 WAV 1개" 방식의 구버전 경로였다.
# 현행은 /ws/voice-stream (20ms PCM 프레임 스트리밍, server/voice_stream_handler.py) 이고
# Orin 이 완전히 이전한 것을 Edge 팀이 확인해줘서 제거한다.
#
# 왜 지우는가 — 남겨두면 조용히 잘못 붙는다.
# 아파치의 ProxyPass /ws 는 prefix 매칭이라 /ws/voice 도 그대로 중계된다. 그래서
# WS_URL 에 경로를 잘못 주면 **연결은 101 로 성공**하고 로그도 정상으로 보이는데
# 실시간 스트리밍·개입 요청·server_timing 이 전부 동작하지 않는다.
# 실제로 2026-08-07 10:27 에 이 경로로 붙었다 끊긴 접속이 서버 로그에 남아 있고,
# 인프라 팀 요청서도 한동안 /ws/voice 를 안내하고 있었다.
#
# 제거 후 확인 (2026-08-07, 직접·터널 양쪽 동일):
#   /ws/voice          → HTTP 403 (연결 거부)
#   /ws/voice-stream   → 101 + session_ready
# ※ 매칭되지 않는 WebSocket 경로에 Starlette 는 404 가 아니라 **403** 을 낸다.
#   (평문 GET 을 WS 경로로 보냈을 때 나오는 404 와는 다른 코드다 — 혼동 주의)
#
# 되돌리려면: server/websocket_handler.py.bak-wsvoice
# (이 파일의 REST /voice 와 /register-voice 는 그대로 유지한다.)

@router.post("/register-voice")
async def register_voice(file: UploadFile):
    """오디오 파일 업로드를 받아 화자 등록(voice_profile.register_profile)을 백그라운드로 트리거한다.
    등록은 수 분 이상 걸릴 수 있어 요청은 즉시 반환하고, 실제 학습은 백그라운드 스레드에서 진행한다."""
    body = await file.read(MAX_UPLOAD_SIZE_BYTES + 1)
    if len(body) > MAX_UPLOAD_SIZE_BYTES:
        return JSONResponse(
            status_code=413,
            content={"message": f"파일이 너무 큽니다 (최대 {MAX_UPLOAD_SIZE_BYTES // 1024 // 1024}MB)"},
        )

    profile_id = uuid.uuid4().hex[:8]
    raw_path = voice_profile.RAW_DIR / f"{profile_id}_{file.filename}"
    raw_path.parent.mkdir(parents=True, exist_ok=True)
    raw_path.write_bytes(body)

    def _run_registration() -> None:
        try:
            voice_profile.register_profile(raw_path, profile_id, speaker_name=file.filename)
        except Exception as e:
            logger.error(f"[{profile_id}] 화자 등록 백그라운드 작업 실패: {e}")

    threading.Thread(target=_run_registration, daemon=True).start()
    logger.info(f"화자 등록 백그라운드 작업 시작: profile_id={profile_id}, file={file.filename}")
    return {"message": "화자 등록이 시작되었습니다 (수 분 이상 소요될 수 있음)", "profile_id": profile_id}
