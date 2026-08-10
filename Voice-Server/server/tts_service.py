"""
GPT-SoVITS(api_v2.py 기반) TTS 서비스.

api_v2.py를 서버 프로세스가 관리하는 상주 백그라운드 프로세스로 기동해두고,
합성 요청마다 HTTP 스트리밍(/tts)으로 오디오 청크를 순차적으로 받아온다.
화자 프로필 전환은 /set_gpt_weights, /set_sovits_weights로 가중치만 교체한다
(전체 프로세스 재기동 없이 빠르게 전환 가능).
"""

import atexit
import os
import signal
import socket
import subprocess
import time
from typing import Generator, NamedTuple, Optional

import numpy as np
import requests

from server import driving_context
from server.config import (
    DEFAULT_VOICE_PROFILE_ID,
    GPT_SOVITS_ROOT,
    LOG_DIR,
    TTS_API_HOST,
    TTS_API_PORT,
    TTS_DEFAULT_SPEED_FACTOR,
    TTS_DEVICE,
    TTS_IS_HALF,
    TTS_MEDIA_TYPE,
    TTS_MIN_CHUNK_LENGTH,
    TTS_MIN_PEAK,
    TTS_MIN_SEC_PER_CHAR,
    TTS_OUTPUT_SAMPLE_RATE,
    TTS_OVERLAP_LENGTH,
    TTS_RETRY_MAX,
    TTS_SHORT_TEXT_CHARS,
    TTS_SHORT_TEXT_PAD_AFTER,
    TTS_SHORT_TEXT_PREFIX,
    TTS_STARTUP_TIMEOUT_SEC,
    TTS_STREAMING_MODE,
    TTS_TEMPERATURE,
    TTS_TONE_PROFILE_MAP,
    TTS_TONE_SPEED_MAP,
)
from server.voice_profile import (
    BERT_PRETRAINED_DIR,
    CNHUBERT_PRETRAINED_DIR,
    PRETRAINED_S1,
    PRETRAINED_S2G,
    PYTHON_EXEC,
    VERSION as PROFILE_VERSION,
    _pythonpath_env,
    get_profile,
)
from server.utils.logger import get_logger, get_latency_logger

logger = get_logger(__name__)
latency_logger = get_latency_logger()

BASE_URL = f"http://{TTS_API_HOST}:{TTS_API_PORT}"

_process: Optional[subprocess.Popen] = None
_log_file = None
_loaded_profile_id: Optional[str] = None


def _write_tts_config() -> str:
    """api_v2.py 기동용 설정 파일을 만든다. 시작 가중치는 사전학습 base이며,
    실제 화자 가중치는 기동 직후 _ensure_profile_loaded()가 교체한다."""
    import yaml

    config = {
        "custom": {
            "device": TTS_DEVICE,
            "is_half": TTS_IS_HALF,
            "version": PROFILE_VERSION,
            "t2s_weights_path": str(GPT_SOVITS_ROOT / PRETRAINED_S1),
            "vits_weights_path": str(GPT_SOVITS_ROOT / PRETRAINED_S2G),
            "bert_base_path": str(GPT_SOVITS_ROOT / BERT_PRETRAINED_DIR),
            "cnhuhbert_base_path": str(GPT_SOVITS_ROOT / CNHUBERT_PRETRAINED_DIR),
        }
    }
    tmp_dir = GPT_SOVITS_ROOT / "TEMP"
    tmp_dir.mkdir(exist_ok=True)
    path = tmp_dir / "tts_infer_ilona.yaml"
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(config, f, allow_unicode=True)
    return str(path)


def _is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.connect((host, port))
            return True
        except OSError:
            return False


