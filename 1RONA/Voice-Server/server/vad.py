"""
Silero VAD 래퍼 + 발화 시작/종료 상태 머신.

상태 머신: IDLE -> SPEAKING -> (무음 config.VAD_SILENCE_THRESHOLD_MS 지속) -> SPEECH_ENDED
SPEECH_ENDED는 그 이벤트가 발생한 프레임 호출에서만 1회성으로 반환되고,
내부 상태는 곧바로 IDLE로 돌아가 다음 발화를 감지할 준비를 한다.
"""

from enum import Enum, auto
from typing import Callable, Optional

import numpy as np
import torch

from server.config import (
    VAD_SAMPLE_RATE,
    VAD_FRAME_SAMPLES,
    VAD_SILENCE_THRESHOLD_MS,
    VAD_SPEECH_PROB_THRESHOLD,
)
from server.utils.logger import get_logger

logger = get_logger(__name__)


class VADState(Enum):
    IDLE = auto()
    SPEAKING = auto()
    SPEECH_ENDED = auto()


class VoiceActivityDetector:
    """프레임 단위(16kHz 기준 512 샘플=32ms)로 오디오를 받아 발화 시작/종료를 판정하는 상태 머신."""

    def __init__(
        self,
        sample_rate: int = VAD_SAMPLE_RATE,
        silence_threshold_ms: int = VAD_SILENCE_THRESHOLD_MS,
        speech_prob_threshold: float = VAD_SPEECH_PROB_THRESHOLD,
        on_speech_start: Optional[Callable[[], None]] = None,
        on_speech_end: Optional[Callable[[], None]] = None,
    ):
        if sample_rate != 16000 and sample_rate != 8000:
            raise ValueError("Silero VAD는 8000Hz 또는 16000Hz만 지원합니다.")

        self.sample_rate = sample_rate
        self.frame_samples = VAD_FRAME_SAMPLES if sample_rate == 16000 else 256
        self.frame_ms = self.frame_samples / sample_rate * 1000
        self.silence_threshold_ms = silence_threshold_ms
        self.speech_prob_threshold = speech_prob_threshold
        self._on_speech_start = on_speech_start
        self._on_speech_end = on_speech_end

        self._model, _ = torch.hub.load("snakers4/silero-vad", "silero_vad", trust_repo=True)
        self._model.reset_states()

        self.state = VADState.IDLE
        self._silence_accum_ms = 0.0

        logger.info(
            f"Silero VAD 로드 완료 (frame={self.frame_samples} samples/{self.frame_ms:.1f}ms, "
            f"silence_threshold={self.silence_threshold_ms}ms, prob_threshold={self.speech_prob_threshold})"
        )

    def process_frame(self, frame: np.ndarray) -> VADState:
        """정확히 frame_samples 길이의 오디오 프레임을 받아 상태를 갱신하고 반환한다.

        반환값이 VADState.SPEECH_ENDED인 경우는 이번 프레임에서 막 발화 종료가
        확정된 순간뿐이며, 다음 프레임부터는 다시 IDLE 상태로 관찰된다.
        """
        if frame.shape[-1] != self.frame_samples:
            raise ValueError(
                f"frame 길이는 반드시 {self.frame_samples} samples여야 합니다 "
                f"(받은 값: {frame.shape[-1]})"
            )

        tensor = torch.from_numpy(np.asarray(frame, dtype=np.float32))
        speech_prob = self._model(tensor, self.sample_rate).item()
        is_speech = speech_prob >= self.speech_prob_threshold

        if self.state == VADState.IDLE:
            if is_speech:
                self.state = VADState.SPEAKING
                self._silence_accum_ms = 0.0
                logger.info(f"발화 시작 감지 (prob={speech_prob:.3f})")
                if self._on_speech_start:
                    self._on_speech_start()
            return self.state

        if self.state == VADState.SPEAKING:
            if is_speech:
                self._silence_accum_ms = 0.0
                return self.state

            self._silence_accum_ms += self.frame_ms
            if self._silence_accum_ms >= self.silence_threshold_ms:
                logger.info(f"무음 {self._silence_accum_ms:.0f}ms 지속 → 발화 종료 판정")
                if self._on_speech_end:
                    self._on_speech_end()
                self.state = VADState.IDLE
                self._silence_accum_ms = 0.0
                return VADState.SPEECH_ENDED
            return self.state

        return self.state

    def reset(self) -> None:
        """VAD 내부 상태(모델 히든 스테이트 + 상태 머신)를 초기화한다."""
        self._model.reset_states()
        self.state = VADState.IDLE
        self._silence_accum_ms = 0.0
