"""
공용 로거 모듈.

- 콘솔 출력 + logs/app.log(일반 로그) + logs/latency.log(단계별 지연시간 전용) 두 파일로 분리 기록한다.
- 파일이 무한정 커지지 않도록 RotatingFileHandler를 사용한다.
- 이후 모든 서버 코드는 print() 대신 get_logger()로 얻은 로거를 사용한다.
"""

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

# 로그 디렉토리. 컨테이너에서는 ILONA_LOG_DIR로 바꿔 마운트된 경로를 쓸 수 있다.
# config.py를 import하지 않는 이유: config가 logger를 쓰는 순환 import를 피하기 위함.
_env_log_dir = os.getenv("ILONA_LOG_DIR")
if _env_log_dir:
    _candidate = Path(_env_log_dir)
    LOG_DIR = _candidate if _candidate.is_absolute() else (
        Path(__file__).resolve().parent.parent.parent / _candidate
    )
else:
    # server/utils/logger.py -> server/utils -> server -> ilona-voice-ai
    LOG_DIR = Path(__file__).resolve().parent.parent.parent / "logs"
LOG_DIR.mkdir(parents=True, exist_ok=True)

LOG_LEVEL = getattr(logging, os.getenv("ILONA_LOG_LEVEL", "INFO").upper(), logging.INFO)
LOG_FORMAT = "%(asctime)s [%(levelname)s] %(name)s: %(message)s"
MAX_BYTES = 10 * 1024 * 1024  # 10MB
BACKUP_COUNT = 5

_configured = False


def _configure_root_once() -> None:
    """app.log(일반) + 콘솔 핸들러를 루트 로거에 한 번만 부착한다."""
    global _configured
    if _configured:
        return

    formatter = logging.Formatter(LOG_FORMAT)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    console_handler.setLevel(LOG_LEVEL)

    app_file_handler = RotatingFileHandler(
        LOG_DIR / "app.log", maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
    )
    app_file_handler.setFormatter(formatter)
    app_file_handler.setLevel(LOG_LEVEL)

    root_logger = logging.getLogger()
    root_logger.setLevel(LOG_LEVEL)
    root_logger.addHandler(console_handler)
    root_logger.addHandler(app_file_handler)

    _configured = True


def get_logger(name: str) -> logging.Logger:
    """모듈별 로거를 반환한다. 콘솔 + logs/app.log에 기록된다."""
    _configure_root_once()
    return logging.getLogger(name)


def get_latency_logger() -> logging.Logger:
    """지연시간 전용 로거. logs/latency.log에만 기록하고 상위(root)로 전파하지 않는다."""
    logger = logging.getLogger("latency")
    if not logger.handlers:
        formatter = logging.Formatter(LOG_FORMAT)
        latency_file_handler = RotatingFileHandler(
            LOG_DIR / "latency.log", maxBytes=MAX_BYTES, backupCount=BACKUP_COUNT, encoding="utf-8"
        )
        latency_file_handler.setFormatter(formatter)
        latency_file_handler.setLevel(logging.INFO)
        logger.addHandler(latency_file_handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False  # app.log에 중복 기록되지 않도록
    return logger
