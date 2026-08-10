"""
LLM 로드(모델/정밀도는 config로 선택), 페르소나 프롬프트, 대화 히스토리, 스트리밍 생성.

2026-07-31 머지: gpu-server-integration(정밀도·페르소나·샘플링·context 렌더)을 베이스로
llm-kanana-migration의 세 가지를 얹었다.
  1. thinking 블록 차단(_strip_thinking + thinking_mode) — 아래 주석 참고
  2. on_first_token 훅 — /ws/voice-stream이 lm_first_token 시각을 구조화 로그로 남긴다
  3. few-shot 예시 (LLM_USE_FEW_SHOT) — base 모델용. LoRA는 few-shot 없이 학습했으므로 끈다
"""

import json
import re
import threading
import time
from typing import Callable, Generator, Optional

import kss
import torch
from transformers import (
    AutoModelForCausalLM,
    AutoTokenizer,
    BitsAndBytesConfig,
    StoppingCriteria,
    StoppingCriteriaList,
    TextIteratorStreamer,
)

from server.config import (
    LLM_DEVICE_MAP,
    LLM_DO_SAMPLE,
    LLM_DROP_INCOMPLETE_TAIL,
    LLM_MAX_NEW_TOKENS,
    LLM_MAX_SENTENCES_PER_TURN,
    LLM_MODEL_PATH,
    LLM_PERSONA_PATH,
    LLM_PRECISION,
    LLM_REPETITION_PENALTY,
    LLM_TEMPERATURE,
    LLM_THINKING_MODE,
    LLM_TOP_K,
    LLM_TOP_P,
    LLM_TRUST_REMOTE_CODE,
    LLM_USE_FEW_SHOT,
)
from server.context_render import render_context
from server.session_manager import append_turn, get_history
from server.utils.logger import get_logger, get_latency_logger

logger = get_logger(__name__)
latency_logger = get_latency_logger()

# 페르소나는 파일에서 로드한다 (기본 server/personas/default.txt,
# ILONA_LLM_PERSONA_PATH로 교체). 벤치(bench_llm.py)가 프롬프트 A/B용으로
# 이 모듈 속성을 직접 덮어쓰므로 모듈 전역으로 둔다.
PERSONA_SYSTEM_PROMPT = LLM_PERSONA_PATH.read_text(encoding="utf-8").strip()

_model = None
_tokenizer = None

# 생성 상한. 기본값의 근거와 "1문장 vs 안전 권고" 트레이드오프는 config.py 정의부 주석 참고.
# 벤치가 A/B용으로 모듈 속성을 패치할 수 있도록 모듈 전역으로 둔다.
MAX_NEW_TOKENS = LLM_MAX_NEW_TOKENS
MAX_SENTENCES_PER_TURN = LLM_MAX_SENTENCES_PER_TURN

# base 모델(LoRA 미적용)용 반말 톤 few-shot. 규칙 텍스트로 "반말로 답해"라고만 지시했을 때
# Kanana base가 48/48턴 전부 존댓말로 응답하는 걸 실측했다(2026-07-30) — 규칙만으로는
# tone이 안 잡혀서 실제 대화 턴 형태의 예시를 붙인다.
# ⚠ LoRA(kanana-lora-v3-merged)에는 쓰지 않는다. few-shot 없이 학습했고 홀드아웃에서
# 존댓말 0건이라, 켜면 오히려 학습 분포와 어긋난다 → ILONA_LLM_USE_FEW_SHOT=false.
# 세션 히스토리에는 저장하지 않고 매 요청 프롬프트에만 붙인다(실제 나눈 대화가 아니므로).
FEW_SHOT_EXAMPLES = [
    {"role": "user", "content": "너무 졸려서 눈이 자꾸 감겨요."},
    {"role": "assistant", "content": "안 돼, 지금 바로 안전한 곳에 세우고 잠깐 눈 좀 붙여."},
    {"role": "user", "content": "비가 오기 시작했어요."},
    {"role": "assistant", "content": "그럼 속도 좀 줄이고 조심히 가자, 길이 미끄러울 수 있어."},
    {"role": "user", "content": "커피 한 잔 마시고 싶어요."},
    {"role": "assistant", "content": "좋아, 다음 편의점 보이면 들르자."},
]

# Kanana-2는 thinking 모델이라 <think>...</think> 블록을 낼 수 있다. no_think 모드에서는
# 나오지 않음을 실측했지만(2026-07-30), 모델/템플릿이 바뀌어 추론이 켜지면 추론 텍스트가
# 문장 분리를 거쳐 그대로 TTS로 넘어가 **사용자에게 모델의 내부 생각이 클론 음성으로
# 재생**된다. 프롬프트 설정에만 의존하지 않고 출력단에서도 막는다.
_THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


