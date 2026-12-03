"""Offline coverage for the player's calibrated map images."""
from datetime import datetime, timedelta, timezone
import cv2
import numpy as np


COVERAGE_EDGE = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))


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
            mask = np.zeros((1024, 1024), np.uint8)
            for stroke in self.strokes.get(region, ()):
                for x,y,r in stroke:
                    cv2.circle(mask,(round(x/8),round(y/8)),max(1,round(r/self.scales[region]/8)),255,-1)
            self.masks[region] = mask
        return self.masks[region]

    def to_data(self):
        return dict(enabled=self.enabled,visible=self.visible,day=self.day,mount_radius=self.mount_radius,strokes=self.strokes)


def color_coverage(image, mask, left, top, right, bottom):
    h,w = image.shape[:2]
    transform = np.float32([[(right-left)/(8*w),0,left/8],[0,(bottom-top)/(8*h),top/8]])
    outline = cv2.warpAffine(mask, transform, (w, h), flags=cv2.WARP_INVERSE_MAP | cv2.INTER_NEAREST)
    covered = outline > 0
    if not covered.any():
        return image
    outer = (cv2.dilate(outline, COVERAGE_EDGE, iterations=2) > 0) & ~covered
    inner = covered & (cv2.erode(outline, COVERAGE_EDGE) == 0)
    result = image.copy()
    result[covered] = image[covered] * .62 + np.array([204, 183, 56]) * .38
    result[outer] = (49, 39, 16)
    result[inner] = (242, 229, 117)
    return result
