from __future__ import annotations

"""MediaPipe FaceLandmarker(Tasks API) 래퍼: 프레임에서 얼굴 랜드마크 좌표를 뽑아준다.

mediapipe>=0.10 부터 구 Solutions API(mp.solutions.face_mesh)가 제거되어
Tasks API(mediapipe.tasks.python.vision.FaceLandmarker)를 사용한다.
모델 번들(face_landmarker.task)은 models/mediapipe/ 에 미리 받아둔다.
"""

import os
import sys
import time
import types
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# MediaPipe 0.10 top-level import가 사용하지 않는 Audio Tasks까지 불러오면서
# Jetson PortAudio에서 무기한 멈출 수 있다. 이 모듈은 Vision만 사용하고 실제
# 마이크는 별도 Edge 프로세스가 담당하므로 optional sounddevice를 비활성화한다.
if os.environ.get("ILONA_MEDIAPIPE_SKIP_SOUNDDEVICE", "1").lower() in {
    "1",
    "true",
    "yes",
    "on",
} and "sounddevice" not in sys.modules:
    _sounddevice_stub = types.ModuleType("sounddevice")
    _sounddevice_stub.__ilona_unavailable_stub__ = True
    sys.modules["sounddevice"] = _sounddevice_stub

import mediapipe as mp
from mediapipe.tasks.python import vision
from mediapipe.tasks.python.core.base_options import BaseOptions

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL_PATH = PROJECT_ROOT / "models" / "mediapipe" / "face_landmarker.task"

# EAR/MAR 계산에 쓰는 FaceLandmarker 468점 인덱스 (구 FaceMesh와 동일한 토폴로지)
RIGHT_EYE = [33, 160, 158, 133, 153, 144]
LEFT_EYE = [362, 385, 387, 263, 373, 380]
MOUTH = {"top": 13, "bottom": 14, "left": 78, "right": 308}

# 가림 판정에는 EAR용 6점보다 촘촘한 공식 눈 윤곽을 사용한다.
RIGHT_EYE_CONTOUR = [
    33, 7, 163, 144, 145, 153, 154, 155,
    133, 246, 161, 160, 159, 158, 157, 173,
]
LEFT_EYE_CONTOUR = [
    263, 249, 390, 373, 374, 380, 381, 382,
    362, 466, 388, 387, 386, 385, 384, 398,
]

HAND_MODEL_PATH = PROJECT_ROOT / "models" / "mediapipe" / "hand_landmarker.task"

@dataclass
class HandLandmarkResult:
    found: bool
    points: np.ndarray | None  # (21, 2) 픽셀 좌표
    image_w: int
    image_h: int


@dataclass
class FaceLandmarkResult:
    found: bool
    points: np.ndarray | None  # (478, 2) 픽셀 좌표
    transform: np.ndarray | None  # (4, 4) 얼굴 변환행렬 (머리자세 추출용)
    image_w: int
    image_h: int
    source: str = "full_frame"