def _strip_thinking(text: str) -> tuple:
    """완결된 <think>...</think> 블록을 제거하고, 아직 닫히지 않은 <think>가 열려 있는지를
    함께 반환한다. (제거된 텍스트, 추론이 열려있는가) 형태.

    추론이 열려 있는 동안은 뒤따르는 텍스트가 전부 추론 내용이므로, 호출자는 문장
    방출을 보류해야 한다."""
    cleaned = _THINK_BLOCK_RE.sub("", text)
    open_idx = cleaned.rfind("<think>")
    if open_idx != -1:
        return cleaned[:open_idx], True
    return cleaned, False


class _CancelStoppingCriteria(StoppingCriteria):
    """cancel_event들 중 하나라도 set되면 다음 디코딩 스텝에서 즉시 생성을 멈춘다.
    barge-in용 cancel_event와, 문장수 제한 도달 시 내부적으로만 쓰는 이벤트를 함께 받는다 —
    둘을 하나로 합치면 pipeline.py가 barge-in으로 오인해 TTS 재생을 건너뛰게 되므로 분리한다."""

    def __init__(self, *events: threading.Event):
        self.events = events

    def __call__(self, input_ids, scores, **kwargs) -> bool:
        return any(e.is_set() for e in self.events)


def load_model():
    """LLM_MODEL_PATH의 모델을 LLM_PRECISION(4bit|8bit|fp16|bf16)으로 로드한다.
    4bit 설정은 기존 서버/벤치(bench_llm.py load_candidate)와 동일하다.

    커스텀 아키텍처 모델(config.json에 auto_map — kanana-2 계열)은 모델 폴더의
    원격 코드가 있어야 로드되므로 trust_remote_code를 자동으로 켠다 (벤치와 같은 판정).
    로드 직후 VRAM 사용량을 로그로 남긴다."""
    global _model, _tokenizer
    if _model is not None:
        return _model, _tokenizer

    start = time.perf_counter()
    model_config = json.loads((LLM_MODEL_PATH / "config.json").read_text(encoding="utf-8"))
    # config.json에 auto_map이 있으면 커스텀 아키텍처라 원격 코드가 필요하다 — 자동 판별.
    # LLM_TRUST_REMOTE_CODE는 그걸 강제로 끄기 위한 탈출구다(표준 아키텍처로 되돌릴 때).
    trust_remote_code = ("auto_map" in model_config) and LLM_TRUST_REMOTE_CODE

    kwargs = {"device_map": LLM_DEVICE_MAP, "trust_remote_code": trust_remote_code}
    if LLM_PRECISION == "4bit":
        kwargs["quantization_config"] = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_compute_dtype=torch.float16,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_use_double_quant=True,
        )
    elif LLM_PRECISION == "8bit":
        kwargs["quantization_config"] = BitsAndBytesConfig(load_in_8bit=True)
    elif LLM_PRECISION == "fp16":
        kwargs["torch_dtype"] = torch.float16
    elif LLM_PRECISION == "bf16":
        kwargs["torch_dtype"] = torch.bfloat16
    else:
        raise ValueError(f"ILONA_LLM_PRECISION 값이 잘못됨: '{LLM_PRECISION}' (4bit|8bit|fp16|bf16 중 하나)")

    _tokenizer = AutoTokenizer.from_pretrained(str(LLM_MODEL_PATH), trust_remote_code=trust_remote_code)
    _model = AutoModelForCausalLM.from_pretrained(str(LLM_MODEL_PATH), **kwargs)
    elapsed = time.perf_counter() - start

    vram_gb = torch.cuda.memory_allocated() / 1024**3
    logger.info(
        f"LLM 로드 완료: {LLM_MODEL_PATH.name} ({LLM_PRECISION}"
        f"{', trust_remote_code' if trust_remote_code else ''}, {elapsed:.1f}s), "
        f"VRAM 사용량={vram_gb:.2f}GB, 페르소나={LLM_PERSONA_PATH.name}, "
        # 샘플링을 로그에 남겨야 "설정이 맞게 들어갔는지"를 코드를 열지 않고 확인할 수 있다.
        f"샘플링=(sample={LLM_DO_SAMPLE}, temp={LLM_TEMPERATURE}, top_p={LLM_TOP_P}, "
        f"top_k={LLM_TOP_K}, rep={LLM_REPETITION_PENALTY}), "
        f"상한=(tokens={MAX_NEW_TOKENS}, sentences={MAX_SENTENCES_PER_TURN})"
    )
    return _model, _tokenizer


