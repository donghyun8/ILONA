"""
보유한 1분 녹음 파일을 few-shot 프로필로 등록하는 CLI 스크립트.

사용법: python scripts/register_voice.py --audio <path> --profile-id <id> --name <name>
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.utils.logger import get_logger  # noqa: E402
from server.voice_profile import register_profile  # noqa: E402

logger = get_logger(__name__)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--audio", required=True, help="등록할 원본 wav 파일 경로")
    parser.add_argument("--profile-id", required=True, help="프로필 식별자 (영문/숫자, registry.json 키)")
    parser.add_argument("--name", required=True, help="화자명")
    args = parser.parse_args()

    entry = register_profile(Path(args.audio), args.profile_id, args.name)
    print("\n=== 화자 등록 완료 ===")
    for k, v in entry.items():
        print(f"{k}: {v}")


if __name__ == "__main__":
    main()
