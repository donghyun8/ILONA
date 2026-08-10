"""
오디오 리샘플링, 포맷 변환, PCM 처리 유틸리티.
"""

import numpy as np
from scipy.signal import resample_poly
from math import gcd


def resample_audio(audio: np.ndarray, orig_sr: int, target_sr: int) -> np.ndarray:
    """오디오를 target_sr로 리샘플링한다 (float32 반환)."""
    if orig_sr == target_sr:
        return audio.astype(np.float32)
    g = gcd(orig_sr, target_sr)
    up, down = target_sr // g, orig_sr // g
    return resample_poly(audio, up, down).astype(np.float32)


def to_mono_16bit_pcm(audio: np.ndarray) -> np.ndarray:
    """(다채널 가능) float 오디오를 mono int16 PCM으로 변환한다."""
    if audio.ndim > 1:
        audio = audio.mean(axis=-1 if audio.shape[-1] < audio.shape[0] else 0)
    audio = np.clip(audio, -1.0, 1.0)
    return (audio * 32767.0).astype(np.int16)


def bytes_to_ndarray(audio_bytes: bytes, dtype=np.int16) -> np.ndarray:
    """WebSocket으로 수신한 raw PCM 바이트를 numpy 배열로 변환한다."""
    return np.frombuffer(audio_bytes, dtype=dtype)


def ndarray_to_bytes(audio: np.ndarray) -> bytes:
    """numpy 오디오 배열을 WebSocket 송신용 바이트(int16 PCM)로 변환한다."""
    if audio.dtype != np.int16:
        audio = (np.clip(audio, -1.0, 1.0) * 32767.0).astype(np.int16)
    return audio.tobytes()


def int16_to_float32(audio: np.ndarray) -> np.ndarray:
    """int16 PCM 배열을 VAD/STT가 기대하는 float32([-1, 1]) 배열로 변환한다."""
    return (audio.astype(np.float32) / 32768.0).clip(-1.0, 1.0)
