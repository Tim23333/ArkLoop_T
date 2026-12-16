"""Offline GPU parity and fallback checks. No game or screen capture."""
import os
import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np

from recorder.action_recognizer import AvatarMatcher
from src.logic.avatar_gpu import avatar_gpu, match_avatar
from src.runtime_dependencies import ACCELERATION_ENV


@patch.dict(os.environ, {ACCELERATION_ENV: "auto"})
class AvatarGpuTests(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(7)
        self.templates = rng.integers(0, 256, size=(3, 60, 60), dtype=np.uint8)
        self.patch = rng.integers(0, 256, size=(120, 120), dtype=np.uint8)
        self.patch[19:79, 43:103] = self.templates[1]
        self.matcher = AvatarMatcher()
        self.matcher._templates = {str(i): [t] for i, t in enumerate(self.templates)}

    def test_no_device_or_cuda_keeps_cpu_recognition(self):
        with patch("recorder.action_recognizer.avatar_gpu", return_value=None), \
             patch.object(self.matcher, "_init_cuda", return_value=False):
            self.assertEqual(self.matcher.prewarm(), 3)
            self.assertFalse(self.matcher._gpu_ready)
            self.assertEqual(self.matcher.match_patch(self.patch)[0], "1")

    def test_unusable_gpu_during_prewarm_does_not_report_gpu(self):
        device = Mock()
        device.prepare.side_effect = RuntimeError("no device memory")
        with patch("recorder.action_recognizer.avatar_gpu", return_value=device), \
             patch.object(self.matcher, "_init_cuda", autospec=True, side_effect=RuntimeError("CUDA unavailable")):
            self.assertEqual(self.matcher.prewarm(), 3)
            self.assertFalse(self.matcher._gpu_ready)
            self.assertEqual(self.matcher.match_patch(self.patch)[0], "1")

    def test_device_loss_retries_same_image_on_cpu_only_once(self):
        device = Mock()
        device.best.side_effect = RuntimeError("lost device")
        with patch("recorder.action_recognizer.avatar_gpu", return_value=device):
            self.matcher.prewarm()
            self.assertTrue(self.matcher._gpu_ready)
            for _ in range(2):
                self.assertEqual(self.matcher.match_patch(self.patch)[0], "1")
            self.assertFalse(self.matcher._gpu_ready)
            device.best.assert_called_once()

    def test_card_fallback_keeps_location_and_cpu_override(self):
        device = Mock(failed=False)
        device.best.side_effect = RuntimeError("lost device")
        with patch("src.logic.avatar_gpu._initialize", return_value=device) as initialize:
            with patch.dict(os.environ, {ACCELERATION_ENV: "cpu"}):
                self.assertEqual(match_avatar(self.patch, self.templates[1])[1], (43, 19))
                initialize.assert_not_called()
            for _ in range(2):
                self.assertEqual(match_avatar(self.patch, self.templates[1])[1], (43, 19))
            device.best.assert_called_once()

    def test_opencl_matches_cpu_on_real_gpu_when_present(self):
        gpu = avatar_gpu()
        if gpu is None:
            self.skipTest("no OpenCL GPU")
        self.matcher.prewarm()
        self.assertIs(self.matcher._opencl, gpu)
        for size in (48, 51, 54, 55, 60):
            templ = cv2.resize(self.templates[1], (size, size))
            for image in (self.patch, self.patch[:, ::-1], np.zeros_like(self.patch)):
                _, expected, _, pos = cv2.minMaxLoc(cv2.matchTemplate(image, templ, cv2.TM_CCOEFF_NORMED))
                _, value, actual = gpu.best(image, gpu.prepare([templ]))
                self.assertEqual(actual, pos)
                self.assertAlmostEqual(value, expected, delta=1e-5)
        name, score = self.matcher.match_patch(self.patch)
        self.assertEqual(name, "1")
        self.assertAlmostEqual(score, 1., delta=1e-5)