class FaceMeshDetector:
    def __init__(self, model_path: str | Path = DEFAULT_MODEL_PATH, max_num_faces: int = 1,
                 min_detection_confidence: float = 0.5, min_tracking_confidence: float = 0.5,
                 running_mode: str = "VIDEO"):
        model_path = Path(model_path)
        if not model_path.exists():
            raise FileNotFoundError(
                f"MediaPipe 모델 번들이 없습니다: {model_path}\n"
                "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
                "face_landmarker/float16/1/face_landmarker.task 에서 받아 해당 경로에 저장하세요."
            )

        mode = {"IMAGE": vision.RunningMode.IMAGE, "VIDEO": vision.RunningMode.VIDEO}[running_mode]
        options = vision.FaceLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(model_path)),
            running_mode=mode,
            num_faces=max_num_faces,
            min_face_detection_confidence=min_detection_confidence,
            min_tracking_confidence=min_tracking_confidence,
            output_facial_transformation_matrixes=True,
        )
        self._landmarker = vision.FaceLandmarker.create_from_options(options)
        self._running_mode = mode
        self._last_timestamp_ms = -1

    def process(self, frame_bgr: np.ndarray, timestamp_ms: int | None = None) -> FaceLandmarkResult:
        h, w = frame_bgr.shape[:2]
        rgb = np.ascontiguousarray(frame_bgr[:, :, ::-1])
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

        if self._running_mode == vision.RunningMode.VIDEO:
            if timestamp_ms is None:
                timestamp_ms = int(time.time() * 1000)
            if timestamp_ms <= self._last_timestamp_ms:
                timestamp_ms = self._last_timestamp_ms + 1
            self._last_timestamp_ms = timestamp_ms
            result = self._landmarker.detect_for_video(mp_image, timestamp_ms)
        else:
            result = self._landmarker.detect(mp_image)

        if not result.face_landmarks:
            return FaceLandmarkResult(found=False, points=None, transform=None, image_w=w, image_h=h)

        # When multiple people are visible, prefer the largest/closest face.
        # MediaPipe's first result is not guaranteed to remain the driver and
        # could jump to a smaller passenger/background face.
        selected_index = max(
            range(len(result.face_landmarks)),
            key=lambda index: (
                max(lm.x for lm in result.face_landmarks[index])
                - min(lm.x for lm in result.face_landmarks[index])
            )
            * (
                max(lm.y for lm in result.face_landmarks[index])
                - min(lm.y for lm in result.face_landmarks[index])
            ),
        )
        landmarks = result.face_landmarks[selected_index]
        points = np.array([[lm.x * w, lm.y * h] for lm in landmarks], dtype=np.float32)
        transform = (
            np.array(
                result.facial_transformation_matrixes[selected_index],
                dtype=np.float32,
            )
            if len(result.facial_transformation_matrixes) > selected_index
            else None
        )
        return FaceLandmarkResult(found=True, points=points, transform=transform, image_w=w, image_h=h)

    def close(self):
        self._landmarker.close()


class DriverRoiFaceMeshDetector:
    """Prefer an enlarged driver ROI while retaining full-frame detection.

    The phone frontend can make a 4:3 camera frame look much larger by
    cropping it into a portrait card.  MediaPipe still receives the original
    frame, where the driver's face is comparatively small and background
    faces can compete with it.  This wrapper first runs Face Landmarker on a
    fixed driver area, maps landmarks back to full-frame coordinates, and
    falls back to an independent full-frame detector when needed.  A face
    found by the full-frame detector is accepted regardless of its centre:
    the ROI is only an optimisation hint, not a validity boundary.  Rejecting
    a valid fallback face merely because the driver moved outside the crop
    caused long false ``face_not_detected`` streaks.

    A separate full-frame VIDEO tracker is intentional. Reusing one tracker
    with differently cropped images would alternate between incompatible
    coordinate systems. Full-frame fallback runs on every ROI miss: returning
    a synthetic miss on skipped fallback frames made the UI alternate between
    detected and missing even while the full-frame detector saw the driver.
    """

    def __init__(
        self,
        model_path: str | Path = DEFAULT_MODEL_PATH,
        min_detection_confidence: float = 0.5,
        min_tracking_confidence: float = 0.5,
        roi: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 1.0),
        full_frame_fallback: bool = True,
        fallback_interval_frames: int = 1,
        detector_factory=FaceMeshDetector,
    ):
        x_min, y_min, x_max, y_max = roi
        if not (0.0 <= x_min < x_max <= 1.0 and 0.0 <= y_min < y_max <= 1.0):
            raise ValueError(f"invalid normalized driver ROI: {roi}")
        self.roi = tuple(float(value) for value in roi)
        self.fallback_interval_frames = max(1, int(fallback_interval_frames))
        self._consecutive_roi_misses = 0
        self._roi_detector = detector_factory(
            model_path=model_path,
            max_num_faces=1,
            min_detection_confidence=min_detection_confidence,
            min_tracking_confidence=min_tracking_confidence,
            running_mode="VIDEO",
        )
        self._fallback_detector = (
            detector_factory(
                model_path=model_path,
                max_num_faces=2,
                min_detection_confidence=min_detection_confidence,
                min_tracking_confidence=min_tracking_confidence,
                running_mode="IMAGE",
            )
            if full_frame_fallback
            else None
        )

    def _pixel_bounds(self, frame_bgr: np.ndarray) -> tuple[int, int, int, int]:
        height, width = frame_bgr.shape[:2]
        x_min, y_min, x_max, y_max = self.roi
        left = max(0, min(width - 2, int(round(width * x_min))))
        top = max(0, min(height - 2, int(round(height * y_min))))
        right = max(left + 2, min(width, int(round(width * x_max))))
        bottom = max(top + 2, min(height, int(round(height * y_max))))
        return left, top, right, bottom

    def process(
        self,
        frame_bgr: np.ndarray,
        timestamp_ms: int | None = None,
    ) -> FaceLandmarkResult:
        height, width = frame_bgr.shape[:2]
        left, top, right, bottom = self._pixel_bounds(frame_bgr)
        crop = np.ascontiguousarray(frame_bgr[top:bottom, left:right])
        roi_result = self._roi_detector.process(crop, timestamp_ms)
        if roi_result.found and roi_result.points is not None:
            self._consecutive_roi_misses = 0
            points = roi_result.points.copy()
            points[:, 0] += left
            points[:, 1] += top
            return FaceLandmarkResult(
                found=True,
                points=points,
                transform=roi_result.transform,
                image_w=width,
                image_h=height,
                source="driver_roi",
            )

        self._consecutive_roi_misses += 1
        should_try_fallback = (
            (self._consecutive_roi_misses - 1) % self.fallback_interval_frames == 0
        )
        if self._fallback_detector is not None and should_try_fallback:
            fallback = self._fallback_detector.process(frame_bgr, timestamp_ms)
            found = bool(fallback.found and fallback.points is not None)
            return FaceLandmarkResult(
                found=found,
                points=(fallback.points if found else None),
                transform=(fallback.transform if found else None),
                image_w=width,
                image_h=height,
                source="full_frame_fallback" if found else "not_found",
            )

        return FaceLandmarkResult(
            found=False,
            points=None,
            transform=None,
            image_w=width,
            image_h=height,
            source="not_found",
        )

    def close(self) -> None:
        self._roi_detector.close()
        if self._fallback_detector is not None:
            self._fallback_detector.close()


