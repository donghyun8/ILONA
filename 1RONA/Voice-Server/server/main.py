"""
FastAPI 앱 진입점. (이 프로젝트의 유일한 실제 서비스 진입점)

서버 시작 시 STT/LLM/TTS 모델을 한 번만 로드한다 (각 서비스의 싱글턴 재사용).
모델을 미리 로드해두지 않으면 첫 요청이 콜드스타트 로딩 시간까지 파이프라인 타임아웃에
그대로 잡혀 폴백으로 빠지는 문제가 있음 (STEP 7에서 실측 확인).

2026-07-28(Docker 통합):
- deprecated된 @app.on_event 대신 lifespan을 사용하고, shutdown에서 GPT-SoVITS
  자식 프로세스를 명시적으로 정리한다 (컨테이너 종료 시 고아 프로세스 방지).
- 상태 API 책임 분리: /health(가벼움) / /ready(모델 준비 여부) / /gpu-test(진단용).
"""

import subprocess
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException
from fastapi.responses import JSONResponse

from server import llm_service, session_manager, stt_service, tts_service
from server.config import (
    DEFAULT_VOICE_PROFILE_ID,
    ENABLE_GPU_TEST_API,
    LLM_MODEL_PATH,
    STT_MODEL_LOCAL_DIR,
    STT_WARMUP_ENABLED,
    TTS_API_HOST,
    TTS_API_PORT,
    VOICE_SESSION_ID,
)
from server.utils.logger import get_logger
from server.voice_stream_handler import router as voice_stream_router
from server.websocket_handler import router as voice_router

logger = get_logger(__name__)

# 각 모델의 로드 상태. /ready가 이 값을 근거로 200/503을 결정한다.
_model_status = {"stt": False, "llm": False, "tts": False}
_startup_error: dict = {}


def _load_all_models() -> None:
    """STT -> LLM -> TTS 순서로 로드한다. 실패 시 어떤 모델이 어떤 경로에서
    실패했는지 명확히 로그로 남기고 예외를 다시 던진다."""
    logger.info("서버 시작 — 모델 로드 시작")

    try:
        logger.info(f"[1/3] STT 로드 시작: {STT_MODEL_LOCAL_DIR}")
        stt_service.load_model()
        # 첫 실제 요청이 CUDA 커널 초기화 비용을 물지 않게 미리 한 번 헛돌린다
        # (TTS _warm_up()과 같은 이유). /ws/voice-stream은 발화 중에 partial STT를
        # 돌리기 때문에 첫 호출이 느리면 그 지연이 그대로 사용자에게 보인다.
        if STT_WARMUP_ENABLED:
            stt_service.warm_up()
        _model_status["stt"] = True
    except Exception as e:
        _startup_error["stt"] = f"{type(e).__name__}: {e} (경로={STT_MODEL_LOCAL_DIR})"
        logger.error(f"STT 모델 로드 실패 (경로={STT_MODEL_LOCAL_DIR}): {e}")
        raise

    try:
        logger.info(f"[2/3] LLM 로드 시작: {LLM_MODEL_PATH}")
        llm_service.load_model()
        _model_status["llm"] = True
    except Exception as e:
        _startup_error["llm"] = f"{type(e).__name__}: {e} (경로={LLM_MODEL_PATH})"
        logger.error(f"LLM 모델 로드 실패 (경로={LLM_MODEL_PATH}): {e}")
        raise

    try:
        logger.info(f"[3/3] TTS(GPT-SoVITS) 기동 시작: profile={DEFAULT_VOICE_PROFILE_ID}")
        tts_service.load_model()
        _model_status["tts"] = True
    except Exception as e:
        _startup_error["tts"] = f"{type(e).__name__}: {e} (profile={DEFAULT_VOICE_PROFILE_ID})"
        logger.error(f"TTS 기동 실패 (profile={DEFAULT_VOICE_PROFILE_ID}): {e}")
        raise

    vram_gb = _read_gpu_memory_used_gb()
    logger.info(f"모든 모델 로드 완료 (GPU 전체 VRAM 사용량: {vram_gb}GB) — 요청 수신 준비 완료")

    # REST(/voice)는 클라이언트가 세션을 발급/전달하지 않으므로, 단일 사용자 전제로
    # 서버 전역 고정 세션 하나를 여기서 한 번만 만들어둔다. 요청마다 새로 만들면
    # (session_manager.create_session) 대화 히스토리가 매번 빈 상태로 초기화되어
    # LLM이 직전 대화를 기억하지 못하게 된다 — 서버 재시작 시에만 다시 초기화된다.
    session_manager.create_session(VOICE_SESSION_ID)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """모델 로드(startup) / GPT-SoVITS 자식 프로세스 정리(shutdown)."""
    _load_all_models()
    try:
        yield
    finally:
        # 컨테이너 종료(SIGTERM) 시에도 반드시 자식 프로세스를 정리한다.
        # atexit만으로는 Docker 종료 경로에서 신뢰할 수 없어 여기서 명시적으로 호출한다.
        logger.info("서버 종료 — GPT-SoVITS 자식 프로세스 정리 시작")
        try:
            tts_service.shutdown()
        except Exception as e:
            logger.error(f"TTS 프로세스 정리 중 오류: {e}")
        logger.info("서버 종료 완료")


