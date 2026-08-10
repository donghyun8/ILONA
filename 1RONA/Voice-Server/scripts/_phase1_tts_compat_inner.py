"""
[Phase 1 검증 - 내부 스크립트] transformers 버전 변경이 GPT-SoVITS(TTS)를 깨는지 판정한다.

Kanana-2-1.3b-instruct는 transformers>=4.57을 요구하지만, GPT-SoVITS의
requirements.txt는 transformers<=4.50으로 고정돼 있다. 그 핀이 "실제 비호환"인지
"보수적으로 박아둔 값"인지를 확인하는 것이 이 스크립트의 목적이다.

전수 조사 결과 GPT-SoVITS가 실제로 쓰는 transformers API는 아래 5개뿐이다:
  - AutoTokenizer / AutoModelForMaskedLM   (TTS_infer_pack/TTS.py, TextPreprocessor.py 등)
  - Wav2Vec2FeatureExtractor / HubertModel (feature_extractor/cnhubert.py)
  - transformers.logging                    (여러 곳)

검증은 3단계로 싼 것부터 진행한다. 앞 단계가 실패하면 뒤는 볼 필요가 없다.
  A. 버전 리포트
  B. 위 API들을 **GPT-SoVITS가 호출하는 방식 그대로** 재현 (실제 로컬 가중치, CPU)
  C. TTS_infer_pack으로 실제 한국어 합성 1회 (CPU) — 텍스트 클리너/g2p/jieba shim까지 포함한 통합 검증

**CPU로 돌리는 이유**: Phase 1의 질문은 "API 호환성"이지 성능이 아니다. CPU로 돌리면
현재 GPU를 점유 중인 Docker 컨테이너(팀 통합 테스트용)와 경합하지 않는다. 느린 건 무관.

실행 (cwd=GPT-SoVITS 루트, PYTHONPATH 설정 필요 — 바깥에서 세팅해서 호출한다):
  python -s scripts/_phase1_tts_compat_inner.py --out <결과wav경로>
"""

import argparse
import json
import time
import traceback
from pathlib import Path

# 이 파일은 <프로젝트루트>/scripts/ 에 있다. server 패키지를 import하지 않고
# 경로를 직접 유도해서, GPT-SoVITS의 PYTHONPATH만으로 독립 실행되게 한다.
PROJECT_ROOT = Path(__file__).resolve().parent.parent
GPT_SOVITS_ROOT = PROJECT_ROOT / "third_party" / "GPT-SoVITS"
BERT_DIR = GPT_SOVITS_ROOT / "GPT_SoVITS" / "pretrained_models" / "chinese-roberta-wwm-ext-large"
CNHUBERT_DIR = GPT_SOVITS_ROOT / "GPT_SoVITS" / "pretrained_models" / "chinese-hubert-base"
REGISTRY = PROJECT_ROOT / "voice_profiles" / "registry.json"

TEST_TEXT = "졸음이 오면 잠깐 쉬어가자."


def step_a_versions() -> dict:
    import tokenizers
    import torch
    import transformers

    info = {
        "transformers": transformers.__version__,
        "tokenizers": tokenizers.__version__,
        "torch": torch.__version__,
    }
    try:
        import huggingface_hub

        info["huggingface_hub"] = huggingface_hub.__version__
    except Exception:
        info["huggingface_hub"] = "?"
    print("[A] 버전")
    for k, v in info.items():
        print(f"      {k:18s} {v}")
    return info


