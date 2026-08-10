"""
[STEP 11 검증] "서버 중복 실행" 방지 가드가 실제로 동작하는지 확인.

1번 프로세스에서 tts_service.load_model()로 실제 TTS 서버를 띄운 채로,
완전히 별도의 2번 파이썬 프로세스에서 load_model()을 호출했을 때
포트 충돌을 감지해 명확한 RuntimeError로 막는지 확인한다.
"""

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from server.tts_service import load_model  # noqa: E402

print("=== 1번 인스턴스: TTS 서버 기동 ===")
load_model()
print("1번 인스턴스 기동 완료. 이제 2번(별도 프로세스)에서 중복 기동을 시도합니다...\n")

print("=== 2번 인스턴스(별도 프로세스): 중복 기동 시도 ===")
result = subprocess.run(
    [sys.executable, "-c", "import sys; sys.path.insert(0, '.'); from server.tts_service import load_model; load_model()"],
    cwd=str(Path(__file__).resolve().parent.parent),
    capture_output=True, text=True, timeout=30,
)
print(f"2번 인스턴스 종료 코드: {result.returncode} (0이 아니어야 정상 — 가드가 막았다는 뜻)")
print(f"2번 인스턴스 STDERR 마지막 부분:\n{result.stderr[-800:]}")

if result.returncode != 0 and "이미 사용 중입니다" in result.stderr:
    print("\nPASS: 중복 실행 가드가 정상적으로 작동함")
else:
    print("\nFAIL: 가드가 작동하지 않음 — 조사 필요")
