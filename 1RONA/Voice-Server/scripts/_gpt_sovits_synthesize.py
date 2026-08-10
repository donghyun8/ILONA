"""
GPT-SoVITS TTS_infer_pack을 이용한 단발성 합성 스크립트.

voice_profile.py의 등록 검증(4-5)과 향후 STEP 5 수동 점검에서 재사용한다.
GPT-SoVITS 레포 루트를 cwd로, PYTHONPATH에 레포 루트/GPT_SoVITS/tools를
포함한 상태로 실행해야 한다 (voice_profile.py의 _pythonpath_env() 참고).
"""

import argparse

import soundfile as sf

from GPT_SoVITS.TTS_infer_pack.TTS import TTS, TTS_Config


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--gpt", required=True)
    parser.add_argument("--sovits", required=True)
    parser.add_argument("--bert", required=True)
    parser.add_argument("--cnhubert", required=True)
    parser.add_argument("--ref-audio", required=True)
    parser.add_argument("--ref-text", required=True)
    parser.add_argument("--text", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()

    config = TTS_Config(
        {
            "custom": {
                "device": "cuda",
                "is_half": True,
                "version": "v2",
                "t2s_weights_path": args.gpt,
                "vits_weights_path": args.sovits,
                "bert_base_path": args.bert,
                "cnhuhbert_base_path": args.cnhubert,
            }
        }
    )
    tts = TTS(config)

    generator = tts.run(
        {
            "text": args.text,
            "text_lang": "ko",
            "ref_audio_path": args.ref_audio,
            "prompt_text": args.ref_text,
            "prompt_lang": "ko",
            "text_split_method": "cut5",
        }
    )
    sr, audio = next(generator)
    sf.write(args.out, audio, sr)
    print(f"합성 완료 → {args.out} (sr={sr})")


if __name__ == "__main__":
    main()