def step_b_api_smoke() -> None:
    """GPT-SoVITS가 실제로 쓰는 호출 형태를 그대로 재현한다.

    특히 반환 객체를 dict 스타일로 인덱싱하는 부분(res["hidden_states"],
    feats["last_hidden_state"])이 중요하다 — transformers가 출력 객체 구조를 바꾸면
    바로 여기서 깨지기 때문에, 단순 from_pretrained 성공만 봐서는 놓친다."""
    import numpy as np
    import torch
    from transformers import (
        AutoModelForMaskedLM,
        AutoTokenizer,
        HubertModel,
        Wav2Vec2FeatureExtractor,
    )
    from transformers import logging as tf_logging

    tf_logging.set_verbosity_error()

    print("\n[B] GPT-SoVITS가 쓰는 transformers API 재현 (CPU)")

    # --- B-1. BERT: TextPreprocessor.get_bert_feature()와 동일한 호출 형태 ---
    t0 = time.perf_counter()
    tokenizer = AutoTokenizer.from_pretrained(str(BERT_DIR))
    bert = AutoModelForMaskedLM.from_pretrained(str(BERT_DIR))
    bert.eval()
    with torch.no_grad():
        inputs = tokenizer("안녕하세요 테스트입니다", return_tensors="pt")
        res = bert(**inputs, output_hidden_states=True)
        # GPT-SoVITS 원본과 동일: dict 인덱싱 + hidden_states 슬라이싱
        feat = torch.cat(res["hidden_states"][-3:-2], -1)[0].cpu()[1:-1]
    print(f"      B-1 BERT(AutoModelForMaskedLM) OK  shape={tuple(feat.shape)}  {time.perf_counter() - t0:.1f}s")

    # --- B-2. cnhubert: feature_extractor/cnhubert.py의 CNHubert.forward()와 동일 ---
    t0 = time.perf_counter()
    fe = Wav2Vec2FeatureExtractor.from_pretrained(str(CNHUBERT_DIR))
    hubert = HubertModel.from_pretrained(str(CNHUBERT_DIR))
    hubert.eval()
    dummy = np.zeros(16000, dtype=np.float32)  # 1초 무음
    with torch.no_grad():
        input_values = fe(dummy, return_tensors="pt", sampling_rate=16000).input_values
        feats = hubert(input_values)["last_hidden_state"]
    print(f"      B-2 HuBERT(HubertModel) OK        shape={tuple(feats.shape)}  {time.perf_counter() - t0:.1f}s")


def step_c_full_synthesis(out_path: Path) -> float:
    """TTS_infer_pack으로 실제 한국어 합성. 텍스트 클리너(g2pk2/jieba shim/kss)까지
    타므로, 다국어 코드 경로가 의도치 않게 트리거되는 문제(STEP 4/9에서 겪은 종류)도
    여기서 같이 드러난다."""
    import soundfile as sf

    from GPT_SoVITS.TTS_infer_pack.TTS import TTS, TTS_Config

    profile = json.loads(REGISTRY.read_text(encoding="utf-8"))["minjae"]

    print("\n[C] TTS_infer_pack 실제 한국어 합성 (CPU, is_half=False)")
    print(f"      텍스트: {TEST_TEXT}")
    t0 = time.perf_counter()
    config = TTS_Config({
        "custom": {
            # CPU 검증: fp16은 CPU에서 의미가 없고 일부 연산이 미지원이라 is_half=False 필수
            "device": "cpu",
            "is_half": False,
            "version": "v2",
            "t2s_weights_path": profile["gpt_weight"],
            "vits_weights_path": profile["sovits_weight"],
            "bert_base_path": str(BERT_DIR),
            "cnhuhbert_base_path": str(CNHUBERT_DIR),
        }
    })
    tts = TTS(config)
    load_sec = time.perf_counter() - t0
    print(f"      모델 로드 완료 ({load_sec:.1f}s)")

    t0 = time.perf_counter()
    generator = tts.run({
        "text": TEST_TEXT,
        "text_lang": "ko",
        "ref_audio_path": profile["ref_audio"],
        "prompt_text": profile["ref_text"],
        "prompt_lang": "ko",
        "text_split_method": "cut5",
    })
    sr, audio = next(generator)
    synth_sec = time.perf_counter() - t0

    out_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(out_path), audio, sr)
    duration = len(audio) / sr
    print(f"      합성 완료 ({synth_sec:.1f}s) -> {out_path}")
    print(f"      sr={sr}, 오디오 길이={duration:.2f}s, samples={len(audio)}")
    if duration < 0.3:
        raise RuntimeError(f"합성 오디오가 비정상적으로 짧습니다({duration:.2f}s) — 무음/실패 가능성")
    return duration


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", required=True, help="합성 결과 WAV 저장 경로")
    args = parser.parse_args()

    print("=" * 70)
    print("Phase 1: transformers 버전 <-> GPT-SoVITS 호환성 검증")
    print("=" * 70)

    try:
        info = step_a_versions()
        step_b_api_smoke()
        duration = step_c_full_synthesis(Path(args.out))
    except Exception:
        print("\n" + "=" * 70)
        print("RESULT: FAIL")
        print("=" * 70)
        traceback.print_exc()
        raise SystemExit(1)

    print("\n" + "=" * 70)
    print(f"RESULT: PASS  (transformers={info['transformers']}, 합성 {duration:.2f}s)")
    print("=" * 70)


if __name__ == "__main__":
    main()
