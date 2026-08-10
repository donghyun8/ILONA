"""
Kanana-2-1.3B-Instruct 가중치 다운로드 스크립트.

## 왜 스크립트로 만드는가
모델 가중치는 git에도 Docker 이미지에도 넣지 않고 호스트에서 bind mount하는 구조라
(README "모델 자산 준비" 참고), 새 환경에서 재현 가능하도록 다운로드 절차를 남겨둔다.

## 두 가지 주의사항 (둘 다 실측 근거 있음)

1. **symlink 회피**: huggingface_hub의 기본 캐시는 symlink 방식인데, Windows에서
   symlink 생성 권한이 없으면 다운로드가 거의 끝난 시점에 OSError(WinError 1314)로
   통째로 롤백된다 (STEP 3에서 실측). local_dir을 지정해 실제 파일로 받는다.

2. **allow_patterns로 단일 가중치만 받기**: 이 저장소에는 단일 파일(model.safetensors,
   약 2.6GB = 1.3B x bf16)과 샤드 파일(model-0000X-of-00002.safetensors +
   model.safetensors.index.json)이 **둘 다** 올라와 있다. 둘이 공존하면 transformers가
   어느 쪽을 집는지가 버전 구현에 따라 달라질 수 있어 모호하다. index.json과 샤드를
   아예 받지 않으면 transformers는 단일 파일을 쓸 수밖에 없어 동작이 결정적이 된다.
   (sglang/, assets/ 는 다른 서빙 프레임워크용/이미지라 불필요.)

## 필수 파일
model_type이 "kanana2_tiny"인 커스텀 아키텍처라 modeling_/configuration_ 파이썬 파일이
반드시 함께 있어야 하고, 로드 시 trust_remote_code=True가 필요하다.
LICENSE는 Kanana Open License 고지 의무(Notice 파일 포함) 때문에 같이 받는다.

사용:
  .venv\\Scripts\\python.exe scripts/download_kanana.py
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.config import PROJECT_ROOT  # noqa: E402

REPO_ID = "kakaocorp/kanana-2-1.3b-instruct"
DEFAULT_TARGET = PROJECT_ROOT / "models" / "kanana-2-1.3b-instruct"

# 샤드(model-0000X-of-00002.safetensors)와 model.safetensors.index.json은
# 의도적으로 제외한다 — 위 주의사항 2 참고.
ALLOW_PATTERNS = [
    "config.json",
    "generation_config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "chat_template.jinja",
    "modeling_kanana2_tiny.py",
    "configuration_kanana2_tiny.py",
    "model.safetensors",
    "LICENSE",
    "README.md",
]


def main() -> None:
    parser = argparse.ArgumentParser(description="Kanana-2-1.3B-Instruct 다운로드")
    parser.add_argument("--target", type=Path, default=DEFAULT_TARGET, help="저장 경로")
    parser.add_argument("--repo-id", default=REPO_ID)
    args = parser.parse_args()

    from huggingface_hub import snapshot_download

    print(f"저장소: {args.repo_id}")
    print(f"저장 경로: {args.target}")
    print(f"받을 파일: {len(ALLOW_PATTERNS)}개 (샤드/index.json 제외)")
    print()

    path = snapshot_download(
        repo_id=args.repo_id,
        local_dir=str(args.target),  # symlink 캐시 대신 실제 파일로 저장 (Windows 대응)
        allow_patterns=ALLOW_PATTERNS,
    )

    print(f"\n다운로드 완료: {path}\n")

    target = Path(path)
    total = 0
    for f in sorted(target.rglob("*")):
        if f.is_file():
            size = f.stat().st_size
            total += size
            print(f"  {f.relative_to(target).as_posix():40s} {size:>15,d} bytes")
    print(f"\n합계 {total:,d} bytes = {total / 1024**3:.2f} GB")

    # 필수 파일 존재 검증 — 하나라도 없으면 로드 시점에 실패하므로 여기서 잡는다.
    required = [
        "config.json", "model.safetensors", "tokenizer.json",
        "modeling_kanana2_tiny.py", "configuration_kanana2_tiny.py",
    ]
    missing = [r for r in required if not (target / r).exists()]
    if missing:
        raise SystemExit(f"[실패] 필수 파일 누락: {missing}")

    # 샤드/index가 섞여 들어오지 않았는지 확인 (모호성 제거가 목적)
    strays = [p.name for p in target.glob("model*.safetensors*") if p.name != "model.safetensors"]
    if strays:
        print(f"[경고] 예상치 못한 가중치 파일이 함께 받아졌습니다: {strays}")
        print("       model.safetensors만 남기고 삭제하는 것을 권장합니다.")
    else:
        print("검증 OK: 단일 가중치(model.safetensors)만 존재 — 로드 동작이 결정적입니다.")


if __name__ == "__main__":
    main()
