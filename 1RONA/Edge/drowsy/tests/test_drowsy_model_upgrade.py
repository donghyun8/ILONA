from __future__ import annotations

import math
import unittest
from unittest.mock import patch

import numpy as np

from src.drowsy.calibration import Sample, apply_calibration, compute_calibration
from src.drowsy.metrics import check_hand_overlap
from src.drowsy.rule_based import RuleBasedDrowsinessDetector
from src.drowsy.utils import load_config


class LatestDrowsyModelTests(unittest.TestCase):
    def setUp(self) -> None:
        self.config = load_config("config/config.yaml")["rule_based"]

    def test_pose_curve_is_clamped_to_calibrated_range(self) -> None:
        config = dict(self.config)
        config.update(
            {
                "ear_pose_intercept": 0.28,
                "ear_pose_pitch_coef": 0.0,
                "ear_pose_pitch2_coef": 1.0,
                "ear_pose_yaw_coef": 0.0,
                "ear_pose_yaw2_coef": 1.0,
                "ear_pose_pitch_min": -5.0,
                "ear_pose_pitch_max": 5.0,
                "ear_pose_yaw_min": -5.0,
                "ear_pose_yaw_max": 5.0,
            }
        )
        detector = RuleBasedDrowsinessDetector(config)

        threshold = detector._ear_threshold_for(100.0, 100.0)

        self.assertLessEqual(threshold, 0.28 * config["ear_closed_ratio"])
        self.assertGreaterEqual(
            threshold, 0.28 * 0.45 * config["ear_closed_ratio"]
        )

    def test_looking_away_requires_duration_then_sets_level2(self) -> None:
        detector = RuleBasedDrowsinessDetector(dict(self.config))
        points = np.zeros((478, 2), dtype=np.float32)
        transform = np.eye(4, dtype=np.float32)

        with patch("src.drowsy.rule_based.mean_ear", return_value=0.3), patch(
            "src.drowsy.rule_based.mouth_aspect_ratio", return_value=0.0
        ), patch(
            "src.drowsy.rule_based.eyebrow_furrow_ratio", return_value=0.5
        ), patch(
            "src.drowsy.rule_based.head_pose_angles", return_value=(0.0, 40.0, 0.0)
        ):
            initial = detector.update(points, transform=transform, now=10.0)
            before = detector.update(points, transform=transform, now=12.4)
            triggered = detector.update(points, transform=transform, now=12.6)

        self.assertFalse(initial.looking_away)
        self.assertFalse(before.looking_away)
        self.assertTrue(triggered.looking_away)
        self.assertIn("looking_away", triggered.reasons)
        self.assertEqual(triggered.escalation_level, 2)

    def test_ridge_calibration_ignores_blink_outliers_and_records_bounds(self) -> None:
        samples: list[Sample] = []
        for index in range(80):
            theta = 2.0 * math.pi * index / 80
            pitch = 18.0 * math.sin(theta)
            yaw = 28.0 * math.cos(theta)
            ear = 0.29 - 0.00008 * pitch * pitch - 0.00004 * yaw * yaw
            if index in {7, 31, 58}:
                ear = 0.06
            samples.append(
                Sample(
                    ear=ear,
                    pitch=pitch,
                    yaw=yaw,
                    eye_sharp_norm=2.0,
                    mouth_sharp_norm=1.5,
                    eye_bgr=(80.0, 100.0, 120.0),
                    mouth_bgr=(70.0, 80.0, 120.0),
                    eye_skin_ratio=0.9,
                    mouth_skin_ratio=0.8,
                )
            )

        calibration = compute_calibration({"circular": samples})

        self.assertIsNotNone(calibration)
        assert calibration is not None
        self.assertIsNotNone(calibration.ear_pose_model)
        applied = apply_calibration(dict(self.config), calibration)
        self.assertAlmostEqual(applied["ear_pose_pitch_min"], -18.0, delta=0.2)
        self.assertAlmostEqual(applied["ear_pose_pitch_max"], 18.0, delta=0.2)
        self.assertAlmostEqual(applied["ear_pose_yaw_min"], -28.0, delta=0.2)
        self.assertAlmostEqual(applied["ear_pose_yaw_max"], 28.0, delta=0.2)

    def test_hand_overlap_extension_is_preserved(self) -> None:
        face = np.array([[10.0, 10.0], [20.0, 20.0]], dtype=np.float32)
        hand = np.array([[15.0, 15.0]], dtype=np.float32)
        self.assertTrue(check_hand_overlap(hand, face, [0, 1], pad_ratio=0.0))

    def test_face_absence_is_sensor_state_not_drowsiness_or_level3(self) -> None:
        detector = RuleBasedDrowsinessDetector(dict(self.config))

        detector.update_face_absent(now=10.0)
        missing = detector.update_face_absent(now=14.0)

        self.assertFalse(missing.face_found)
        self.assertFalse(missing.drowsy)
        self.assertEqual(missing.escalation_level, 0)
        self.assertEqual(missing.drowsy_ratio, 0.0)
        self.assertIn("face_not_detected", missing.reasons)

    def test_first_drowsy_sample_does_not_seed_long_term_ema_at_one(self) -> None:
        detector = RuleBasedDrowsinessDetector(dict(self.config))

        value = detector._escalate(True, now=10.0)

        self.assertEqual(value, 0.0)


if __name__ == "__main__":
    unittest.main()
