"""Locate a minimap inside a reference captured from the game's map screen."""

from dataclasses import dataclass
from math import atan2, ceil, degrees, hypot
import cv2
import numpy as np


@dataclass(frozen=True)
class MapFix:
    x: float
    y: float
    inliers: int


class ScreenLocator:
    def __init__(self, reference):
        self.height, self.width = reference.shape[:2]
        self.ratio = min(1., 1600 / max(reference.shape[:2]))
        gray = cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY)
        gray = cv2.resize(gray, None, fx=self.ratio, fy=self.ratio, interpolation=cv2.INTER_AREA)
        self.features = cv2.SIFT_create(contrastThreshold=.018)
        keys, self.descriptors = self.features.detectAndCompute(gray, None)
        if len(keys) < 12:
            raise ValueError('参考地图缺少可识别的地形细节')
        self.points = np.float32([key.pt for key in keys]) / self.ratio
        self.matcher = cv2.FlannBasedMatcher(dict(algorithm=1, trees=4), dict(checks=64))
        self.matcher.add([self.descriptors])
        self.matcher.train()

    def locate(self, minimap, previous=None):
        gray = cv2.cvtColor(minimap, cv2.COLOR_BGR2GRAY)
        h, w = gray.shape
        mask = np.zeros((h, w), np.uint8)
        center = (w // 2, h // 2)
        cv2.circle(mask, center, int(min(h, w) * .46), 255, -1)
        cv2.circle(mask, center, max(4, int(min(h, w) * .08)), 0, -1)
        keys, desc = self.features.detectAndCompute(gray, mask)
        if desc is None or len(keys) < 6:
            return None
        if previous is not None:
            nearby = np.linalg.norm(self.points - (previous.x, previous.y), axis=1) < max(w, h) * 2
            if np.count_nonzero(nearby) >= 8:
                matches = cv2.BFMatcher().knnMatch(desc, self.descriptors[nearby], k=2)
                fix = self._fit(keys, matches, self.points[nearby], center)
                if fix is not None:
                    return fix
        return self._fit(keys, self.matcher.knnMatch(desc, k=2), self.points, center)

    def _fit(self, keys, matches, points, center):
        good = [a for a, b in matches if a.distance < .75 * b.distance]
        if len(good) < 6:
            return None
        src = np.float32([keys[m.queryIdx].pt for m in good])
        dst = points[[m.trainIdx for m in good]]
        matrix, votes = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=4 / self.ratio)
        if matrix is None or votes.sum() < max(6, .5 * len(good)):
            return None
        hull = cv2.convexHull(src[votes.ravel().astype(bool)])
        if cv2.contourArea(hull) < .06 * center[0] * center[1]:
            return None
        x, y = matrix @ (*center, 1.)
        if 0 <= x < self.width and 0 <= y < self.height:
            return MapFix(float(x), float(y), int(votes.sum()))
        return None


@dataclass(frozen=True)
class TerrainMatch:
    score: float
    region: str
    x: int
    y: int
    scale: int

    @property
    def position(self):
        return self.region, self.x * 8, self.y * 8