def _wait_until_ready(timeout: float) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if _process.poll() is not None:
            raise RuntimeError(
                f"GPT-SoVITS api_v2.py 프로세스가 조기 종료됨 (rc={_process.returncode}). "
                f"로그 확인: logs/gpt_sovits_api.log"
            )
        try:
            with socket.create_connection((TTS_API_HOST, TTS_API_PORT), timeout=1):
                return
        except OSError:
            time.sleep(1)
    raise TimeoutError("GPT-SoVITS TTS 서버가 시간 내 기동되지 않았습니다.")


def _read_process_vram_gb(pid: int) -> tuple:
    """nvidia-smi로 VRAM 사용량을 읽는다. (api_v2.py는 별도 프로세스라
    torch.cuda.memory_allocated()로는 우리 프로세스에서 안 보임 — STEP 3 STT와 동일한 이유)

    --query-compute-apps(프로세스별)는 이 머신(Windows, WDDM 드라이버 모드)에서
    항상 빈 목록을 반환함을 실측으로 확인(2026-07-27) — WDDM에서 흔한 제약.
    그래서 전체 GPU 사용량(memory.used)으로 폴백하며, 이 경우 다른 프로세스가 GPU를
    쓰고 있으면 부정확할 수 있음을 로그에 명시한다."""
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        )
        for line in result.stdout.strip().splitlines():
            parts = [p.strip() for p in line.split(",")]
            if len(parts) == 2 and int(parts[0]) == pid:
                return float(parts[1]) / 1024, "process"
    except Exception:
        pass
    try:
        result = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=10,
        )
        return float(result.stdout.strip().splitlines()[0]) / 1024, "gpu_total"
    except Exception:
        return None, None


def _shutdown() -> None:
    """GPT-SoVITS 자식 프로세스를 정리한다.

    Docker에서 컨테이너가 멈출 때 PID 1(uvicorn)이 SIGTERM을 받는데, 이때 자식으로 띄운
    api_v2.py까지 확실히 죽여야 다음 기동에서 9880 포트를 물고 있는 고아 프로세스가
    생기지 않는다. Linux에서는 start_new_session=True로 별도 프로세스 그룹을 만들어
    두었으므로 그룹 전체에 시그널을 보내 손자 프로세스까지 정리한다.
    atexit에만 의존하지 않고 FastAPI lifespan(shutdown)에서도 명시적으로 호출된다."""
    global _process, _log_file
    if _process is not None and _process.poll() is None:
        logger.info(f"GPT-SoVITS api_v2.py 프로세스 종료 중... (pid={_process.pid})")
        try:
            if os.name == "posix":
                # 프로세스 그룹 전체에 SIGTERM (api_v2.py가 또 자식을 띄웠을 경우까지 정리)
                os.killpg(os.getpgid(_process.pid), signal.SIGTERM)
            else:
                _process.terminate()
        except (ProcessLookupError, PermissionError, OSError) as e:
            logger.warning(f"프로세스 그룹 종료 실패, 개별 종료로 대체합니다: {e}")
            _process.terminate()

        try:
            _process.wait(timeout=10)
            logger.info("GPT-SoVITS api_v2.py 프로세스 정상 종료됨")
        except subprocess.TimeoutExpired:
            logger.warning("10초 내 종료되지 않아 강제 종료(SIGKILL)합니다.")
            try:
                if os.name == "posix":
                    os.killpg(os.getpgid(_process.pid), signal.SIGKILL)
                else:
                    _process.kill()
            except (ProcessLookupError, PermissionError, OSError):
                _process.kill()
            _process.wait(timeout=5)
    _process = None
    if _log_file is not None:
        _log_file.close()
        _log_file = None


def shutdown() -> None:
    """외부(FastAPI lifespan 등)에서 호출하는 공개 정리 함수."""
    _shutdown()


def is_process_alive() -> bool:
    """우리가 띄운 GPT-SoVITS 서브프로세스가 아직 살아있는지 (/ready용)."""
    return _process is not None and _process.poll() is None


