"""사전 합성 오디오 캐시 (개입 경고 / 휴게소 안내).

## 왜 캐싱하는가

개입 문장은 템플릿이라 문자열이 고정이다 (context_render._INTERVENTION_POOL).
같은 문장을 매번 TTS로 다시 만들 이유가 없다. 지연이 688~1,218ms에서 사실상 0으로
줄지만 **더 중요한 것은 안정성**이다:

  - GPT-SoVITS 프로세스가 죽어도 개입 경고가 나간다 (현재는 못 나감)
  - 대화 중 STT·LLM이 GPU를 쓰는데 개입 TTS까지 겹치면 셋 다 느려진다 — 그 경합이 없어진다
  - 안전 임계 경로에서 외부 프로세스 의존이 사라진다

이 프로젝트가 이미 같은 방식을 쓰고 있다 (cached_alerts/level_alerts/*.wav — Orin이
1차 경고로 로컬 재생하는 자산). 그 설계를 개입 2·3차로 확장하는 것이다.

## 캐시 적중 규칙 — **최종 문장 전체가 키다**

액션이나 회차가 아니라 합성 직전의 텍스트를 그대로 해시한다. 그래서:

  2차 DIRECT_REMINDER          → 고정 문자열 → 항상 적중
  3차 STRONG_REST_RECOMMENDATION → 고정 문자열 → 항상 적중
  4차 REST_STOP + 이름/ETA      → "죽암휴게소까지 7분이야" 가 붙어 매번 달라짐 → 미적중,
                                  런타임 TTS로 넘어간다
  4차 REST_STOP + 이름 없음      → "가까운 쉼터로 안내할게." 는 고정 → 적중
  rest_stop_alert + 이름/ETA    → 미적중 (이름·시간이 문장 안에 있어 캐싱 불가)

특수 케이스를 코드로 분기하지 않아도 위가 자동으로 성립한다. 문구 풀을 고치면
캐시 키가 달라져 조용히 옛 오디오가 나가는 일도 없다 — 미적중이 되어 TTS로 떨어진다.

## 저장 형식

raw int16 PCM (32kHz mono s16le) — WS 응답 계약과 같은 형식이라 변환 없이 그대로
청크로 흘려보낸다. WAV 헤더를 붙이지 않는 이유가 이것이다.

생성: scripts/generate_intervention_cache.py
"""

import hashlib
import json
from pathlib import Path
from typing import Optional

from server.config import CACHED_ALERTS_DIR, TTS_OUTPUT_SAMPLE_RATE
from server.utils.logger import get_logger

logger = get_logger(__name__)

CACHE_DIR = CACHED_ALERTS_DIR / "interventions"
MANIFEST_PATH = CACHE_DIR / "manifest.json"

# 한 번 읽은 PCM은 메모리에 둔다. 문장당 100~400KB, 전체 24개여도 10MB 이하다.
_pcm_memo: dict = {}
_manifest: Optional[dict] = None


def text_key(text: str) -> str:
    """문장 → 캐시 키. 공백 정규화만 하고 내용은 그대로 해시한다."""
    return hashlib.sha1(" ".join(text.split()).encode("utf-8")).hexdigest()[:16]


def _load_manifest() -> dict:
    global _manifest
    if _manifest is not None:
        return _manifest
    if not MANIFEST_PATH.exists():
        _manifest = {}
        return _manifest
    try:
        _manifest = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
    except Exception as e:
        logger.warning(f"개입 오디오 캐시 manifest를 읽지 못했습니다 (캐시 미사용): {e}")
        _manifest = {}
    return _manifest


def reload() -> int:
    """manifest를 다시 읽는다 (캐시 재생성 후 서버 재기동 없이 반영하려면 호출)."""
    global _manifest
    _manifest = None
    _pcm_memo.clear()
    return len(_load_manifest())


def lookup(text: str) -> Optional[bytes]:
    """문장에 대응하는 raw PCM을 돌려준다. 없으면 None (호출자가 TTS로 합성)."""
    entry = _load_manifest().get(text_key(text))
    if not entry:
        return None
    key = text_key(text)
    if key in _pcm_memo:
        return _pcm_memo[key]
    path = CACHE_DIR / entry["file"]
    try:
        pcm = path.read_bytes()
    except OSError as e:
        logger.warning(f"캐시 파일을 읽지 못했습니다 (TTS로 대체): {path.name} — {e}")
        return None
    # 샘플레이트가 바뀐 뒤 옛 캐시가 남아 있으면 피치가 틀린 오디오가 나간다.
    if entry.get("sample_rate") != TTS_OUTPUT_SAMPLE_RATE:
        logger.warning(
            f"캐시 샘플레이트 불일치 (캐시 {entry.get('sample_rate')} != "
            f"서버 {TTS_OUTPUT_SAMPLE_RATE}) — 재생성이 필요합니다. 이번엔 TTS로 대체합니다."
        )
        return None
    _pcm_memo[key] = pcm
    return pcm


def stats() -> dict:
    m = _load_manifest()
    return {"entries": len(m), "dir": str(CACHE_DIR)}