def _split_ready_sentences(buffer: str) -> tuple:
    """buffer를 kss로 문장 분리해서, 마지막(아직 안 끝났을 수 있는) 문장을 제외한
    완성된 문장들과, 새 buffer(마지막 문장)를 반환한다.

    주의: 새 buffer는 kss 반환값이 아니라 **원본 buffer에서 잘라낸다.** kss 는 문장
    앞뒤 공백을 지워서 반환하므로, 분리가 일어난 순간 buffer 가 공백으로 끝나 있으면
    ("알겠어. 잠깐 ") 그 공백이 사라져 다음 토큰이 이전 단어에 붙는다
    ("잠깐" + "쉬자." → "잠깐쉬자"). 문장 2개 이상 생성 시 두 번째 문장의 첫 단어
    경계에서 계통적으로 발생 — 2026-07-31 실측(138건 중 2문장 103건에서 다수),
    회귀 테스트: scripts/test_split_sentences.py"""
    sentences = kss.split_sentences(buffer)
    if len(sentences) <= 1:
        return [], buffer
    idx = buffer.rfind(sentences[-1])
    tail = buffer[idx:] if idx >= 0 else sentences[-1]
    return sentences[:-1], tail


def build_messages(session_id: str, user_text: str, context: Optional[dict] = None) -> list:
    """시스템 프롬프트 + 세션 히스토리 + (선택) 운전 상태가 붙은 user 메시지를 조립한다.

    context는 매 턴 바뀌는 일시 정보라서 user 메시지에만 붙이고 히스토리에는
    남기지 않는다 (히스토리에는 사용자 발화 원문만 저장 — 오래된 상태가 다음 턴
    컨텍스트에 잔류하는 것을 막는다). 벤치가 입력 토큰 수 계산에 재사용한다."""
    history = get_history(session_id)
    user_content = user_text
    if context:
        # render_context는 넣을 게 없으면 빈 문자열을 준다 (trigger 모델의 평상시 턴처럼
        # 레벨 필드도 없고 개입 지시도 없는 경우). 그때는 아무것도 붙이지 않는다 —
        # "[운전 상태] 정보 없음." 같은 줄이 매 턴 프롬프트에 끼는 것을 막는다.
        rendered = render_context(context)
        if rendered:
            # intervention_request는 마이크 음성이 없는 선제 경고라 user_text가 비어 있다
            # (docs/23 "서버 수정 범위"). 그때는 렌더된 지시가 곧 user 메시지가 된다 —
            # 빈 줄을 덧붙이면 모델이 빈 발화에 답하려 해서 응답이 흔들린다.
            user_content = f"{rendered}\n{user_text}" if user_text else rendered
    few_shot = FEW_SHOT_EXAMPLES if LLM_USE_FEW_SHOT else []
    return (
        [{"role": "system", "content": PERSONA_SYSTEM_PROMPT}]
        + few_shot
        + history
        + [{"role": "user", "content": user_content}]
    )