def is_port_responding() -> bool:
    """GPT-SoVITS 내부 HTTP 포트가 실제로 응답하는지 (/ready용)."""
    return _is_port_in_use(TTS_API_HOST, TTS_API_PORT)


def load_model() -> None:
    """api_v2.py를 백그라운드 프로세스로 기동한다 (서버 프로세스 내 상주)."""
    global _process, _log_file
    if _process is not None and _process.poll() is None:
        return

    # STEP 10 실기 테스트에서 "서버를 중복 실행하면 TTS가 사용자 발화 없이 무한 재생됨"
    # 문제가 있었음 — 원인은 _wait_until_ready()가 그저 "TTS_API_PORT에 뭔가 응답하는지"만
    # 확인하는데, 이미 다른 서버 인스턴스의 api_v2.py가 그 포트를 쓰고 있으면 새로 띄운
    # api_v2.py 서브프로세스는 바인딩에 실패해 죽어도 이 체크는 그냥 성공해버려서, 자기가
    # 띄운 줄 착각하고 실제로는 남의 TTS 프로세스를 공유하게 됨(+STT/LLM까지 이중 로드되면
    # VRAM도 초과). 시작 전에 미리 걸러서 명확한 에러로 막는다.
    if _is_port_in_use(TTS_API_HOST, TTS_API_PORT):
        raise RuntimeError(
            f"{TTS_API_PORT}번 포트가 이미 사용 중입니다 — 다른 서버 인스턴스가 떠 있는 것으로 보입니다. "
            f"중복 실행 시 VRAM 초과(STT+LLM+TTS 합산 약 5.7GB인데 물리 VRAM은 8GB라 2개 인스턴스면 "
            f"넘침)로 동작이 불안정해질 수 있습니다. 기존 서버 프로세스를 먼저 종료하세요."
        )

    config_path = _write_tts_config()
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    log_path = LOG_DIR / "gpt_sovits_api.log"
    _log_file = open(log_path, "w", encoding="utf-8")

    cmd = [PYTHON_EXEC, "-s", "api_v2.py", "-a", TTS_API_HOST, "-p", str(TTS_API_PORT), "-c", config_path]
    logger.info(f"GPT-SoVITS api_v2.py 기동: {' '.join(cmd)}")
    start = time.perf_counter()
    # Linux(Docker)에서는 별도 프로세스 그룹으로 띄워, 종료 시 그룹 전체를 한 번에
    # 정리할 수 있게 한다 (_shutdown()의 killpg 참고).
    popen_kwargs = {}
    if os.name == "posix":
        popen_kwargs["start_new_session"] = True
    _process = subprocess.Popen(
        cmd, cwd=str(GPT_SOVITS_ROOT), env=_pythonpath_env(),
        stdout=_log_file, stderr=subprocess.STDOUT, **popen_kwargs,
    )
    atexit.register(_shutdown)

    _wait_until_ready(timeout=TTS_STARTUP_TIMEOUT_SEC)
    elapsed = time.perf_counter() - start

    vram_gb, source = _read_process_vram_gb(_process.pid)
    if vram_gb is None:
        vram_str = "확인 실패(nvidia-smi 파싱 안 됨)"
    elif source == "process":
        vram_str = f"{vram_gb:.2f}GB (프로세스별 실측)"
    else:
        vram_str = f"{vram_gb:.2f}GB (GPU 전체 사용량 — 이 시점에 다른 프로세스가 없다는 전제)"
    logger.info(f"GPT-SoVITS TTS 서버 기동 완료 ({elapsed:.1f}s, pid={_process.pid}), VRAM 사용량={vram_str}")

    _warm_up()


