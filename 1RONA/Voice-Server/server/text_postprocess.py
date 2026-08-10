"""
LLM 출력 -> TTS 입력 사이의 한국어 후처리.

정교한 딥러닝 기반 띄어쓰기 교정(pykospacing 등)은 tensorflow 의존성이 추가로 필요해
지금의 가벼운 서버 환경과 지연시간 예산(첫 응답 2초 목표)에 위험 부담이 크다고 판단해
도입하지 않았다. 대신 실측(2026-07-28 진단)에서 반복 확인된 두 가지 문제만
규칙 기반으로 빠르게 보정한다:
  1. LLM이 가끔 섞어내는 중국어/영어 글리치 문자 (예: "tired", "休息", "zl") 제거
  2. 숫자+단위 축약형(km, kg, % 등)을 TTS가 자연스럽게 읽을 수 있는 한글 표기로 정규화
  3. 문장부호 주변 띄어쓰기 최소 보정
"""

import re

from server.config import TTS_EXCLAIM_TO_PERIOD

_ALLOWED_EXTRA = ".,!?~…·’'\" "
_FOREIGN_FRAGMENT_RE = re.compile(rf"[^가-힣0-9{re.escape(_ALLOWED_EXTRA)}]")

# 단위 뒤 경계는 \b 가 아니라 "라틴 문자가 아닐 것"으로 판정한다.
# 한글도 \w 라서 "3km를"처럼 조사가 바로 붙으면(한국어에선 이게 기본형) \b 가
# 생기지 않아 매칭이 통째로 빠진다 — 2026-07-29 실측으로 확인된 버그.
_UNIT_PATTERNS = [
    (re.compile(r"(\d+)\s*km(?![A-Za-z])", re.IGNORECASE), r"\1킬로미터"),
    (re.compile(r"(\d+)\s*kg(?![A-Za-z])", re.IGNORECASE), r"\1킬로그램"),
    (re.compile(r"(\d+)\s*cm(?![A-Za-z])", re.IGNORECASE), r"\1센티미터"),
    (re.compile(r"(\d+)\s*mm(?![A-Za-z])", re.IGNORECASE), r"\1밀리미터"),
    (re.compile(r"(\d+)\s*%"), r"\1퍼센트"),
    (re.compile(r"(\d+)\s*m(?![A-Za-z])", re.IGNORECASE), r"\1미터"),
]


def strip_foreign_fragments(text: str) -> str:
    """한글/숫자/기본 문장부호 외의 문자(라틴/한자 등 글리치)를 제거한다."""
    return _FOREIGN_FRAGMENT_RE.sub("", text)


def normalize_units(text: str) -> str:
    """자주 쓰이는 숫자+단위 축약형을 TTS가 읽기 쉬운 한글 표기로 바꾼다."""
    for pattern, repl in _UNIT_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def fix_spacing(text: str) -> str:
    """연속 공백 정리, 문장부호 앞 불필요한 공백 제거, 문장부호 뒤 한글이 바로 붙는
    경우 공백을 삽입하는 최소한의 규칙 기반 보정."""
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\s+([.,!?~])", r"\1", text)
    text = re.sub(r"([.,!?])(?=[가-힣])", r"\1 ", text)
    return text


#: 페르소나 이름을 잘못 생성하는 것을 교정한다.
#:
#: 2026-08-06 실측: 이름을 "로나"로 지정했는데 1.3B가 이름 질문 48회 중 10회(21%)를
#: **"로라"** 로 답했다. 오답은 전부 로라 하나였고 다른 이름은 0회다 — 학습 코퍼스에
#: "로라"(Laura) 토큰열이 훨씬 흔해서 생기는 기계적 오생성으로 보인다.
#: 페르소나 문구를 음절 분해 + 정답 문장 템플릿으로 바꿔 96%(46/48)까지 올렸지만
#: 남는 4%는 프롬프트로 못 잡는다. 자기 이름을 틀리는 건 사용자가 바로 알아채므로
#: 출력 단계에서 확정적으로 고친다.
#:
#: 이 서비스 응답에 "로라"가 정당하게 등장할 경우는 없다고 보고 무조건 치환한다.
_PERSONA_NAME = "로나"
_PERSONA_NAME_MISREADS = ("로라",)


def fix_persona_name(text: str) -> str:
    """페르소나 이름 오생성을 교정한다. 위 주석의 실측 근거 참고."""
    for wrong in _PERSONA_NAME_MISREADS:
        if wrong in text:
            text = text.replace(wrong, _PERSONA_NAME)
    return text


#: 문말 부호가 GPT-SoVITS 의 끝음 억양을 결정한다. 같은 문장에 부호만 바꿔 12회씩
#: 합성해 마지막 300ms F0 회귀 기울기를 잰 결과(2026-08-06 실측):
#:
#:     부호 없음  +326Hz/s (올림)   끝음 0.27s
#:     마침표 .   -111Hz/s (하강)   끝음 0.31s   ← 한국어 평서문답다
#:     마침표둘   -  4Hz/s          끝음 0.14s   (끝음이 너무 짧다)
#:     말줄임 …   +219Hz/s          끝음 0.18s
#:     물결 ~     +292Hz/s          끝음 0.29s
#:     느낌표 !   +224Hz/s (올림)   끝음 0.46s
#:
#: 실제 LLM 출력 501건의 분포는 마침표 84% / 느낌표 8% / 물음표 7% / 없음 1% 다.
#: 부호 없이 끝나는 것은 무조건 마침표를 붙인다 — 올라가는 끝음에 이득이 없다.
#: 느낌표는 강조를 잃는 트레이드오프라 기본으로 바꾸지 않는다(설정으로 켠다).
#: 물음표는 질문이므로 올라가는 것이 정상이라 건드리지 않는다.
_SENTENCE_FINAL = ".!?~…"


def ensure_final_punctuation(text: str, exclaim_to_period: bool = False) -> str:
    """문말 부호를 보정한다. 위 주석의 실측 근거 참고."""
    t = text.rstrip()
    if not t:
        return text
    if t[-1] not in _SENTENCE_FINAL:
        return t + "."
    if exclaim_to_period and t[-1] == "!":
        return t[:-1].rstrip() + "."
    return t


def postprocess_for_tts(text: str) -> str:
    # 개행이 허용 문자에 없어 strip 단계에서 삭제되면 앞뒤 단어가 붙어버린다
    # ("안녕\n반가워"→"안녕반가워") — 먼저 공백으로 정규화한다.
    text = re.sub(r"\s+", " ", text)
    # 순서 중요: normalize 가 strip 보다 먼저여야 한다. strip 이 km/kg/% 의 라틴
    # 문자를 먼저 지우면 normalize 는 영원히 매칭할 수 없다 ("3km 앞 휴게소"가
    # "3 앞 휴게소"로 나가던 버그, 2026-07-29 실측).
    text = normalize_units(text)
    text = strip_foreign_fragments(text)
    text = fix_spacing(text)
    # 문말 부호는 fix_spacing 뒤에 보정한다 — 앞에서 하면 공백 정리가 부호를 흔든다.
    text = ensure_final_punctuation(text, exclaim_to_period=TTS_EXCLAIM_TO_PERIOD)
    # 라틴/한자 전용 문장은 여기서 빈 문자열이 될 수 있다 — 호출부(pipeline)가
    # 빈 문장을 TTS 로 보내지 않도록 건너뛴다.
    return text