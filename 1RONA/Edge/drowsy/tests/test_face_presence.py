from __future__ import annotations

import unittest

from src.drowsy.face_presence import FacePresenceLatch


class FacePresenceLatchTest(unittest.TestCase):
    def test_single_frame_dropout_does_not_flip_to_missing(self):
        latch = FacePresenceLatch(grace_sec=0.75, reacquire_sec=0.0)

        self.assertTrue(latch.update(True, 10.0))
        self.assertTrue(latch.update(False, 10.2))
        self.assertTrue(latch.update(False, 10.74))

    def test_continuous_dropout_flips_after_grace(self):
        latch = FacePresenceLatch(grace_sec=0.75, reacquire_sec=0.0)

        self.assertTrue(latch.update(True, 10.0))
        self.assertFalse(latch.update(False, 10.76))

    def test_no_face_at_session_start_is_missing_immediately(self):
        latch = FacePresenceLatch(grace_sec=0.75)

        self.assertFalse(latch.update(False, 10.0))

    def test_reacquisition_requires_continuous_detection(self):
        latch = FacePresenceLatch(grace_sec=0.75, reacquire_sec=0.35)

        self.assertFalse(latch.update(True, 10.0))
        self.assertFalse(latch.update(False, 10.1))
        self.assertFalse(latch.update(True, 10.2))
        self.assertFalse(latch.update(True, 10.4))
        self.assertTrue(latch.update(True, 10.56))


if __name__ == "__main__":
    unittest.main()