def _warm_up() -> None:
    """첫 합성 호출이 이후 호출들보다 훨씬 느릴 수 있음을 실측으로 확인함(STEP 11,
    2026-07-27 — 같은 조건에서도 첫 호출만 10초 넘게 걸리고 이후는 1~2초대로 떨어지는
    경우를 관찰. CUDA 커널 워밍업 등이 원인으로 추정). 실제 사용자 요청이 이 비용을
    물지 않도록 서버 기동 시 미리 한 번 소모성 합성을 해서 흡수해둔다."""
    try:
        start = time.perf_counter()
        for _ in synthesize_stream("워밍업", DEFAULT_VOICE_PROFILE_ID):
            pass
        logger.info(f"TTS 워밍업 완료 ({time.perf_counter() - start:.1f}s)")
    except Exception as e:
        logger.warning(f"TTS 워밍업 실패(치명적이지 않음, 첫 실제 요청이 느릴 수 있음): {e}")


def _ensure_profile_loaded(profile_id: str) -> dict:
    global _loaded_profile_id
    profile = get_profile(profile_id)
    if profile is None:
        raise ValueError(f"등록되지 않은 profile_id: {profile_id}")
    if _loaded_profile_id == profile_id:
        return profile

    start = time.perf_counter()
    requests.get(f"{BASE_URL}/set_gpt_weights", params={"weights_path": profile["gpt_weight"]}, timeout=60).raise_for_status()
    requests.get(f"{BASE_URL}/set_sovits_weights", params={"weights_path": profile["sovits_weight"]}, timeout=60).raise_for_status()
    _loaded_profile_id = profile_id
    logger.info(f"TTS 화자 가중치 교체 완료: profile_id={profile_id} ({time.perf_counter() - start:.1f}s)")
    return profile


class Tone(NamedTuple):
    """졸음 단계로 결정된 합성 어조. profile_id는 화자 가중치, speed_factor는 말 속도."""

    profile_id: str
    speed_factor: float
    level: Optional[int]


def resolve_tone(context: Optional[dict], default_profile_id: str = DEFAULT_VOICE_PROFILE_ID) -> Tone:
    """공통 운전 상태 맥락의 drowsiness_level로 합성 어조를 고른다.

    업무 전달 문서의 "TTS는 동일한 drowsiness_level로 어조를 선택한다" 요건에 해당한다.
    다만 **단계별 어조 규격 문서(TTS_단계별_어조_캐시_구현_전달사항_20260731.md)를 아직
    받지 못해서**, 여기서는 배선만 완성하고 매핑은 config의 빈 dict로 둔다 — 즉 기본
    동작은 지금까지와 완전히 동일(기본 프로필, speed 1.0)하다. 규격이 오면
    ILONA_TTS_TONE_PROFILE_MAP / ILONA_TTS_TONE_SPEED_MAP만 채우면 된다
    (config.py의 해당 주석 참고).

    context가 없어도(폴백 REST 경로 등) 항상 유효한 Tone을 돌려준다."""
    level = driving_context.drowsiness_level(context)

    profile_id = TTS_TONE_PROFILE_MAP.get(level, default_profile_id) if level is not None else default_profile_id
    speed_factor = TTS_TONE_SPEED_MAP.get(level, TTS_DEFAULT_SPEED_FACTOR) if level is not None else TTS_DEFAULT_SPEED_FACTOR

    if level is not None:
        logger.info(
            f"TTS 어조 선택: drowsiness_level={level} → profile={profile_id}, "
            f"speed_factor={speed_factor}"
            + ("" if TTS_TONE_PROFILE_MAP or TTS_TONE_SPEED_MAP else " (단계별 매핑 미설정 — 기본값 사용)")
        )
    return Tone(profile_id=profile_id, speed_factor=speed_factor, level=level)


