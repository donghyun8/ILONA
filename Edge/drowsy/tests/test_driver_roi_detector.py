from __future__ import annotations

import unittest

import numpy as np

from src.drowsy.landmarks import (
    DriverRoiFaceMeshDetector,
    FaceLandmarkResult,
)


class _FakeDetector:
    results_by_role: dict[str, list[FaceLandmarkResult]] = {}
    shapes_by_role: dict[str, list[tuple[int, ...]]] = {}
    instance_count = 0

    def __init__(self, *args, running_mode: str, **kwargs):
        self.mode = running_mode
        self.role = "roi" if self.instance_count == 0 else "fallback"
        type(self).instance_count += 1

    def process(self, frame, timestamp_ms=None):
        self.shapes_by_role.setdefault(self.role, []).append(frame.shape)
        return self.results_by_role[self.role].pop(0)

    def close(self):
        pass


def _result(found: bool, points=None) -> FaceLandmarkResult:
    return FaceLandmarkResult(
        found=found,
        points=(None if points is None else np.asarray(points, dtype=np.float32)),
        transform=None,
        image_w=0,
        image_h=0,
    )


class DriverRoiFaceMeshDetectorTest(unittest.TestCase):
    def setUp(self):
        _FakeDetector.results_by_role = {}
        _FakeDetector.shapes_by_role = {}
        _FakeDetector.instance_count = 0

    def test_roi_landmarks_are_mapped_back_to_full_frame(self):
        _FakeDetector.results_by_role = {
            "roi": [_result(True, [[0, 0], [64, 100]])],
            "fallback": [],
        }
        detector = DriverRoiFaceMeshDetector(
            roi=(0.18, 0.0, 0.82, 1.0),
            detector_factory=_FakeDetector,
        )

        result = detector.process(np.zeros((100, 100, 3), dtype=np.uint8), 100)

        self.assertTrue(result.found)
        self.assertEqual(result.source, "driver_roi")
        np.testing.assert_array_equal(result.points, [[18, 0], [82, 100]])
        self.assertEqual(_FakeDetector.shapes_by_role["roi"], [(100, 64, 3)])
        self.assertNotIn("fallback", _FakeDetector.shapes_by_role)

    def test_full_frame_fallback_is_used_when_roi_misses(self):
        fallback_points = [[10, 20], [30, 40]]
        _FakeDetector.results_by_role = {
            "roi": [_result(False)],
            "fallback": [_result(True, fallback_points)],
        }
        detector = DriverRoiFaceMeshDetector(
            roi=(0.0, 0.0, 1.0, 1.0),
            detector_factory=_FakeDetector,
        )

        result = detector.process(np.zeros((80, 120, 3), dtype=np.uint8), 100)

        self.assertTrue(result.found)
        self.assertEqual(result.source, "full_frame_fallback")
        np.testing.assert_array_equal(result.points, fallback_points)
        self.assertEqual(_FakeDetector.shapes_by_role["fallback"], [(80, 120, 3)])

    def test_full_frame_fallback_accepts_face_outside_driver_roi(self):
        _FakeDetector.results_by_role = {
            "roi": [_result(False)],
            "fallback": [_result(True, [[4, 20], [20, 40]])],
        }
        detector = DriverRoiFaceMeshDetector(
            roi=(0.32, 0.0, 1.0, 1.0),
            detector_factory=_FakeDetector,
        )

        result = detector.process(np.zeros((80, 120, 3), dtype=np.uint8), 100)

        self.assertTrue(result.found)
        np.testing.assert_array_equal(result.points, [[4, 20], [20, 40]])
        self.assertEqual(result.source, "full_frame_fallback")

    def test_full_frame_fallback_runs_on_every_roi_miss_by_default(self):
        _FakeDetector.results_by_role = {
            "roi": [_result(False), _result(False), _result(False), _result(False)],
            "fallback": [
                _result(False), _result(False), _result(False), _result(False)
            ],
        }
        detector = DriverRoiFaceMeshDetector(detector_factory=_FakeDetector)
        frame = np.zeros((80, 120, 3), dtype=np.uint8)

        for timestamp in (100, 200, 300, 400):
            detector.process(frame, timestamp)

        self.assertEqual(len(_FakeDetector.shapes_by_role["roi"]), 4)
        self.assertEqual(len(_FakeDetector.shapes_by_role["fallback"]), 4)

    def test_invalid_roi_is_rejected(self):
        with self.assertRaises(ValueError):
            DriverRoiFaceMeshDetector(
                roi=(0.8, 0.0, 0.2, 1.0),
                detector_factory=_FakeDetector,
            )


if __name__ == "__main__":
    unittest.main()
