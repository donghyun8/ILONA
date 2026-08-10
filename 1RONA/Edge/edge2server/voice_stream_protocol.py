#!/usr/bin/env python3
"""Protocol and deterministic endpoint logic for the streaming voice path.

The module deliberately has no audio/model/network dependencies so the exact
100 ms soft / 600 ms hard endpoint behaviour can be replay-tested without a
microphone or the laptop server.
"""

from __future__ import annotations

import math
import struct
import time
import uuid
from dataclasses import dataclass


PROTOCOL_VERSION = 1
AUDIO_MAGIC = b"ILV1"
AUDIO_HEADER = struct.Struct("!4s16s16sIIQQ")


def endpoint_commit_sequence(
    *,
    mode: str,
    observed_sequence: int,
    last_voiced_sequence: int,
    trim_padding_chunks: int,
) -> int:
    """Select the endpoint snapshot required by the target server contract."""

    observed = max(0, int(observed_sequence))
    if mode == "last_frame":
        return observed
    if mode == "trimmed":
        return min(
            observed,
            max(0, int(last_voiced_sequence))
            + max(0, int(trim_padding_chunks)),
        )
    raise ValueError(f"unsupported commit sequence mode: {mode}")


def _uuid_bytes(value: str) -> bytes:
    return uuid.UUID(str(value)).bytes


def encode_audio_frame(
    *,
    session_id: str,
    utterance_id: str,
    generation_id: int,
    audio_version: int,
    sequence: int,
    captured_monotonic_ns: int,
    pcm: bytes,
) -> bytes:
    """Prefix a raw PCM frame with stable IDs and ordering metadata."""

    return AUDIO_HEADER.pack(
        AUDIO_MAGIC,
        _uuid_bytes(session_id),
        _uuid_bytes(utterance_id),
        int(generation_id),
        int(audio_version),
        int(sequence),
        int(captured_monotonic_ns),
    ) + bytes(pcm)


def decode_audio_frame(payload: bytes) -> dict:
    """Decode a binary audio frame and reject malformed protocol data."""

    if len(payload) < AUDIO_HEADER.size:
        raise ValueError("audio frame is shorter than the protocol header")
    (
        magic,
        session_raw,
        utterance_raw,
        generation_id,
        audio_version,
        sequence,
        captured_ns,
    ) = AUDIO_HEADER.unpack(payload[: AUDIO_HEADER.size])
    if magic != AUDIO_MAGIC:
        raise ValueError(f"invalid audio frame magic: {magic!r}")
    return {
        "session_id": uuid.UUID(bytes=session_raw).hex,
        "utterance_id": uuid.UUID(bytes=utterance_raw).hex,
        "generation_id": generation_id,
        "audio_version": audio_version,
        "sequence": sequence,
        "captured_monotonic_ns": captured_ns,
        "pcm": payload[AUDIO_HEADER.size :],
    }


@dataclass(frozen=True)
class EndpointConfig:
    chunk_ms: int = 20
    soft_silence_ms: int = 100
    hard_silence_ms: int = 600
    start_voiced_chunks: int = 5
    resume_voiced_chunks: int = 3
    max_utterance_ms: int = 15000

    def __post_init__(self) -> None:
        if self.chunk_ms <= 0:
            raise ValueError("chunk_ms must be positive")
        if self.soft_silence_ms <= 0:
            raise ValueError("soft_silence_ms must be positive")
        if self.hard_silence_ms <= self.soft_silence_ms:
            raise ValueError("hard_silence_ms must exceed soft_silence_ms")
        if self.start_voiced_chunks <= 0 or self.resume_voiced_chunks <= 0:
            raise ValueError("voiced chunk requirements must be positive")

    @property
    def soft_silence_chunks(self) -> int:
        # Never fire earlier than the requested duration. Production PCM frames
        # are 20 ms, making 100 ms exactly five consecutive silent frames.
        return math.ceil(self.soft_silence_ms / self.chunk_ms)

    @property
    def hard_silence_chunks(self) -> int:
        return math.ceil(self.hard_silence_ms / self.chunk_ms)

    @property
    def max_utterance_chunks(self) -> int:
        return math.ceil(self.max_utterance_ms / self.chunk_ms)


