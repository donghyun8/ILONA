"""
모델 경로, 하이퍼파라미터, VRAM 예산, 타임아웃 등 전역 설정값 모음.

2026-07-28(Docker 통합): 모든 값을 환경변수로 덮어쓸 수 있게 바꿨다.
Docker 컨테이너와 Windows 로컬 개발 환경 양쪽에서 같은 코드를 쓰기 위함이며,
기본값은 기존에 로컬에서 검증된 값/상대 경로를 그대로 유지한다.
서버 IP 등 배포 환경에 종속적인 값은 절대 코드에 하드코딩하지 않는다.
"""

import os
from pathlib import Path

# 프로젝트 루트 (ilona-voice-ai/)
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _env_str(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value is not None and value != "" else default


def _env_int(name: str, default: int) -> int:
    value = os.getenv(name)
    return int(value) if value is not None and value != "" else default


def _env_float(name: str, default: float) -> float:
    value = os.getenv(name)
    return float(value) if value is not None and value != "" else default


def _env_bool(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None or value == "":
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def _env_path(name: str, default: Path) -> Path:
    """환경변수로 경로를 덮어쓴다. 상대 경로면 PROJECT_ROOT 기준으로 해석한다."""
    value = os.getenv(name)
    if value is None or value == "":
        return default
    path = Path(value)
    return path if path.is_absolute() else (PROJECT_ROOT / path)


# --- 모델 경로 ---
STT_MODEL_SIZE = _env_str("ILONA_STT_MODEL_SIZE", "large-v3")
STT_DEVICE = _env_str("ILONA_STT_DEVICE", "cuda")
STT_COMPUTE_TYPE = _env_str("ILONA_STT_COMPUTE_TYPE", "int8_float16")
# huggingface_hub 기본 캐시(symlink 방식)는 Windows에서 symlink 생성 권한이 없으면
# OSError(WinError 1314)로 다운로드가 통째로 롤백되는 문제가 있어(실측 확인, 2026-07-27),
# symlink를 쓰지 않는 일반 폴더에 실제 파일로 받아서 사용한다.
STT_MODEL_LOCAL_DIR = _env_path("ILONA_STT_MODEL_DIR", PROJECT_ROOT / "models" / "faster-whisper-large-v3")

# LLM 모델 변경 이력
#  - STEP 6(2026-07-27): Qwen2.5-7B-Instruct(4bit) 실측 VRAM 8.86GB로 예산(8GB)/실제
#    GPU(7.99GB)를 모두 초과 → Qwen2.5-3B-Instruct로 축소.
#  - 2026-07-30: Qwen2.5-3B → Kanana-2-1.3B-Instruct(카카오)로 교체. 한국어 중심 모델로
#    지시 이행/톤 일관성을 개선하는 것이 목적. 4bit 실측 VRAM 1.40GB(Qwen 3B는 2.08GB)로
#    0.68GB 절감. 이 모델은 model_type이 "kanana2_tiny"인 커스텀 아키텍처라
#    transformers>=4.57과 trust_remote_code=True가 필요하다(requirements.txt 4.57.1 고정).
LLM_MODEL_PATH = _env_path("ILONA_LLM_MODEL_DIR", PROJECT_ROOT / "models" / "kanana-2-1.3b-instruct")
LLM_DEVICE_MAP = _env_str("ILONA_LLM_DEVICE_MAP", "cuda")

# LLM 로드 정밀도. 2026-07-29 벤치 실측: 4bit는 지연 이득 없이 품질만 깎는다
# (3B는 붕괴, 1.3B는 조용한 열화 — bench/FINDINGS.md §1) → 배포는 bf16 권장.
# 기본값은 기존 서버 동작(4bit)을 유지한다 — 전환은 env로.
#
# ⚠ LoRA 병합본(kanana-lora-v3-merged)은 **반드시 bf16**이어야 한다. 미세조정으로 바뀐
# 양이 원래 가중치보다 작아 nf4 오차에 묻히면 학습 효과가 사라질 수 있고, 인수인계
# 문서의 성능 수치는 전부 bf16 측정값이다(4bit 열화폭은 미측정 = 성능을 알 수 없는 상태).
# docs/lora-handoff.md "양자화 금지" 참고.
LLM_PRECISION = _env_str("ILONA_LLM_PRECISION", "4bit")  # 4bit | 8bit | fp16 | bf16

# 페르소나 시스템 프롬프트 파일. 벤치(bench/personas/*.txt)와 같은 형식이라
# 프롬프트 A/B에서 이긴 페르소나를 파일 교체만으로 서버에 반영할 수 있다.
# ⚠ LoRA는 server/personas/daughter.txt로 학습했다 — 한 글자라도 바꾸면 재학습이다.
LLM_PERSONA_PATH = _env_path("ILONA_LLM_PERSONA_PATH", PROJECT_ROOT / "server" / "personas" / "default.txt")

# few-shot 예시 주입 여부. base 모델은 규칙 텍스트만으로 반말 톤이 안 잡혀서 예시가
# 필요했지만(아래 FEW_SHOT_EXAMPLES 주석), LoRA는 few-shot 없이 학습했고 홀드아웃에서
# 존댓말 0건이라 켜면 오히려 학습 분포와 어긋난다. LoRA 사용 시 false.
LLM_USE_FEW_SHOT = _env_bool("ILONA_LLM_USE_FEW_SHOT", True)

# Kanana는 auto_map으로 커스텀 모델 클래스(Kanana2TinyForCausalLM)를 로드하므로 필수.
# 표준 아키텍처 모델로 되돌릴 때는 false로 끌 수 있게 환경변수로 뺀다.
LLM_TRUST_REMOTE_CODE = _env_bool("ILONA_LLM_TRUST_REMOTE_CODE", True)

# Kanana-2는 thinking(추론) 모델이라 chat template이 <think> 블록을 여는 모드를 지원한다.
# 실시간 음성 대화에서는 추론 토큰이 (a) 지연을 크게 늘리고 (b) 문장 분리를 거쳐 그대로
# TTS로 넘어가 "모델의 내부 생각이 클론 음성으로 재생되는" 사고를 낼 수 있어 반드시 끈다.
# 실측(2026-07-30): 템플릿 기본값도 no_think와 동일하지만, 모델 업데이트로 기본값이
# 바뀌어도 조용히 추론이 켜지지 않도록 명시적으로 넘긴다. "auto"로 두면 모델이 </think>를
# 닫지 않아 태그가 매달린 채 남는 것도 확인했다.
LLM_THINKING_MODE = _env_str("ILONA_LLM_THINKING_MODE", "no_think")

# --- 샘플링 파라미터 ---
# **4개를 전부 명시하는 것이 이 블록의 핵심이다.** generate()에 넘기지 않은 값은
# 모델 폴더의 generation_config.json이 조용히 채우는데 그게 모델마다 다르다.
# 실제로 이 저장소에서 확인됨(2026-07-31):
#   Qwen2.5-3B/generation_config.json → temperature 0.7, top_p 0.8, top_k 20, rep 1.05
#   kanana-2-1.3b/generation_config.json → 토큰 id뿐 (빈 값)
# 그래서 Qwen→kanana 교체 때 코드를 한 줄도 안 고쳤는데 top_k가 20→50, repetition_penalty가
# 1.05→1.0으로 **조용히 바뀌었다.**
#
# 기본값 근거 (2026-07-31 확정):
#  - 원 서버 베이스라인(e26ca06)의 실효값은 0.7 / 0.9 / 20 / 1.05였다
#    (뒤 2개는 Qwen generation_config.json이 채우던 값).
#  - LoRA(kanana-lora-v3-merged) 학습·평가를 전부 이 조건에서 했으므로
#    docs/lora-handoff.md의 성능 수치와 검증 임계값은 이 값에서만 유효하다.
#  - top_p만 베이스라인 0.9에서 0.8로 낮췄다. **kanana에서 0.9와 대조한 실측은 없다** —
#    0.8을 유지하는 근거는 "LoRA를 그 조건에서 측정했다"이지 "0.9보다 낫다"가 아니다.
#  - temperature 0.4는 폴백이다. 이전에 "greedy 48턴 A/B에서 고유 응답 21/48(44%)로
#    정형 문구에 수렴"을 근거로 0.4를 채택했으나, **그 측정은 repetition_penalty가
#    소실된(=1.0) 상태에서 한 것**이다. greedy + 벌점 없음은 반복이 나기 가장 좋은
#    조합이라 원인이 temperature가 아니었을 수 있다. rep=1.05를 되살린 조건의 LoRA
#    홀드아웃 96턴에서는 같은 프롬프트 3회 중 고유 응답이 base 85% / LoRA 97%로
#    반복이 재현되지 않는다. 실사용에서 응답이 굳으면 그때 0.4로 내린다.
LLM_DO_SAMPLE = _env_bool("ILONA_LLM_DO_SAMPLE", True)
LLM_TEMPERATURE = _env_float("ILONA_LLM_TEMPERATURE", 0.7)
LLM_TOP_P = _env_float("ILONA_LLM_TOP_P", 0.8)
LLM_TOP_K = _env_int("ILONA_LLM_TOP_K", 20)
LLM_REPETITION_PENALTY = _env_float("ILONA_LLM_REPETITION_PENALTY", 1.05)

# max_new_tokens는 "폭주 방지 안전망"이고, 실제 응답 길이는 아래 문장수 제한이 결정한다.
# (실측 8.2~8.5 tok/s이므로 80토큰을 다 쓰면 10초가 걸린다 — 문장수 제한이 없으면
#  실시간성이 무너진다.)
LLM_MAX_NEW_TOKENS = _env_int("ILONA_LLM_MAX_NEW_TOKENS", 80)
# 페르소나 프롬프트로 "1~2문장" 지시를 줘도 Qwen 3B는 3~4문장을 냈고(STEP 7 재검증),
# Kanana 1.3B도 사전조사에서 4문장을 생성했다 — 프롬프트만으로는 방어가 안 되므로
# 코드 레벨에서 강제한다. 문장이 늘면 TTS 합성/재생 시간이 그대로 응답 지연에 더해진다.
LLM_MAX_SENTENCES_PER_TURN = _env_int("ILONA_LLM_MAX_SENTENCES_PER_TURN", 1)

GPT_SOVITS_ROOT = _env_path("ILONA_GPT_SOVITS_ROOT", PROJECT_ROOT / "third_party" / "GPT-SoVITS")

# STEP 4에서 등록한 화자 프로필 (voice_profiles/registry.json의 키).
# 여러 화자를 등록하게 되면 세션별로 선택하도록 확장 필요 — 지금은 단일 화자 전제.
DEFAULT_VOICE_PROFILE_ID = _env_str("ILONA_VOICE_PROFILE_ID", "minjae")

# --- LLM 대화 세션 (REST, 단일 사용자 전제) ---
# REST(/voice)는 클라이언트가 세션을 발급/전달하지 않는 무상태 요청-응답 구조라,
# 지금은 사용자가 1명뿐이라는 전제로 서버 전역 고정 세션 ID를 쓴다. 여러 사용자를
# 지원하게 되면 클라이언트가 세션 ID를 넘기는 방식으로 바꿔야 한다.
VOICE_SESSION_ID = _env_str("ILONA_VOICE_SESSION_ID", "single-user")
VOICE_PROFILES_DIR = _env_path("ILONA_VOICE_PROFILES_DIR", PROJECT_ROOT / "voice_profiles")

LOG_DIR = _env_path("ILONA_LOG_DIR", PROJECT_ROOT / "logs")
LOG_LEVEL = _env_str("ILONA_LOG_LEVEL", "INFO").upper()

# --- VAD 파라미터 (STEP 2) ---
# Silero VAD는 16kHz 입력 시 프레임 크기가 반드시 512 샘플(=32ms)이어야 함
# (30ms/480샘플 등 다른 크기는 ValueError 발생 — 실측 확인함, 2026-07-27).
VAD_SAMPLE_RATE = _env_int("ILONA_VAD_SAMPLE_RATE", 16000)
VAD_FRAME_SAMPLES = _env_int("ILONA_VAD_FRAME_SAMPLES", 512)
VAD_FRAME_MS = VAD_FRAME_SAMPLES / VAD_SAMPLE_RATE * 1000  # 32.0ms
VAD_SPEECH_PROB_THRESHOLD = _env_float("ILONA_VAD_SPEECH_PROB_THRESHOLD", 0.5)
VAD_SILENCE_THRESHOLD_MS = _env_int("ILONA_VAD_SILENCE_THRESHOLD_MS", 600)

# --- LLM 대화 히스토리 (STEP 6) ---
LLM_HISTORY_MAX_TURNS = _env_int("ILONA_LLM_HISTORY_MAX_TURNS", 8)

# 첫 문장이 max_new_tokens 안에 완성되지 않으면 미완성 조각이 그대로 TTS로 가는
# 문제가 있다 (2026-07-29 벤치 실측 1~5%, 예: "...두 변의 길이를 알면 나머").
# True면 종결부호 없이 끝난 조각을 버린다 — 대신 그 턴이 무음이 될 수 있어
# 품질 트레이드오프다.
LLM_DROP_INCOMPLETE_TAIL = _env_bool("ILONA_LLM_DROP_INCOMPLETE_TAIL", False)

# 운전 상태(context)를 LLM 프롬프트에 넣을 때의 렌더 방식 (context_render.py).
# natural=자연어 한 줄(기본) | json=JSON 그대로. 소형 모델의 JSON 에코 위험 때문에
# A/B 비교 대상 (2026-07-30 작업 요청).
# ⚠ LoRA는 natural 한 줄 형식으로 학습했다 — json으로 바꾸면 학습 조건과 어긋난다.
LLM_CONTEXT_FORMAT = _env_str("ILONA_LLM_CONTEXT_FORMAT", "natural")

# --- 실시간 PCM 스트리밍 수신 (/ws/voice-stream, 2026-07-31) ---
# 엣지(Orin)가 발화가 끝난 뒤 완성 WAV를 한 번에 보내는 대신, 발화 중 20ms PCM을
# 계속 보내고 서버가 그 사이에 STT를 선행 처리하는 경로. 기존 REST /voice와
# /ws/voice(완성 WAV)는 장애 시 폴백 경로로 그대로 유지한다.
#
# 주의: 여기서 말하는 "선행 partial STT"는 누적된 PCM snapshot을 일정 간격으로 다시
# 인식하는 방식이다. faster-whisper recognizer에 20ms frame을 상태적으로 계속 feed하는
# 진짜 incremental decoding이 아니다(CTranslate2 백엔드가 그런 API를 제공하지 않음).
VOICE_STREAM_PROTOCOL_VERSION = _env_int("ILONA_VOICE_STREAM_PROTOCOL_VERSION", 1)

# 엣지가 보내는 PCM 프레임 규격. 16kHz mono s16le 20ms = 320샘플 = 640바이트.
VOICE_STREAM_SAMPLE_RATE = _env_int("ILONA_VOICE_STREAM_SAMPLE_RATE", 16000)
VOICE_STREAM_FRAME_MS = _env_int("ILONA_VOICE_STREAM_FRAME_MS", 20)
VOICE_STREAM_FRAME_SAMPLES = VOICE_STREAM_SAMPLE_RATE * VOICE_STREAM_FRAME_MS // 1000  # 320
VOICE_STREAM_FRAME_BYTES = VOICE_STREAM_FRAME_SAMPLES * 2  # int16 → 640

# 프레임 크기를 엄격히 강제할지. 기본은 완화(False) — 엣지가 여러 프레임을 한 번에
# 묶어 보내거나 마지막 프레임이 짧게 잘리는 경우가 실제로 흔해서, 짝수 바이트이기만
# 하면 받아준다. 규격 위반을 조기에 잡고 싶으면 true로 켠다.
VOICE_STREAM_STRICT_FRAME_SIZE = _env_bool("ILONA_VOICE_STREAM_STRICT_FRAME_SIZE", False)

# 발화 하나의 PCM 상한. 16kHz mono int16 기준 120초 = 약 3.84MB.
# 엣지가 hard_endpoint를 못 보내고 끊긴 경우 메모리가 무한히 늘지 않도록 막는다.
VOICE_STREAM_MAX_UTTERANCE_MS = _env_int("ILONA_VOICE_STREAM_MAX_UTTERANCE_MS", 120_000)

# --- 선행 partial STT ---
STT_PARTIAL_ENABLED = _env_bool("ILONA_STT_PARTIAL_ENABLED", True)
# partial 재인식 주기. faster-whisper large-v3 실측 RTF≈0.12라 3초 발화 snapshot 재인식이
# 약 0.4초 걸린다. 주기를 이보다 짧게 잡으면 추론 lock에서 계속 밀려 큐만 쌓이므로
# 400ms를 기본값으로 둔다(실측 후 재조정 대상).
STT_PARTIAL_INTERVAL_MS = _env_int("ILONA_STT_PARTIAL_INTERVAL_MS", 400)
# 이 길이 미만의 누적 오디오로는 partial을 돌리지 않는다 (짧은 잡음에 헛돌지 않게).
STT_PARTIAL_MIN_AUDIO_MS = _env_int("ILONA_STT_PARTIAL_MIN_AUDIO_MS", 400)
# partial은 속도 우선(greedy), final은 품질 우선(기본 beam search).
STT_PARTIAL_BEAM_SIZE = _env_int("ILONA_STT_PARTIAL_BEAM_SIZE", 1)
STT_FINAL_BEAM_SIZE = _env_int("ILONA_STT_FINAL_BEAM_SIZE", 5)

# soft endpoint에서 final과 **같은 품질(beam=5)**로 미리 인식해두고, hard endpoint에서
# 오디오가 그대로면 그 결과를 재사용한다.
#
# 근거: 엣지는 soft(100ms 무음) 이후 500ms를 더 기다렸다가 hard를 보내는데, 그 사이
# 서버는 아무것도 확정하지 않고 놀고 있었다. 그리고 hard에서 **처음부터 다시** beam=5로
# 돌렸다(3.5초 오디오 기준 ~700ms). 실측(로그 242건)에서 soft와 hard 시점의 커밋 오디오가
# 172건(71%)에서 완전히 동일했으므로, 그 경우 재계산은 순수한 낭비다.
#
# beam=5라 품질은 final과 동일하다 — 재사용해도 인식 품질이 떨어지지 않는다.
# 오디오가 달라졌거나(재발화) 취소되면 스냅샷 검사에서 걸러져 정상 재계산으로 떨어진다.
STT_SPECULATIVE_FINAL_ENABLED = _env_bool("ILONA_STT_SPECULATIVE_FINAL_ENABLED", True)
# 서버 기동 시 STT를 한 번 헛돌려 CUDA 커널/커널 오토튜닝 비용을 미리 흡수한다
# (TTS _warm_up()과 같은 이유 — 첫 실제 요청이 이 비용을 물지 않게).
STT_WARMUP_ENABLED = _env_bool("ILONA_STT_WARMUP_ENABLED", True)

# faster-whisper 내장 VAD 필터. 반드시 켜둘 것.
# 실측(2026-07-31): 1초짜리 완전 무음(전부 0인 PCM)을 넣으면 Whisper가 "한글자막 by 한효정"
# 같은 학습 데이터 유래 문구를 지어낸다(널리 알려진 hallucination). 그대로 두면 "유효 발화가
# 없는 경우 STT·LLM·TTS가 실행되지 않는다"는 요건이 깨지고, 사용자가 말하지도 않은 내용에
# AI가 대답하는 사고가 난다. vad_filter는 비음성 구간을 인식 전에 잘라내서, 전부 무음이면
# segment가 하나도 안 나와 빈 문자열이 된다.
# 엣지도 유효 음성이 없으면 발화를 안 보내지만, 서버에서도 한 겹 더 막는다.
STT_VAD_FILTER = _env_bool("ILONA_STT_VAD_FILTER", True)
# 이 확률 이상으로 "음성 없음"이라고 판정된 segment는 결과에서 제외한다
# (vad_filter를 통과했지만 내용이 없는 구간을 한 번 더 거른다).
STT_NO_SPEECH_THRESHOLD = _env_float("ILONA_STT_NO_SPEECH_THRESHOLD", 0.8)

# --- 공통 운전 상태 맥락(context) ---
# utterance_started와 함께 받는 운전 상태 객체의 스키마 버전. 다르면 경고만 남기고
# 알고 있는 필드만 사용한다 (엣지와 서버 배포 시점이 어긋나도 턴이 죽지 않게).
# 2026-08-05: Orin이 trigger + 개입횟수 escalation 모델로 전환하며 schema_version 2를
# 보낸다(핸드오프 24번 문서 4절 실측 전문). 1로 두면 매 발화마다 불일치 경고가 찍힌다.
DRIVING_CONTEXT_SCHEMA_VERSION = _env_int("ILONA_DRIVING_CONTEXT_SCHEMA_VERSION", 2)
DRIVING_CONTEXT_ENABLED = _env_bool("ILONA_DRIVING_CONTEXT_ENABLED", True)

# --- 응답 오디오 출력 모드 (2026-07-31) ---
# wav_complete : TTS 청크를 전부 모아 완성 RIFF WAV 한 개로 전송 (기존 동작)
# pcm_stream   : 첫 청크부터 raw PCM을 즉시 흘려보냄 (엔드투엔드 출력 스트리밍)
#
# 모드는 session_start의 reply_audio_modes와 서버 지원 목록의 교집합으로 정한다.
# 이 플래그를 끄면 서버는 pcm_stream을 광고하지 않으므로, 클라이언트가 요청해도
# wav_complete로 떨어진다 — 서버를 먼저 배포해도 기존 Orin이 깨지지 않는 이유.
VOICE_STREAM_PCM_REPLY_ENABLED = _env_bool("ILONA_VOICE_STREAM_PCM_REPLY_ENABLED", True)
REPLY_AUDIO_MODE_PCM = "pcm_stream"
REPLY_AUDIO_MODE_WAV = "wav_complete"
REPLY_AUDIO_MODE_DEFAULT = REPLY_AUDIO_MODE_WAV

# 응답당 송신 대기 큐 상한(청크 개수). TTS 생성 스레드가 WebSocket 송신에 막히지
# 않도록 큐로 분리하되, 무한 적재하면 느린 네트워크에서 메모리가 계속 늘어난다.
# 상한을 넘으면 해당 턴을 취소하고 오류를 보낸다(조용히 버리지 않는다).
# 32000Hz mono int16 기준 청크 하나가 대략 수 KB~수십 KB다.
VOICE_STREAM_REPLY_QUEUE_MAXSIZE = _env_int("ILONA_VOICE_STREAM_REPLY_QUEUE_MAXSIZE", 64)

# 청크마다 reply_chunk_sent 로그를 남길지. 한 턴에 수십~수백 줄이 될 수 있어
# 운영에서 시끄러우면 끈다 (첫 청크/마지막 집계 로그는 이 값과 무관하게 항상 남는다).
VOICE_STREAM_LOG_EVERY_CHUNK = _env_bool("ILONA_VOICE_STREAM_LOG_EVERY_CHUNK", True)

# --- TTS 스트리밍 파라미터 (STEP 5) ---
# GPT-SoVITS api_v2.py를 서버 프로세스가 관리하는 상주 백그라운드 프로세스로 띄우고
# HTTP로 스트리밍 합성을 요청한다. 이 포트는 컨테이너 내부 전용이며 외부에 publish하지 않는다.
TTS_API_HOST = _env_str("ILONA_TTS_API_HOST", "127.0.0.1")
TTS_API_PORT = _env_int("ILONA_TTS_API_PORT", 9880)
# GPT-SoVITS api_v2의 streaming_mode. 소스(api_v2.py)에서 확인한 실제 의미:
#   0        비스트리밍
#   1/true   return_fragment=True — **텍스트 조각 단위** 반환. 조각별로 한 번씩만 나온다.
#            한 턴에 한 문장(LLM_MAX_SENTENCES_PER_TURN=1)이면 조각이 1개라
#            청크도 1개 → 이름은 streaming이지만 실질은 비스트리밍.
#   2        진짜 청크 스트리밍 (Medium Quality, Slow response)
#   3        진짜 청크 스트리밍 + fixed_length_chunk (Lower Quality, Faster response)
#
# 실측(2026-07-31, 같은 문구 기준):
#   mode  첫 청크    전체     청크수   첫 청크 이후 여유
#   true   3413ms   3847ms      1        434ms   ← 현재 기본값
#   2      2183ms   2627ms      2        445ms
#   3       635ms   4433ms     10       3798ms
#
# 즉 출력 스트리밍(pcm_stream)의 효과는 이 값에 전적으로 달려 있다. 기본값(true)에서는
# 청크가 1개라 스트리밍해도 얻는 게 없고, 3으로 바꾸면 첫 오디오가 2.8초 빨라진다.
# 다만 2/3은 문서상 품질이 떨어지는 옵션이라(합성 음질 변화) 임의로 바꾸지 않고
# 기본값을 그대로 두었다 — 청취 비교 후 결정할 것.
TTS_STREAMING_MODE = _env_str("ILONA_TTS_STREAMING_MODE", "true")
TTS_MEDIA_TYPE = _env_str("ILONA_TTS_MEDIA_TYPE", "raw")  # wav 헤더 없이 순수 int16 PCM 청크
TTS_MIN_CHUNK_LENGTH = _env_int("ILONA_TTS_MIN_CHUNK_LENGTH", 16)
TTS_OVERLAP_LENGTH = _env_int("ILONA_TTS_OVERLAP_LENGTH", 2)
TTS_DEVICE = _env_str("ILONA_TTS_DEVICE", "cuda")
TTS_IS_HALF = _env_bool("ILONA_TTS_IS_HALF", True)
TTS_STARTUP_TIMEOUT_SEC = _env_float("ILONA_TTS_STARTUP_TIMEOUT_SEC", 180.0)
# GPT-SoVITS 출력 오디오 포맷 (Jetson이 재생할 때 필요한 정보 — docs/voice-protocol.md 참고)
TTS_OUTPUT_SAMPLE_RATE = _env_int("ILONA_TTS_OUTPUT_SAMPLE_RATE", 32000)
TTS_OUTPUT_CHANNELS = 1
TTS_OUTPUT_SAMPLE_FORMAT = "s16le"

# --- 졸음 단계별 TTS 어조 (2026-07-31) ---
# 업무 전달 문서의 "TTS는 동일한 drowsiness_level로 어조를 선택한다" 요건에 대한 훅.
#
# 주의: 실제 단계별 어조 규격은 `TTS_단계별_어조_캐시_구현_전달사항_20260731.md`를 따르기로
# 되어 있는데 그 문서를 아직 받지 못했다. 그래서 여기서는 "context가 TTS 계층까지
# 도달하는 배선"만 만들어두고, 매핑 자체는 비워서 기본 프로필/기본 속도로 동작하게 한다
# (임의로 값을 정하면 나중에 규격이 오면 조용히 어긋나므로 의도적으로 no-op).
# 규격이 확정되면 아래 두 환경변수만 채우면 코드 수정 없이 반영된다.
#
#   ILONA_TTS_TONE_PROFILE_MAP='{"3": "minjae_urgent"}'   레벨 -> 화자 프로필 ID
#   ILONA_TTS_TONE_SPEED_MAP='{"0": 1.0, "3": 1.1}'       레벨 -> speed_factor
#
# speed_factor는 GPT-SoVITS api_v2가 이미 지원하는 파라미터라(third_party/GPT-SoVITS/
# api_v2.py) 별도 화자 등록 없이 어조를 바꿀 수 있는 가장 싼 수단이다. 반면 프로필
# 교체(_ensure_profile_loaded)는 가중치 로드 시간이 그대로 첫 청크 지연에 더해지므로,
# 레벨마다 프로필을 바꾸는 매핑은 지연 측정과 함께 결정해야 한다.
def _env_json_map(name: str, default: dict) -> dict:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return dict(default)
    import json

    parsed = json.loads(raw)
    # JSON 객체 키는 항상 문자열이라 레벨(int)로 조회할 수 있게 정규화한다.
    return {int(k): v for k, v in parsed.items()}


TTS_TONE_PROFILE_MAP = _env_json_map("ILONA_TTS_TONE_PROFILE_MAP", {})
TTS_TONE_SPEED_MAP = _env_json_map("ILONA_TTS_TONE_SPEED_MAP", {})
TTS_DEFAULT_SPEED_FACTOR = _env_float("ILONA_TTS_DEFAULT_SPEED_FACTOR", 1.0)

# --- 합성 실패(거의 무음) 검출 후 재시도 ---------------------------------
# GPT-SoVITS 가 가끔 텍스트를 제대로 읽지 않고 아주 짧고 작은 소리만 내보낸다.
# 실측(2026-08-08, child_6849, 8문장 × 6회 = 48회): 1회(2%).
#
#     '아빠지, 누구긴!'  →  0.82초 / 피크 0.119   ← 사실상 안 들림
#     정상이면            →  2.42초 / 피크 0.85 이상
#
# 대화 50턴이면 한 번쯤 응답이 안 들린다는 뜻이라 그냥 두면 시연에서 사고가 난다.
# 첫 청크를 내보내기 전에 피크와 길이를 재서 미달이면 버리고 다시 합성한다.
# 발생률이 2% 라 평균 지연 증가는 30ms 안쪽이다.
TTS_MIN_PEAK = _env_float("ILONA_TTS_MIN_PEAK", 0.35)          # int16 정규화 기준
TTS_MIN_SEC_PER_CHAR = _env_float("ILONA_TTS_MIN_SEC_PER_CHAR", 0.045)  # 글자당 최소 길이

# 재시도 3회. 1회로는 부족했다 — 2026-08-08 실측에서 **연속 실패가 2건** 나왔다.
#
#     20:16  '아빠지, 누구긴!'  1차 0.110 → 재시도 0.090 → 그대로 나감
#     23:33  '왜 안 빨라!'      1차 0.091 → 재시도 0.335 → 그대로 나감
#
# 같은 문장을 지금 36회 다시 돌리면 무음이 0개다. 즉 텍스트 고유 문제가 아니라
# **특정 시점에 몰려서** 난다. 그래서 시도를 늘리는 게 직접적인 대응이다.
# 실패했을 때만 붙으므로(발생률 2~3%) 평균 지연 영향은 여전히 30ms 안쪽이다.
TTS_RETRY_MAX = _env_int("ILONA_TTS_RETRY_MAX", 3)             # 0 이면 검사만 하고 재시도 안 함

# temperature 를 낮춰 조기 종료를 줄이려 했으나 **효과가 확인되지 않아 기본값을 유지한다.**
#
#     1차 측정 30회   기본 1.0 → 1/30 (3%)   temp 0.6 → 0/30 (0%)
#     2차 측정 30회   기본 1.0 → 2/30        temp 0.6 → 2/30        ← 차이 없음
#
# 1차의 3% → 0% 는 표본 편차였다. 대신 2차에서 **합성이 1031 → 1151ms 로 느려지고**
# 길이가 2.30 → 2.50s 로 늘었다 (길이가 는 만큼 TTS 시간이 는다). 이득 없이 지연만
# 붙으므로 1.0 으로 되돌린다. 거의 무음 출력은 위 재시도(TTS_RETRY_MAX)로 막는다.
TTS_TEMPERATURE = _env_float("ILONA_TTS_TEMPERATURE", 1.0)

# --- 짧은 문장 보정 ------------------------------------------------------
# 위 재시도는 **증상 대응**이고, 원인은 따로 있다. 2026-08-09 실측에서 무음은
# 텍스트가 짧을수록 몰린다 — 8문장(2~5자) × 3회 = 24회 기준:
#
#     조합              원본      "아빠, " 붙임
#     S6G8+old       10/24 42%     1/24  4%
#     S4G6+old        8/24 33%     1/24  4%
#     S4G2+new        4/24 17%     0/24  0%
#     (구화자 base 도 6/12 로 같이 터진다 — 체크포인트 문제가 아니다)
#
# GPT-SoVITS 의 AR 디코더가 아주 짧은 입력에서 붕괴하는 구조적 현상이다.
#
# ⚠ **합성만 길게 하고 오디오에서 붙임말을 잘라내는 방식은 안 된다.** 시도했다가 접었다.
#   cut5 는 짧은 조각을 뒷조각에 **병합**한다(merge_short_text_in_array). 그래서
#   '아빠. 딸기!' 는 두 조각이 아니라 한 조각이 되고 — 보정이 듣는 이유가 바로 이
#   병합이다 — 잘라낼 조각 경계가 원리상 생기지 않는다. 실측에서도 절단이 24회 중
#   17회 실패했고, '아빠.' 단독 합성은 그 자체가 피크 0.08 로 붕괴했다(2음절이라 같은 구간).
#
# 그래서 **실패했을 때만** 붙임말을 붙여 다시 합성한다. 정상 턴에서는 문구가 그대로라
# 클라이언트에 나간 텍스트와 음성이 일치하고, 무음이 나갈 상황에서만 조금 다른(그러나
# 자연스러운) 문장이 들린다. 실측 8문장 × 3회 = 24회:
#
#     원본            5/24 (21%)
#     '아빠, ' 붙임    0/24
#
# 붙임말은 **쉼표로** 끝낸다. 마침표는 조각을 나누려는 의도였지만 어차피 병합되고,
# 쉼표가 한 문장으로 읽혀 더 자연스럽다.
TTS_SHORT_TEXT_CHARS = _env_int("ILONA_TTS_SHORT_TEXT_CHARS", 8)   # 미만이면 보정 대상
TTS_SHORT_TEXT_PREFIX = os.getenv("ILONA_TTS_SHORT_TEXT_PREFIX", "아빠,")
# 몇 번째 재시도부터 붙임말을 쓸지. 0 이면 처음부터(문구가 늘 바뀐다), 1 이면 첫 시도는
# 원문 그대로 하고 실패했을 때만 붙인다. 빈 문자열로 두면 보정 자체를 끈다.
TTS_SHORT_TEXT_PAD_AFTER = _env_int("ILONA_TTS_SHORT_TEXT_PAD_AFTER", 1)

# 문말 느낌표를 마침표로 바꿔 TTS 에 넣을지. 2026-08-06 실측으로 느낌표는 끝음 F0 를
# +224Hz/s 올리고 마침표는 -111Hz/s 내린다(한국어 평서문은 내려가는 게 자연스럽다).
# 다만 느낌표의 강조가 사라지므로 기본은 끄고 둔다 — 실제 출력의 8%가 느낌표다.
TTS_EXCLAIM_TO_PERIOD = _env_bool("ILONA_TTS_EXCLAIM_TO_PERIOD", False)

# --- 파이프라인 단계별 타임아웃 (STEP 7 초안 -> STEP 11에서 실측 데이터로 재조정) ---
# 2026-07-28(2차): 음성 3인 통합 테스트를 위해 pipeline.py에서 타임아웃/폴백 로직을
# 잠시 비활성화(주석 처리)해서, 아래 값들은 현재 실제로 참조되지 않는다.
# 나중에 pipeline.py의 주석 처리된 블록을 복원하면 다시 쓰이게 된다.
TIMEOUT_STT_SEC = _env_float("ILONA_TIMEOUT_STT_SEC", 3.0)
TIMEOUT_LLM_FIRST_SENTENCE_SEC = _env_float("ILONA_TIMEOUT_LLM_FIRST_SENTENCE_SEC", 5.0)
TIMEOUT_TTS_FIRST_CHUNK_SEC = _env_float("ILONA_TIMEOUT_TTS_FIRST_CHUNK_SEC", 3.0)

# --- 폴백 안전 경고음 (STEP 7) ---
CACHED_ALERTS_DIR = _env_path("ILONA_CACHED_ALERTS_DIR", PROJECT_ROOT / "cached_alerts")
DEFAULT_FALLBACK_ALERT_TEXT = "졸음이 감지됐어요, 안전한 곳에 정차하세요"
DEFAULT_FALLBACK_ALERT_PATH = CACHED_ALERTS_DIR / "default_alert.wav"

# --- WebSocket/REST 서버 (STEP 8) ---
# 컨테이너에서는 0.0.0.0으로 바인딩해야 외부(Jetson)에서 접속 가능하다.
# 실제 서버 IP는 절대 코드에 넣지 않는다 — 클라이언트가 --server-url로 지정한다.
WS_HOST = _env_str("ILONA_WS_HOST", "127.0.0.1")
WS_PORT = _env_int("ILONA_WS_PORT", 8000)
MAX_UPLOAD_SIZE_BYTES = _env_int("ILONA_MAX_UPLOAD_SIZE_BYTES", 50 * 1024 * 1024)

# --- WebSocket 발화 입력 제한 (Docker 통합 시 추가) ---
# 엣지가 보내는 발화 WAV 파일 하나의 최대 크기. 16kHz mono PCM16 기준 10MB면 약 5분치라
# 정상 발화보다 훨씬 넉넉하다. 손상/악의적 입력으로 메모리를 소모하지 않도록 상한을 둔다.
MAX_UTTERANCE_BYTES = _env_int("ILONA_MAX_UTTERANCE_BYTES", 10 * 1024 * 1024)
# 한 WebSocket 연결에서 동시에 처리할 수 있는 요청 수. MVP는 1로 고정하고,
# 처리 중 새 발화가 오면 busy 이벤트로 거부한다 (docs/voice-protocol.md 참고).
MAX_CONCURRENT_REQUESTS_PER_CONNECTION = _env_int("ILONA_MAX_CONCURRENT_REQUESTS", 1)

# --- 진단 API ---
# /gpu-test는 개발/장애분석용이라 운영에서는 끌 수 있게 한다.
ENABLE_GPU_TEST_API = _env_bool("ILONA_ENABLE_GPU_TEST_API", True)

# --- VRAM 예산 (GB, STEP 0 참고) ---
VRAM_BUDGET_STT_GB = 3.0
VRAM_BUDGET_LLM_GB = 5.0
VRAM_BUDGET_TTS_GB = 2.5
VRAM_BUDGET_TOTAL_GB = 8.0

# --- 개입 문장 생성 방식 (2026-08-05) ---
# "llm"      : LLM이 required_action에 맞는 문장을 생성한다 (docs/23 규격, 기본값).
# "template" : 액션별 템플릿 풀에서 조립한다. LLM·검증기·폴백을 타지 않는다.
#
# template 근거: 홀드아웃 실측에서 v3/v4/렌더개선 세 조건 모두 iv_direct 0/6이었다
# (18회 0성공). 개입 턴은 사용자 발화가 없어 조건 입력이 12가지 상태뿐이고, 액션
# 차등화는 안전 임계적이라 확률에 맡길 이유가 없다. 지연도 2.5초 -> 1.1초로 줄어든다.
# ⚠ docs/23은 LLM 생성을 명시하므로 스펙 이탈이다 — 팀 합의 전까지 기본값은 llm.
INTERVENTION_TEXT_MODE = _env_str("ILONA_INTERVENTION_TEXT_MODE", "llm")  # llm | template
