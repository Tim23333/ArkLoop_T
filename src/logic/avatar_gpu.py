"""GPU normalized cross-correlation for deployment cards and recorded avatars."""
from __future__ import annotations

from functools import lru_cache
import os
from threading import Lock

import cv2
import numpy as np

from src.logger import logger
from src.runtime_dependencies import ACCELERATION_ENV


# Template and window sums are computed once, independently of the number
# of comparisons. Integer dot products are exact for the 8-bit avatar crops.
_KERNEL = """
__kernel void moments(__global const uchar *image, int stride, int cols, int w, int h,
                      __global float2 *stats)
{
    int pos = get_global_id(0), begin = (pos / cols) * stride + pos % cols;
    uint4 sums = (uint4)(0), squares = (uint4)(0);
    uint tail = 0, tail2 = 0;
    for (int y = 0; y < h; ++y) {
        int a = begin + y * stride, x = 0;
        for (; x + 3 < w; x += 4) {
            uint4 v = convert_uint4(vload4(0, image+a+x));
            sums += v;
            squares += v*v;
        }
        for (; x < w; ++x) {
            uint v = image[a+x];
            tail += v;
            tail2 += v*v;
        }
    }
    uint sum = sums.x+sums.y+sums.z+sums.w+tail;
    uint sum2 = squares.x+squares.y+squares.z+squares.w+tail2;
    // Subtract in integer space to avoid cancellation on nearly flat patches.
    ulong variance = (ulong)(w*h)*sum2 - (ulong)sum*sum;
    stats[pos] = (float2)(sum, variance ? rsqrt((float)variance/(w*h)) : 0.f);
}

__kernel void correlate(
    __global const uchar *image, __global const uchar *templates,
    __global const float2 *patch_stats, __global const float2 *template_stats,
    int stride, int cols, int w, int h, __global float *scores)
{
    int pos = get_global_id(0), t = get_global_id(1);
    int begin = (pos / cols) * stride + pos % cols;
    uint4 acc = (uint4)(0);
    uint tail = 0;
    for (int y = 0; y < h; ++y) {
        int a = begin + y * stride, b = (t * h + y) * w;
        int x = 0;
        for (; x + 3 < w; x += 4)
            acc += convert_uint4(vload4(0, image+a+x)) * convert_uint4(vload4(0, templates+b+x));
        for (; x < w; ++x)
            tail += image[a+x] * templates[b+x];
    }
    float2 p = patch_stats[pos], q = template_stats[t];
    float dot_product = (float)(acc.x + acc.y + acc.z + acc.w + tail);
    float score = (dot_product - p.x * q.x) * p.y * q.y;
    scores[t * get_global_size(0) + pos] = q.y == 0 ? 1.f : clamp(score, -1.f, 1.f);
}
"""


class OpenCLMatcher:
    def __init__(self, cl, device):
        self.cl = cl
        self.lock = Lock()
        self.context = cl.Context([device])
        self.queue = cl.CommandQueue(self.context)
        program = cl.Program(self.context, _KERNEL).build(cache_dir=False)
        self.moments = program.moments
        self.kernel = program.correlate
        self.name = device.name.strip()
        self.failed = False

    def _input(self, data):
        flags = self.cl.mem_flags
        return self.cl.Buffer(self.context, flags.READ_ONLY | flags.COPY_HOST_PTR,
                              hostbuf=np.ascontiguousarray(data))

    def prepare(self, templates):
        pixels = np.asarray(templates, dtype=np.uint8)
        n, h, w = pixels.shape
        if h * w > 65536:
            raise ValueError("Avatar exceeds 32-bit correlation limits")
        means = pixels.mean(axis=(1, 2))
        norms = pixels.std(axis=(1, 2)) * np.sqrt(h * w)
        stats = np.column_stack((means, np.divide(1., norms, out=np.zeros_like(norms), where=norms > 0)))
        return self._input(pixels), self._input(stats.astype(np.float32)), n, h, w

    def best(self, image, batch):
        pixels, stats, count, h, w = batch
        rows, cols = image.shape[0] - h + 1, image.shape[1] - w + 1
        if rows <= 0 or cols <= 0:
            return 0, 0., (0, 0)
        if image.ndim != 2 or image.dtype != np.uint8:
            raise ValueError("Expected an 8-bit grayscale avatar search area")

        source = self._input(image)
        shape = tuple(map(np.int32, (image.shape[1], cols, w, h)))
        windows = self.cl.Buffer(self.context, self.cl.mem_flags.READ_WRITE, rows * cols * 8)
        scores = np.empty((count, rows * cols), dtype=np.float32)
        output = self.cl.Buffer(self.context, self.cl.mem_flags.WRITE_ONLY, scores.nbytes)
        with self.lock:
            self.moments(self.queue, (rows * cols,), None, source, *shape, windows)
            self.kernel(self.queue, (rows * cols, count), None, source, pixels, windows, stats,
                        *shape, output)
            self.cl.enqueue_copy(self.queue, scores, output, is_blocking=True)
        index, pos = divmod(int(scores.argmax()), rows * cols)
        return index, float(scores[index, pos]), (pos % cols, pos // cols)


@lru_cache(maxsize=1)
def _initialize():
    try:
        import pyopencl as cl
        devices = []
        for platform in cl.get_platforms():
            try:
                devices.extend(platform.get_devices(cl.device_type.GPU))
            except cl.Error as exc:
                logger.warning("OpenCL platform unavailable: %s", exc)
        for device in sorted(devices, key=lambda d: d.host_unified_memory):
            try:
                gpu = OpenCLMatcher(cl, device)
                sample = np.arange(64, dtype=np.uint8).reshape(8, 8)
                if gpu.best(sample, gpu.prepare([sample]))[1] < .999:
                    raise RuntimeError("avatar self-test failed")
                logger.info("OpenCL avatar GPU ready: %s", gpu.name)
                return gpu
            except Exception as exc:
                logger.warning("OpenCL device %s failed: %s", device.name, exc)
    except Exception as exc:
        logger.info("OpenCL unavailable: %s", exc)
    return None


def avatar_gpu():
    if os.environ.get(ACCELERATION_ENV) == "cpu":
        return None
    gpu = _initialize()
    return gpu if gpu and not gpu.failed else None


def match_avatar(image, template):
    """Return the best score and top-left position for one deployment card."""
    gpu = avatar_gpu()
    if gpu:
        try:
            _, score, position = gpu.best(image, gpu.prepare([template]))
            return score, position
        except Exception as exc:
            gpu.failed = True
            logger.warning("OpenCL card matching failed, using CPU: %s", exc)
    _, score, _, position = cv2.minMaxLoc(cv2.matchTemplate(image, template, cv2.TM_CCOEFF_NORMED))
    return score, position