class HandMeshDetector:
    """MediaPipe 손 랜드마크(21개 점) 추출 래퍼 클래스"""
    def __init__(self, model_path: str | Path = HAND_MODEL_PATH, max_num_hands: int = 2,
                 min_detection_confidence: float = 0.5, min_tracking_confidence: float = 0.5,
                 running_mode: str = "VIDEO"):
        model_path = Path(model_path)
        if not model_path.exists():
            raise FileNotFoundError(f"MediaPipe 모델 번들이 없습니다: {model_path}")

        mode = {"IMAGE": vision.RunningMode.IMAGE, "VIDEO": vision.RunningMode.VIDEO}[running_mode]
        options = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(model_path)),
            running_mode=mode,
            num_hands=max_num_hands,
            min_hand_detection_confidence=min_detection_confidence,
            min_hand_presence_confidence=min_tracking_confidence,
            min_tracking_confidence=min_tracking_confidence,
        )
        self._landmarker = vision.HandLandmarker.create_from_options(options)
        self._running_mode = mode
        self._last_timestamp_ms = -1

    def process(self, frame_bgr: np.ndarray, timestamp_ms: int | None = None) -> HandLandmarkResult:
        h, w = frame_bgr.shape[:2]
        rgb = np.ascontiguousarray(frame_bgr[:, :, ::-1])
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

        if self._running_mode == vision.RunningMode.VIDEO:
            if timestamp_ms is None:
                timestamp_ms = int(time.time() * 1000)
            if timestamp_ms <= self._last_timestamp_ms:
                timestamp_ms = self._last_timestamp_ms + 1
            self._last_timestamp_ms = timestamp_ms
            result = self._landmarker.detect_for_video(mp_image, timestamp_ms)
        else:
            result = self._landmarker.detect(mp_image)

        if not result.hand_landmarks:
            return HandLandmarkResult(found=False, points=None, image_w=w, image_h=h)

        # 여러 손이 겹칠 수 있으므로 모든 손의 랜드마크 포인트를 하나의 배열로 묶는다
        all_points = []
        for landmarks in result.hand_landmarks:
            all_points.extend([[lm.x * w, lm.y * h] for lm in landmarks])
            
        points = np.array(all_points, dtype=np.float32)
        return HandLandmarkResult(found=True, points=points, image_w=w, image_h=h)

    def close(self):
        self._landmarker.close()
