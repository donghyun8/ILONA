from __future__ import annotations

"""로컬 긴급 경고와 원격 TTS가 공유하는 단일 오디오 출력."""

import itertools
import logging
import math
import os
import queue
import threading
import wave
from pathlib import Path
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

try:
    import sounddevice as sd
    if getattr(sd, "__ilona_unavailable_stub__", False):
        sd = None
except (ImportError, OSError):  # 패키지가 있어도 Jetson에 PortAudio 공유 라이브러리가 없을 수 있다.
    sd = None


class AudioOutput:
    """긴급 로컬 경고가 원격 대화 음성보다 항상 먼저 나가는 출력 큐."""

    def __init__(self, config: dict[str, Any]):
        raw_enabled = config.get(
            "enabled", os.environ.get("ILONA_LOCAL_AUDIO_OUTPUT", "0")
        )
        self.enabled = str(raw_enabled).lower() in {"1", "true", "yes", "on"}
        self.sample_rate = int(config.get("output_sample_rate", 32000))
        self.device = config.get("output_device")
        self.alerts = config.get("alerts", {})
        self._queue: queue.PriorityQueue = queue.PriorityQueue()
        self._sequence = itertools.count()
        self._generation = 0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    @property
    def available(self) -> bool:
        return self.enabled and sd is not None

    def start(self) -> None:
        if not self.enabled:
            logger.info("Orin 로컬 오디오 출력을 사용하지 않습니다. 핸드폰 출력 모드입니다.")
            return
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._worker, name="orin-audio-output", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._queue.put((99, next(self._sequence), self._generation, b""))
        if self._thread:
            self._thread.join(timeout=2)

    def play_remote_chunk(self, pcm: bytes) -> None:
        if self.enabled and pcm:
            with self._lock:
                generation = self._generation
            self._queue.put((10, next(self._sequence), generation, pcm))

    def play_alert(self, alert_id: str) -> None:
        """대기 중인 원격 음성을 폐기하고 WAV 또는 합성 비프음을 재생한다."""
        if not self.enabled:
            return
        spec = self.alerts.get(alert_id, {})
        pcm = self._load_wav(spec.get("wav_path")) if spec.get("wav_path") else None
        if pcm is None:
            pcm = self._tone(
                frequency_hz=float(spec.get("frequency_hz", 880)),
                duration_sec=float(spec.get("duration_sec", 0.35)),
                repeats=int(spec.get("repeats", 2)),
            )
        with self._lock:
            self._generation += 1
            generation = self._generation
            self._drain_queue()
        self._queue.put((0, next(self._sequence), generation, pcm))

    def _drain_queue(self) -> None:
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                return

    def _worker(self) -> None:
        if sd is None:
            logger.warning("sounddevice가 없어 실제 오디오를 재생하지 않습니다.")
            while not self._stop.is_set():
                try:
                    self._queue.get(timeout=0.5)
                except queue.Empty:
                    pass
            return

        try:
            with sd.RawOutputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="int16",
                device=self.device,
                blocksize=0,
            ) as stream:
                while not self._stop.is_set():
                    try:
                        _priority, _seq, generation, pcm = self._queue.get(timeout=0.5)
                    except queue.Empty:
                        continue
                    with self._lock:
                        current_generation = self._generation
                    if pcm and generation == current_generation:
                        stream.write(pcm)
        except Exception:
            logger.exception("오디오 출력 스트림이 중단되었습니다.")

    def _tone(self, frequency_hz: float, duration_sec: float, repeats: int) -> bytes:
        samples = max(1, int(self.sample_rate * duration_sec))
        t = np.arange(samples, dtype=np.float32) / self.sample_rate
        envelope = np.minimum(1.0, np.minimum(t * 30, (duration_sec - t) * 30))
        wave_data = 0.35 * np.sin(2 * math.pi * frequency_hz * t) * envelope
        tone = (wave_data * 32767).astype(np.int16)
        silence = np.zeros(int(self.sample_rate * 0.12), dtype=np.int16)
        return np.concatenate([part for _ in range(max(1, repeats)) for part in (tone, silence)]).tobytes()

    def _load_wav(self, raw_path: str | None) -> bytes | None:
        if not raw_path:
            return None
        path = Path(raw_path).expanduser()
        if not path.exists():
            logger.warning("경고 WAV가 없어 비프음으로 대체합니다: %s", path)
            return None
        try:
            with wave.open(str(path), "rb") as wav:
                if (
                    wav.getnchannels() != 1
                    or wav.getsampwidth() != 2
                    or wav.getframerate() != self.sample_rate
                ):
                    logger.warning(
                        "WAV는 mono/int16/%sHz여야 합니다. 비프음으로 대체: %s",
                        self.sample_rate,
                        path,
                    )
                    return None
                return wav.readframes(wav.getnframes())
        except (wave.Error, OSError):
            logger.exception("경고 WAV를 읽지 못해 비프음으로 대체합니다: %s", path)
            return None