class EndpointTracker:
    """Two-stage endpoint detector independent from Silero implementation.

    A soft endpoint starts speculative work but never clears audio. Speech that
    returns before the hard endpoint increments generation/audio_version and
    continues the same utterance. Only a hard endpoint commits the turn.
    """

    def __init__(self, config: EndpointConfig | None = None):
        self.config = config or EndpointConfig()
        self._generation_counter = 0
        self.reset()

    def reset(self) -> None:
        self.triggered = False
        self.soft_active = False
        self.voiced_run = 0
        self.resume_run = 0
        self.silence_run = 0
        self.active_chunks = 0
        self.utterance_id: str | None = None
        self.generation_id = 0
        self.audio_version = 0

    def cancel(self, reason: str = "cancelled") -> list[dict]:
        if not self.triggered or self.utterance_id is None:
            self.reset()
            return []
        event = self._event(
            "utterance_cancelled",
            reason=reason,
            soft_active=self.soft_active,
        )
        self.reset()
        return [event]

    def process(
        self,
        is_speech: bool,
        *,
        observed_monotonic_ns: int | None = None,
    ) -> list[dict]:
        observed_ns = observed_monotonic_ns or time.monotonic_ns()
        events: list[dict] = []

        if not self.triggered:
            self.voiced_run = self.voiced_run + 1 if is_speech else 0
            if self.voiced_run < self.config.start_voiced_chunks:
                return events
            self.triggered = True
            self._generation_counter += 1
            self.generation_id = self._generation_counter
            self.audio_version = 0
            self.utterance_id = uuid.uuid4().hex
            self.active_chunks = self.config.start_voiced_chunks
            self.silence_run = 0
            events.append(
                self._event(
                    "utterance_started",
                    observed_monotonic_ns=observed_ns,
                    preroll_chunks=self.config.start_voiced_chunks,
                )
            )
            return events

        self.active_chunks += 1
        if self.active_chunks >= self.config.max_utterance_chunks:
            events.append(
                self._event(
                    "hard_endpoint",
                    observed_monotonic_ns=observed_ns,
                    reason="max_utterance",
                    target_silence_ms=self.config.hard_silence_ms,
                    actual_silence_ms=self.silence_run
                    * self.config.chunk_ms,
                )
            )
            self.reset()
            return events

        if self.soft_active:
            if is_speech:
                self.resume_run += 1
                if self.resume_run >= self.config.resume_voiced_chunks:
                    old_generation = self.generation_id
                    old_audio_version = self.audio_version
                    self._generation_counter += 1
                    self.generation_id = self._generation_counter
                    self.audio_version += 1
                    self.soft_active = False
                    self.resume_run = 0
                    self.silence_run = 0
                    events.append(
                        self._event(
                            "soft_endpoint_cancelled",
                            observed_monotonic_ns=observed_ns,
                            cancelled_generation_id=old_generation,
                            cancelled_audio_version=old_audio_version,
                            reason="speech_resumed",
                        )
                    )
                # A possible resume suppresses hard commit while it is being
                # confirmed; one noisy frame does not reset accumulated silence.
                return events
            self.resume_run = 0
            self.silence_run += 1
            if self.silence_run >= self.config.hard_silence_chunks:
                events.append(
                    self._event(
                        "hard_endpoint",
                        observed_monotonic_ns=observed_ns,
                        reason="silence",
                        target_silence_ms=self.config.hard_silence_ms,
                        actual_silence_ms=self.silence_run
                        * self.config.chunk_ms,
                    )
                )
                self.reset()
            return events

        if is_speech:
            self.silence_run = 0
            return events

        self.silence_run += 1
        if self.silence_run >= self.config.soft_silence_chunks:
            self.soft_active = True
            self.resume_run = 0
            events.append(
                self._event(
                    "soft_endpoint",
                    observed_monotonic_ns=observed_ns,
                    target_silence_ms=self.config.soft_silence_ms,
                    actual_silence_ms=self.silence_run
                    * self.config.chunk_ms,
                )
            )
        return events

    def _event(self, event_type: str, **fields) -> dict:
        return {
            "type": event_type,
            "protocol_version": PROTOCOL_VERSION,
            "utterance_id": self.utterance_id,
            "generation_id": self.generation_id,
            "audio_version": self.audio_version,
            **fields,
        }


class AdaptiveSpeechGate:
    """Combine Silero probability with a slowly learned background energy floor."""

    def __init__(
        self,
        *,
        start_probability: float = 0.65,
        continue_probability: float = 0.50,
        min_rms: float = 0.006,
        noise_ratio: float = 1.35,
        noise_alpha: float = 0.02,
        probability_alpha: float = 0.45,
    ):
        self.start_probability = float(start_probability)
        self.continue_probability = float(continue_probability)
        self.min_rms = float(min_rms)
        self.noise_ratio = float(noise_ratio)
        self.noise_alpha = float(noise_alpha)
        self.probability_alpha = float(probability_alpha)
        self.noise_rms = max(self.min_rms / max(self.noise_ratio, 1.0), 1e-4)
        self.probability_ema = 0.0

    @property
    def energy_floor(self) -> float:
        return max(self.min_rms, self.noise_rms * self.noise_ratio)

    def observe_background(self, rms: float) -> None:
        rms_value = max(0.0, float(rms))
        self.noise_rms = (
            (1.0 - self.noise_alpha) * self.noise_rms
            + self.noise_alpha * rms_value
        )

    def reset_probability(self) -> None:
        """Clear speech-probability memory when a new listen turn begins."""

        self.probability_ema = 0.0

    def classify(self, probability: float, rms: float, *, active: bool) -> bool:
        probability_value = min(max(float(probability), 0.0), 1.0)
        rms_value = max(float(rms), 0.0)
        self.probability_ema = (
            (1.0 - self.probability_alpha) * self.probability_ema
            + self.probability_alpha * probability_value
        )
        threshold = (
            self.continue_probability if active else self.start_probability
        )
        speech = (
            self.probability_ema >= threshold
            and rms_value >= self.energy_floor
        )
        if not active and not speech:
            self.observe_background(rms_value)
        return speech