class TerrainTracker:
    HOLD_SECONDS = 2.0
    NEARBY_RECOVERY_SECONDS = 8.0
    SEARCH_RESULT_SECONDS = 8.0
    GLOBAL_SCALES = (51, 53, 55)
    EXTRA_SCALES = (47, 49, 57, 59)
    HUD_MARGIN = np.ones((3, 3), np.uint8)

    def __init__(self, maps):
        self.maps = {}
        for region, image in maps.items():
            # Exclude the dark outlines of printed place names before downsampling.
            dark = (image.max(axis=2) < 48).astype(np.uint8)
            dark = cv2.dilate(dark, np.ones((7, 7), np.uint8))
            # Keep the padding out even after image compression changes its RGB values.
            outside = (cv2.inRange(image, (30, 36, 32), (36, 42, 38)) > 0).astype(np.float32)
            outside = cv2.resize(outside, (1024, 1024), interpolation=cv2.INTER_AREA)
            valid = (cv2.resize(dark, (1024, 1024), interpolation=cv2.INTER_AREA) == 0).astype(np.float32)
            resized = cv2.resize(image, (1024, 1024), interpolation=cv2.INTER_AREA)
            features = self.terrain_channels(resized)
            self.maps[region] = (*(layer for feature in features for layer in (feature * valid, feature**2 * valid)),
                                 valid, outside)
        self.reset()

    def reset(self):
        self.last = None
        self.last_at = float('-inf')
        self.candidate = None

    @staticmethod
    def terrain_channels(image):
        blue = image[:, :, 0].astype(np.float32)
        green = image[:, :, 1].astype(np.float32)
        return blue, (blue - green) / (blue + green + 5) * 255

    @staticmethod
    def minimap(frame):
        h, w = frame.shape[:2]
        unit = min(w / 2560, h / 1440)
        x, y, radius = (round(value * unit) for value in (193, 165, 123))
        if radius < 10:
            return None
        return frame[y-radius:y+radius, x-radius:x+radius]

    @classmethod
    def terrain_mask(cls, template):
        size = template.shape[0]
        half = size // 2
        mask = np.zeros((size, size), np.float32)
        cv2.circle(mask, (half, half), int(size * .465), 1, -1)
        cv2.circle(mask, (half, half), int(size * .12), 0, -1)
        hsv = cv2.cvtColor(template, cv2.COLOR_BGR2HSV)
        hud = cv2.inRange(hsv, (10, 90, 186), (38, 255, 255))
        hud |= cv2.inRange(hsv, (0, 0, 220), (180, 68, 255))
        mask[cv2.dilate(hud, cls.HUD_MARGIN) != 0] = 0
        return mask

    def search(self, crop, region, scales, *, previous=None, radius=0, minimum=.69, margin=.055):
        layers = self.maps[region]
        left = top = 0
        if previous is not None:
            x, y = previous.x, previous.y
            extent = radius + max(scales) // 2
            left, top = max(0, x - extent), max(0, y - extent)
            layers = tuple(np.ascontiguousarray(a[top:y+extent+1, left:x+extent+1]) for a in layers)
        blue, blue2, chroma, chroma2, valid, outside = layers
        best = None
        for size in scales:
            if min(valid.shape) < size:
                continue
            half = size // 2
            template = cv2.resize(crop, (size, size), interpolation=cv2.INTER_AREA)
            mask = self.terrain_mask(template)
            candidate_pixels = mask.sum()
            if candidate_pixels < size * size * .33:
                continue

            def corr(a,b):
                return cv2.matchTemplate(a,b,cv2.TM_CCORR)
            count = np.maximum(corr(valid,mask),1)
            centers = outside[half:half + count.shape[0], half:half + count.shape[1]]
            usable = ((count >= candidate_pixels * .65) & (centers < .5)
                      & (corr(outside, mask) <= candidate_pixels * .06))
            score = 0
            for ref, ref2, sample in zip((blue, chroma), (blue2, chroma2), self.terrain_channels(template)):
                a, b = corr(ref, mask), corr(valid, sample * mask)
                va = np.maximum(corr(ref2, mask) - a*a/count, 0)
                vb = np.maximum(corr(valid, sample**2 * mask) - b*b/count, 0)
                usable &= (va/count >= 2) & (vb/count >= 2)
                score = score + (corr(ref, sample * mask) - a*b/count) / np.sqrt(np.maximum(va*vb, 1))
            score = score * .5
            score[~usable] = -1
            if previous is not None:
                yy, xx = np.ogrid[:score.shape[0], :score.shape[1]]
                score[(xx + left + half - x)**2 + (yy + top + half - y)**2 > radius**2] = -1
            _, peak, _, (px,py) = cv2.minMaxLoc(score)
            cv2.circle(score,(px,py),8,-1,-1)
            if peak > minimum and peak - score.max() > margin and (best is None or peak > best.score):
                best = TerrainMatch(peak, region, px + half + left, py + half + top, size)
        return best

    def accept(self, hit, now):
        self.last, self.last_at = hit, now
        self.candidate = None
        return hit.position

    def track(self, crop, now):
        age = now - self.last_at
        if self.last is None or age > self.NEARBY_RECOVERY_SECONDS:
            return None
        anchor = self.last
        recovering = age > self.HOLD_SECONDS
        radius = min(96 if recovering else 64, 7 + ceil(34 * age))
        hit = self.search(crop, anchor.region, (anchor.scale, anchor.scale - 2, anchor.scale + 2),
                          previous=anchor, radius=radius, minimum=.70 if recovering else .65,
                          margin=.05 if recovering else .025)
        return self.accept(hit, now) if hit else None

    def find(self, crop):
        for scales in (self.GLOBAL_SCALES, self.EXTRA_SCALES):
            hits = [hit for region in self.maps if (hit := self.search(crop, region, scales))]
            hits.sort(key=lambda hit: hit.score, reverse=True)
            if hits and (len(hits) == 1 or hits[0].score - hits[1].score > .06):
                return hits[0]
        return None

    def confirm(self, proposal, crop, sampled, now):
        # A full-map search can take longer than the local tracking hold.
        # Re-match its proposal against the current crop before accepting it.
        if proposal is None or now - sampled > self.SEARCH_RESULT_SECONDS:
            return None
        hit = self.search(crop, proposal.region, (proposal.scale,), previous=proposal,
                          radius=min(96, 7 + ceil(34 * (now - sampled))), minimum=.69, margin=.04)
        if hit is None:
            self.candidate = None
            return None
        previous = self.candidate
        self.candidate = hit, now
        if previous:
            old, stamp = previous
            if (old.region == hit.region and now - stamp <= self.HOLD_SECONDS
                    and hypot(old.x - hit.x, old.y - hit.y) <= 7 + 34 * (now - stamp)):
                return self.accept(hit, now)
        return None

def minimap_heading(crop):
    """Estimate clockwise heading from the sharp tip of the gold player icon."""
    height, width = crop.shape[:2]
    radius = max(6, round(min(height, width) * .08))
    x, y = width // 2, height // 2
    center = cv2.resize(crop[y-radius:y+radius, x-radius:x+radius], (40, 40))
    gold = cv2.inRange(cv2.cvtColor(center, cv2.COLOR_BGR2HSV), (8, 20, 164), (49, 255, 255))
    contours, _ = cv2.findContours(gold, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in sorted(contours, key=cv2.contourArea, reverse=True):
        if not 45 <= cv2.contourArea(contour) <= 330:
            continue
        vertices = cv2.approxPolyDP(cv2.convexHull(contour), 2.0, True).reshape(-1, 2).astype(float)
        if len(vertices) not in (3, 4, 5):
            continue
        centroid = vertices.mean(axis=0)
        if np.linalg.norm(centroid - (20, 20)) > 7:
            continue
        before = np.roll(vertices, 1, axis=0) - vertices
        after = np.roll(vertices, -1, axis=0) - vertices
        corners = np.sum(before * after, axis=1) / (np.linalg.norm(before, axis=1) * np.linalg.norm(after, axis=1))
        best, second = np.argsort(corners)[-2:][::-1]
        if corners[best] > .32 and corners[best] - corners[second] > .12:
            dx, dy = vertices[best] - centroid
            return degrees(atan2(dx, -dy)) % 360
    return None