def _peak_of(pcm: bytes) -> float:
    """PCM 청크의 피크(0~1). 헤더가 붙어 오면 건너뛴다."""
    body = pcm[44:] if pcm[:4] == b"RIFF" else pcm
    if len(body) < 2:
        return 0.0
    a = np.frombuffer(body[: len(body) // 2 * 2], dtype=np.int16)
    return float(np.abs(a).max()) / 32768.0 if a.size else 0.0


def _synthesis_failed(pcm: bytes, text: str) -> Optional[str]:
    """합성 결과가 사실상 무음이면 사유 문자열을, 정상이면 None 을 돌려준다.

    GPT-SoVITS 가 가끔 텍스트를 읽다 말고 짧고 작은 소리만 낸다. 실측에서 정상은
    피크 0.85 이상인데 실패는 0.119 였고, 길이도 2.42초 → 0.82초로 줄었다.
    둘 중 하나만 걸려도 실패로 본다 — 피크가 살아도 길이가 3분의 1이면 문장이
    중간에 잘린 것이고, 길이가 맞아도 피크가 없으면 안 들린다.
    """
    if not pcm:
        return "빈 응답"
    # 32kHz mono int16 (TTS_MEDIA_TYPE=raw). wav 헤더가 붙는 설정이면 44B 를 건너뛴다.
    body = pcm[44:] if pcm[:4] == b"RIFF" else pcm
    if len(body) < 2:
        return "빈 응답"
    a = np.frombuffer(body[: len(body) // 2 * 2], dtype=np.int16)
    if a.size == 0:
        return "빈 응답"
    peak = float(np.abs(a).max()) / 32768.0
    sec = a.size / TTS_OUTPUT_SAMPLE_RATE
    if peak < TTS_MIN_PEAK:
        return f"피크 {peak:.3f} < {TTS_MIN_PEAK}"
    # 텍스트가 아주 짧으면 길이 하한이 의미 없다 (한두 글자는 원래 짧다).
    if len(text) >= 5 and sec < len(text) * TTS_MIN_SEC_PER_CHAR:
        return f"길이 {sec:.2f}s < {len(text) * TTS_MIN_SEC_PER_CHAR:.2f}s ({len(text)}자)"
    return None


def _padded_text(text: str, attempt: int) -> Optional[str]:
    """이번 시도에 쓸 보정 문구. 보정이 필요 없으면 None.

    짧은 문장은 AR 생성이 붕괴한다(config.TTS_SHORT_TEXT_CHARS 주석 참고).
    **실패한 뒤에만** 붙임말을 붙여서, 정상 턴에서는 클라이언트에 나간 문구와
    실제 음성이 어긋나지 않게 한다.
    """
    if not TTS_SHORT_TEXT_PREFIX or attempt < TTS_SHORT_TEXT_PAD_AFTER:
        return None
    body = text.strip()
    if not body or len(body) >= TTS_SHORT_TEXT_CHARS:
        return None
    return f"{TTS_SHORT_TEXT_PREFIX} {body}"


def synthesize_stream(
    text: str, profile_id: str, speed_factor: float = TTS_DEFAULT_SPEED_FACTOR
) -> Generator[bytes, None, None]:
    """streaming_mode로 오디오를 청크(raw int16 PCM, 32kHz mono) 단위로 순차 반환한다.
    첫 청크가 나오기까지 걸린 시간(ms)과 합성 완료 시간을 로그로 남긴다."""
    load_model()
    profile = _ensure_profile_loaded(profile_id)

    params = {
        "text": text,
        "text_lang": "ko",
        "ref_audio_path": profile["ref_audio"],
        "prompt_text": profile["ref_text"],
        "prompt_lang": "ko",
        "text_split_method": "cut5",
        "media_type": TTS_MEDIA_TYPE,
        # 값의 의미와 실측 비교는 config.py의 TTS_STREAMING_MODE 주석 참고.
        # 기본값(true)은 조각 단위라 청크가 1개만 나온다 — 출력 스트리밍을 실제로
        # 살리려면 2 또는 3이 필요하다.
        "streaming_mode": TTS_STREAMING_MODE,
        "min_chunk_length": TTS_MIN_CHUNK_LENGTH,
        "overlap_length": TTS_OVERLAP_LENGTH,
        "speed_factor": speed_factor,
        # 조기 종료(거의 무음) 빈도를 줄인다 — config.TTS_TEMPERATURE 주석 참고.
        "temperature": TTS_TEMPERATURE,
    }

    start = time.perf_counter()
    total_bytes = 0
    # 거의 무음으로 나온 합성은 버리고 다시 요청한다 (config.TTS_MIN_PEAK 주석 참고).
    # 첫 청크를 **내보내기 전에** 재기 때문에, 실패분이 클라이언트로 새어나가지 않는다.
    # streaming_mode 를 2/3 으로 올려 청크가 잘게 쪼개지면 첫 청크만으로는 판단이
    # 약해지지만, 그때도 "첫 조각이 거의 무음" 은 여전히 실패 신호다.
    # 전부 실패했을 때 쓸 "그나마 나은" 후보. 마지막 시도가 가장 나쁠 수도 있어서
    # (실측: 1차 0.091 → 2차 0.335) 시도마다 피크를 재서 최선을 들고 간다.
    best_first, best_peak = b"", -1.0
    for attempt in range(TTS_RETRY_MAX + 1):
        pad = _padded_text(text, attempt)
        if pad and params["text"] != pad:
            logger.info(f"짧은 문장 보정 적용 — {text!r} → {pad!r}")
            latency_logger.info(f"tts_short_pad attempt={attempt} text_len={len(text)}")
            params["text"] = pad
        with requests.get(f"{BASE_URL}/tts", params=params, stream=True, timeout=30) as resp:
            resp.raise_for_status()
            stream = resp.iter_content(chunk_size=None)
            first = next((c for c in stream if c), b"")
            elapsed_ms = (time.perf_counter() - start) * 1000

            bad = _synthesis_failed(first, text)
            if bad:
                peak = _peak_of(first)
                if peak > best_peak:
                    best_first, best_peak = first, peak
                if attempt < TTS_RETRY_MAX:
                    logger.warning(
                        f"TTS 합성 실패로 판단해 재시도합니다 ({attempt + 1}/{TTS_RETRY_MAX}) — "
                        f"{bad}, text={text!r}"
                    )
                    latency_logger.info(
                        f"tts_retry attempt={attempt + 1} reason={bad} text_len={len(text)}"
                    )
                    continue
                # 마지막 시도까지 실패 — 후보 중 피크가 가장 큰 것으로 내보낸다.
                # 이 경우 뒤따르는 청크는 버린다 (다른 시도의 앞부분과 이어붙이면 깨진다).
                logger.error(
                    f"TTS {TTS_RETRY_MAX + 1}회 모두 무음에 가깝습니다 — {bad}, "
                    f"최선 피크 {best_peak:.3f}, text={text!r}"
                )
                latency_logger.info(
                    f"tts_retry_exhausted attempts={TTS_RETRY_MAX + 1} "
                    f"best_peak={best_peak:.3f} text_len={len(text)}"
                )
                first = best_first

            total_bytes = len(first)
            latency_logger.info(
                f"TTS 첫 청크: {elapsed_ms:.0f}ms (profile={profile_id}, "
                f"speed={speed_factor}, text_len={len(text)})"
            )
            logger.info(f"TTS 첫 청크 도착: {elapsed_ms:.0f}ms")
            yield first
            for chunk in stream:
                if not chunk:
                    continue
                total_bytes += len(chunk)
                yield chunk
        break

    # 첫 청크와 전체 합성 완료를 분리해서 기록한다 — 출력 스트리밍으로 줄일 수 있는
    # 구간이 정확히 이 둘의 차이라서, 나중에 그 작업의 효과를 재려면 둘 다 필요하다.
    elapsed_ms = (time.perf_counter() - start) * 1000
    latency_logger.info(
        f"TTS 합성 완료: {elapsed_ms:.0f}ms (profile={profile_id}, {total_bytes} bytes)"
    )