def generate_stream(
    session_id: str,
    user_text: str,
    cancel_event: Optional[threading.Event] = None,
    context: Optional[dict] = None,
    on_first_token: Optional[Callable[[], None]] = None,
    max_sentences: Optional[int] = None,
) -> Generator[str, None, None]:
    """세션 히스토리를 반영해 토큰을 스트리밍으로 받으면서, kss로 문장 경계를 감지할
    때마다 완성된 문장을 yield하는 제너레이터. 생성이 끝나면 세션 히스토리에 이번 턴을 기록한다.

    cancel_event가 주어지고 set되면(barge-in 등) 다음 디코딩 스텝에서 생성을 즉시 중단한다.
    context는 Orin 상태머신이 보낸 운전 상태 dict (없으면 기존 동작 그대로)."""
    model, tokenizer = load_model()

    # 문장 상한: 기본은 config 값(대화 턴 = 1문장 확정). intervention_request는
    # docs/23 규격상 최대 2문장까지 허용되므로 호출부가 speech_constraints.max_sentences를
    # 넘겨 이 턴만 상한을 올릴 수 있다. 서버 기본값을 바꾸지 않는 것이 중요하다.
    sentence_cap = MAX_SENTENCES_PER_TURN if max_sentences is None else max(1, int(max_sentences))

    messages = build_messages(session_id, user_text, context)
    # thinking_mode는 Kanana chat template이 해석하는 변수다. 템플릿이 이 변수를 모르는
    # 모델(예: Qwen)이면 Jinja가 미사용 변수를 그냥 무시하므로 넘겨도 안전하다.
    # "auto"로 두면 모델이 </think>를 닫지 않아 태그가 매달린 채 남는 것도 확인했으므로
    # 기본값에 기대지 않고 명시한다 (2026-07-30 실측).
    prompt = tokenizer.apply_chat_template(
        messages, tokenize=False, add_generation_prompt=True, thinking_mode=LLM_THINKING_MODE,
    )
    inputs = tokenizer(prompt, return_tensors="pt").to(model.device)

    streamer = TextIteratorStreamer(tokenizer, skip_prompt=True, skip_special_tokens=True)
    sentence_limit_event = threading.Event()  # 문장수 제한 도달 시에만 켜지는 내부 전용 신호
    stop_events = [sentence_limit_event] + ([cancel_event] if cancel_event is not None else [])
    # 샘플링 파라미터는 **4개를 전부 명시한다**. 넘기지 않은 값은 모델 폴더의
    # generation_config.json 이 조용히 채우고 그게 모델마다 달라서, 명시하지 않으면
    # 모델 교체만으로 생성 조건이 바뀐다 — 기본값과 그 근거는 config.py 정의부 주석 참고.
    generation_kwargs = dict(
        **inputs, streamer=streamer, max_new_tokens=MAX_NEW_TOKENS, do_sample=LLM_DO_SAMPLE,
        stopping_criteria=StoppingCriteriaList([_CancelStoppingCriteria(*stop_events)]),
    )
    # greedy(do_sample=False)에 샘플링 값을 함께 넘기면 transformers 가 매 호출마다
    # "무시된다" 경고를 찍으므로, 샘플링을 켤 때만 전달한다.
    if LLM_DO_SAMPLE:
        generation_kwargs.update(
            temperature=LLM_TEMPERATURE, top_p=LLM_TOP_P, top_k=LLM_TOP_K,
            repetition_penalty=LLM_REPETITION_PENALTY,
        )
    thread = threading.Thread(target=model.generate, kwargs=generation_kwargs)
    thread.start()

    # 문장 상한 신호를 건 시점부터 생성 스레드가 실제로 죽기까지 걸린 시간을 잰다.
    # join()으로는 알 수 없다 — join은 TTS가 끝난 뒤에야 호출되므로 그때는 이미
    # 죽어 있어서 항상 0ms가 나온다. 감시 스레드로 "죽은 순간"을 직접 찍는다.
    # 이 값이 작아야 TTS와 LLM이 GPU에서 겹치지 않았다는 뜻이다.
    stop_timing: dict = {}

    def _watch_stop() -> None:
        sentence_limit_event.wait()
        t0 = time.perf_counter()
        thread.join()
        stop_timing["stop_to_exit_ms"] = (time.perf_counter() - t0) * 1000

    threading.Thread(target=_watch_stop, daemon=True).start()

    start = time.perf_counter()
    first_token_logged = False
    first_sentence_logged = False
    buffer = ""
    accepted_sentences: list = []

    for token_text in streamer:
        if cancel_event is not None and cancel_event.is_set():
            break
        if not first_token_logged:
            elapsed_ms = (time.perf_counter() - start) * 1000
            latency_logger.info(f"LLM 첫 토큰: {elapsed_ms:.0f}ms (session={session_id})")
            first_token_logged = True
            # 스트리밍 경로가 lm_first_token 시각을 구조화 로그로 남기기 위한 훅.
            if on_first_token is not None:
                on_first_token()

        buffer += token_text
        # 추론 블록이 열려 있는 동안은 문장을 방출하지 않는다 — 방출하면 그대로 TTS로 간다.
        visible, thinking_open = _strip_thinking(buffer)
        if thinking_open:
            continue
        # buffer를 visible 기준으로 갱신하면 이미 제거된 추론 블록이 다시 누적되지 않는다.
        ready, buffer = _split_ready_sentences(visible)
        for sentence in ready:
            elapsed_ms = (time.perf_counter() - start) * 1000
            if not first_sentence_logged:
                latency_logger.info(f"LLM 첫 문장 완성: {elapsed_ms:.0f}ms (session={session_id})")
                first_sentence_logged = True
            logger.info(f"LLM 문장 완성 ({elapsed_ms:.0f}ms): {sentence}")

            # **순서가 중요하다: 중단 신호를 먼저 걸고 나서 yield한다.**
            # 제너레이터는 yield에서 멈추고 소비자(pipeline)가 TTS 합성을 도는 동안
            # 여기로 돌아오지 않는다. 예전처럼 yield를 먼저 하면 그 몇 초 동안
            # sentence_limit_event가 안 걸린 상태라 model.generate() 스레드가 계속
            # 토큰을 뽑는다 — 같은 GPU에서 TTS와 LLM이 겹쳐 돌아 둘 다 느려진다.
            # 신호를 먼저 걸면 다음 디코딩 스텝에서 StoppingCriteria가 잡아 생성이 끝난다.
            accepted_sentences.append(sentence)
            hit_limit = len(accepted_sentences) >= sentence_cap
            if hit_limit:
                sentence_limit_event.set()
                # yield로 넘어가기 직전 상태 — 완료 조건 "첫 문장 yield 시점에
                # stop event가 이미 설정되어 있는가"를 로그로 직접 확인한다.
                latency_logger.info(
                    f"LLM yield 직전: stop_set={sentence_limit_event.is_set()}, "
                    f"generate_alive={thread.is_alive()} (session={session_id})"
                )

            yield sentence

            if hit_limit:
                break
        if len(accepted_sentences) >= sentence_cap:
            break

    was_cancelled = cancel_event is not None and cancel_event.is_set()
    hit_sentence_limit = len(accepted_sentences) >= sentence_cap

    # 생성이 추론 블록 도중에 끝났을 수 있으므로(예: max_new_tokens 소진) 여기서도 방어한다.
    tail_visible, tail_thinking_open = _strip_thinking(buffer)
    if tail_thinking_open:
        logger.warning(
            f"[{session_id}] 추론 블록이 닫히지 않은 상태로 생성이 종료됨 — 남은 텍스트를 버립니다 "
            f"(thinking_mode={LLM_THINKING_MODE})"
        )
        tail_visible = ""

    if not was_cancelled and not hit_sentence_limit and tail_visible.strip():
        tail = tail_visible.strip()
        # 이 분기는 max_new_tokens 도달로 생성이 끝났는데 완성 문장이 하나도 없던
        # 경우다. 조각이 종결부호 없이 끝났다면 문장 중간이 잘린 것 — 그대로 내보내면
        # 사용자가 끊긴 문장을 듣는다. LLM_DROP_INCOMPLETE_TAIL 이면 버린다 (A/B 중).
        if LLM_DROP_INCOMPLETE_TAIL and not tail.endswith((".", "!", "?", "…", "~")):
            logger.warning(f"미완성 조각 폐기 (max_new_tokens 도달): '{tail[:40]}'")
        else:
            elapsed_ms = (time.perf_counter() - start) * 1000
            if not first_sentence_logged:
                latency_logger.info(f"LLM 첫 문장 완성: {elapsed_ms:.0f}ms (session={session_id})")
            logger.info(f"LLM 문장 완성 ({elapsed_ms:.0f}ms, 마지막): {tail}")
            # 위와 같은 순서 — 기록·중단 신호를 먼저, yield는 마지막.
            # (이 경로는 이미 스트리밍이 끝난 뒤라 생성 스레드가 살아 있지 않을
            #  가능성이 높지만, 순서를 통일해 두는 편이 안전하다.)
            accepted_sentences.append(tail)
            sentence_limit_event.set()
            yield tail

    # 생성 스레드가 실제로 언제 끝나는지 남긴다. 문장 상한에 걸렸는데 이 값이 크면
    # stop event가 늦게 걸려 TTS와 LLM이 GPU에서 겹쳐 돌았다는 뜻이다.
    join_start = time.perf_counter()
    thread.join(timeout=5)
    join_ms = (time.perf_counter() - join_start) * 1000
    stop_to_exit = stop_timing.get("stop_to_exit_ms")
    latency_logger.info(
        f"LLM 생성 스레드 종료: "
        f"stop_event→종료 "
        f"{f'{stop_to_exit:.0f}ms' if stop_to_exit is not None else '(상한 미도달)'}, "
        f"join {join_ms:.0f}ms, 생성 시작 이후 {(time.perf_counter() - start) * 1000:.0f}ms "
        f"(alive={thread.is_alive()}, session={session_id})"
    )
    full_response = " ".join(accepted_sentences).strip()
    if was_cancelled:
        logger.info(f"[{session_id}] barge-in으로 LLM 생성 중단됨 (지금까지: '{full_response}')")
        return

    append_turn(session_id, "user", user_text)
    if full_response:  # 미완성 조각 폐기 등으로 빈 턴이면 빈 assistant 메시지를 남기지 않는다
        append_turn(session_id, "assistant", full_response)
