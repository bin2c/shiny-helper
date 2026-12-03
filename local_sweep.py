"""Offline coverage for the player's calibrated map images."""
from datetime import datetime, timedelta, timezone
import cv2
import numpy as np

from mapdesk_routes import MAP_SIZE


COVERAGE_EDGE = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
COVERAGE_SIZE = 2048
COVERAGE_TINT_BGR = np.array((223, 230, 79), dtype=np.float32)
COVERAGE_OUTLINE_BGR = np.array((45, 37, 15), dtype=np.float32)


class LocalSweep:
    def __init__(self, saved, scales):
        self.scales = scales
        self.enabled = saved.get("enabled", False)
        self.visible = saved.get("visible", False)
        self.mount_radius = saved.get("mount_radius", 55)
        self.strokes = saved.get("strokes", {})
        self.day = saved.get("day")
        self.masks = {}
        self.version = 0
        self._last_region = None
        self._last_scan_mono = float("-inf")

    def ensure_fresh_day(self):
        day = (datetime.now(timezone(timedelta(hours=8))) - timedelta(hours=4)).date().isoformat()
        if self.day == day:
            return False
        self.day = day
        self.strokes.clear()
        self.masks.clear()
        self.version += 1
        return True

    def set_enabled(self, enabled):
        self.enabled = enabled
        if enabled:
            self.visible = True

    def set_visible(self, visible):
        self.visible = visible

    def record(self, region, x, y, *, mono, scan_triggered, radius_m):
        if not self.enabled or (region == self._last_region and not scan_triggered and mono - self._last_scan_mono < 10):
            return False
        self._last_region, self._last_scan_mono = region, mono
        self.strokes.setdefault(region, []).append([[x, y, radius_m]])
        self.masks.pop(region, None)
        self.version += 1
        return True

    def clear(self, region):
        self.strokes.pop(region, None)
        self.masks.pop(region, None)
        self.version += 1

    def mask(self, region):
        if region not in self.masks:
            mask = np.zeros((COVERAGE_SIZE, COVERAGE_SIZE), np.uint8)
            units = COVERAGE_SIZE / MAP_SIZE * 16
            for stroke in self.strokes.get(region, ()):
                for x, y, radius in stroke:
                    center = round(x * units), round(y * units)
                    cv2.circle(mask, center, max(1, round(radius / self.scales[region] * units)),
                               255, -1, cv2.LINE_AA, shift=4)
            self.masks[region] = mask
        return self.masks[region]

    def to_data(self):
        return dict(enabled=self.enabled,visible=self.visible,day=self.day,mount_radius=self.mount_radius,strokes=self.strokes)


def color_coverage(image, mask, left, top, right, bottom):
    h, w = image.shape[:2]
    ratio = mask.shape[0] / MAP_SIZE
    transform = np.float32([[(right - left) * ratio / w, 0, left * ratio],
                            [0, (bottom - top) * ratio / h, top * ratio]])
    fill = cv2.warpAffine(mask, transform, (w, h), flags=cv2.WARP_INVERSE_MAP | cv2.INTER_LINEAR)
    covered = fill > 0
    if not covered.any():
        return image
    boundary = cv2.subtract(fill, cv2.erode(fill, COVERAGE_EDGE))
    halo = cv2.subtract(cv2.dilate(fill, COVERAGE_EDGE), fill)
    edge = halo > 0
    opacity = np.maximum(fill[covered] * (.40 / 255), boundary[covered] * (.96 / 255))[:, None]
    result = image.copy()
    shade = halo[edge, None] * (.77 / 255)
    result[edge] = image[edge] * (1 - shade) + COVERAGE_OUTLINE_BGR * shade
    result[covered] = result[covered] * (1 - opacity) + COVERAGE_TINT_BGR * opacity
    return result