app = FastAPI(title="일오나 음성 AI 서버", lifespan=lifespan)
app.include_router(voice_router)
# 실시간 PCM 스트리밍 경로(/ws/voice-stream). 기존 REST /voice와 완성 WAV /ws/voice는
# voice_router에 그대로 남아 장애 시 폴백 경로로 계속 동작한다.
app.include_router(voice_stream_router)


def _read_gpu_memory_used_gb():
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        )
        return round(float(result.stdout.strip().splitlines()[0]) / 1024, 2)
    except Exception:
        return None


@app.get("/health")
async def health_check():
    """프로세스가 살아있고 HTTP 요청을 받을 수 있는지만 확인한다.
    무거운 GPU 연산/모델 추론/서브프로세스 호출을 하지 않고 즉시 200을 반환한다."""
    return {"status": "ok"}


@app.get("/ready")
async def readiness_check():
    """실제로 요청을 처리할 준비가 됐는지 확인한다. 준비 안 됐으면 503.

    확인 항목: 세 모델 로드 여부, GPT-SoVITS 내부 프로세스 응답 여부,
    GPU 인식 여부, 필수 모델/프로필 파일 존재 여부."""
    import torch

    from server.voice_profile import get_profile

    profile = get_profile(DEFAULT_VOICE_PROFILE_ID)
    tts_process_alive = tts_service.is_process_alive()
    tts_port_open = tts_service.is_port_responding()

    checks = {
        "models_loaded": dict(_model_status),
        "gpu_available": torch.cuda.is_available(),
        "gpu_name": torch.cuda.get_device_name(0) if torch.cuda.is_available() else None,
        "stt_model_dir_exists": STT_MODEL_LOCAL_DIR.exists(),
        "llm_model_dir_exists": LLM_MODEL_PATH.exists(),
        "tts_process_alive": tts_process_alive,
        "tts_port_responding": tts_port_open,
        "voice_profile_id": DEFAULT_VOICE_PROFILE_ID,
        "voice_profile_found": profile is not None,
        "vram_used_gb": _read_gpu_memory_used_gb(),
    }
    if _startup_error:
        checks["startup_errors"] = _startup_error

    ready = (
        all(_model_status.values())
        and checks["gpu_available"]
        and checks["stt_model_dir_exists"]
        and checks["llm_model_dir_exists"]
        and tts_process_alive
        and tts_port_open
        and profile is not None
    )
    checks["ready"] = ready

    if not ready:
        return JSONResponse(status_code=503, content=checks)
    return checks


@app.get("/gpu-test")
async def gpu_test():
    """개발/장애분석용 진단 엔드포인트. PyTorch CUDA 인식과 간단한 텐서 연산을 실제로 수행한다.
    운영에서는 ILONA_ENABLE_GPU_TEST_API=false로 비활성화할 수 있다."""
    if not ENABLE_GPU_TEST_API:
        raise HTTPException(status_code=404, detail="GPU 진단 API가 비활성화되어 있습니다.")

    import torch

    if not torch.cuda.is_available():
        raise HTTPException(status_code=503, detail="PyTorch에서 CUDA GPU를 사용할 수 없습니다.")

    device = torch.device("cuda:0")
    input_tensor = torch.tensor([1.0, 2.0, 3.0], device=device)
    output_tensor = input_tensor * 2
    torch.cuda.synchronize()  # GPU 연산은 비동기라 완료까지 대기

    return {
        "cuda_available": True,
        "device_name": torch.cuda.get_device_name(0),
        "torch_version": torch.__version__,
        "torch_cuda_version": torch.version.cuda,
        "input": input_tensor.cpu().tolist(),
        "output": output_tensor.cpu().tolist(),
        "vram_used_gb": _read_gpu_memory_used_gb(),
        "tts_internal_endpoint": f"{TTS_API_HOST}:{TTS_API_PORT} (컨테이너 내부 전용)",
    }
