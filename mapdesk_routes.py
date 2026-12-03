"""Map-space route files and registration of annotated screenshots."""

import base64
import csv
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
import math
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from uuid import uuid4

import cv2
import numpy as np
from PIL import Image, PngImagePlugin


REGIONS = {"xysg": "新芽山谷", "fls": "弗利斯城邦", "xll": "夏露露村"}
MAP_SIZE = 8192
HD_SIZE = 4096
PALETTE = ("#FF5A5F", "#F2C46D", "#38D9F5", "#AD8BFF", "#7CFC8A", "#FFFFFF")
# Flat colors used by the two supplied sweep atlases, with variants from the map editor.
COLOR_FAMILIES = (("#FF615C", "#FF5A5F", "#FF0000"), ("#FFC747", "#F2C46D", "#F2BA02"),
                  ("#A38DFF", "#9F89FA"), ("#38D9F5", "#7DDFD7", "#A9E9E4"))
ROUTE_PNG_KEY = "Shiny helper routes"
REFERENCE_TRACES = Path(__file__).resolve().with_name("route_references.json")
REDRAW_REVISION = 4
GAP_ERROR = "有同色线段的走向无法确认。请用带清晰箭头的原图或导入有序坐标。"


class RouteGapError(ValueError):
    pass


def atomic_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tmp.replace(path)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def local_map_image(directory, region):
    compressed = directory / f"{region}.webp"
    return compressed if compressed.is_file() else directory / f"{region}.png"


def make_route(points, color, route_id=None):
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError("路线颜色必须是 #RRGGBB。")
    if not 2 <= len(points) <= 20000:
        raise ValueError("一条路线须有 2–20000 个坐标。")
    coords = []
    for x, y in points:
        x, y = float(x), float(y)
        if not (0 <= x < MAP_SIZE and 0 <= y < MAP_SIZE):
            raise ValueError(f"坐标超出地图：{x:g}, {y:g}")
        coords.append([round(x, 1), round(y, 1)])
    return {"id": route_id or uuid4().hex, "color": color.upper(), "points": coords}


def route_collections(data):
    routes = {key: [make_route(line["points"], line["color"], line.get("id")) for line in lines]
              for key, lines in data["drawings"].items() if key in REGIONS}
    overlays = data.get("overlays", {})
    if not isinstance(overlays, dict):
        raise ValueError("图片路线数据格式无效。")
    return routes, {key: value for key, value in overlays.items() if key in REGIONS}


def coordinate_import(path, region):
    if path.suffix.lower() == ".json":
        data = read_json(path)
        if isinstance(data, dict) and "drawings" in data:
            return route_collections(data)
        points = data["points"] if isinstance(data, dict) else data
    else:
        raw = path.read_text(encoding="utf-8-sig")
        if raw.splitlines() and raw.splitlines()[0].strip() == "time,region,x,y":
            collection = {}
            segment = []
            last_region, last_time = None, None
            for record in csv.DictReader(raw.splitlines()):
                key = record["region"]
                if key not in REGIONS:
                    raise ValueError(f"坐标记录中的区域无效：{key}")
                current = datetime.fromisoformat(record["time"])
                if key != last_region or (last_time is not None and (current - last_time).total_seconds() > 5):
                    if len(segment) >= 2:
                        collection.setdefault(last_region, []).append(make_route(segment, PALETTE[0]))
                    segment = []
                segment.append((record["x"], record["y"]))
                last_region, last_time = key, current
            if len(segment) >= 2:
                collection.setdefault(last_region, []).append(make_route(segment, PALETTE[0]))
            if not collection:
                raise ValueError("这份轨迹没有至少两个连续的坐标。")
            return collection, {}
        points = []
        for line in raw.splitlines():
            line = line.strip()
            if not line or line.lower().replace(" ", "") in {"x,y", "x;y", "x\ty"}:
                continue
            points.append(re.split(r"[,;\s]+", line))
    return {region: [make_route(points, PALETTE[0])]}, {}


def merge_by_id(target, source):
    added = 0
    for region, items in source.items():
        existing = target.setdefault(region, [])
        known = {item["id"]: index for index, item in enumerate(existing)}
        for item in items:
            key = item["id"]
            if key not in known:
                known[key] = len(existing)
                existing.append(item)
                added += 1
            else:
                index = known[key]
                old = existing[index].get("redraw_revision", 0)
                new = item.get("redraw_revision", 0)
                if type(old) is int and type(new) is int and new > old:
                    existing[index] = item
                    added += 1
    return added


def overlay_image(layer):
    raw = base64.b64decode(layer["png"], validate=True)
    with Image.open(BytesIO(raw), formats=("PNG",)) as image:
        return image.convert("RGBA")


def overlay_tracks(layer):
    tracks = layer.get("tracks", [])
    if not isinstance(tracks, list):
        raise ValueError("路线图中的行驶路径格式无效。")
    return [make_route(track["points"], track["color"], track["id"]) for track in tracks]


def encode_layer(layer):
    ok, png = cv2.imencode(".png", layer)
    if not ok:
        raise ValueError("无法保存对齐后的路线。")
    return base64.b64encode(png.tobytes()).decode("ascii")


def save_route_png(path, image, region, routes, overlays):
    payload = json.dumps({"version": 1, "region": region, "drawings": routes, "overlays": overlays},
                         ensure_ascii=False, separators=(",", ":"))
    if len(payload.encode("utf-8")) > PngImagePlugin.MAX_TEXT_MEMORY:
        raise ValueError("这张地图的路线数据过大，请用 JSON 导出。")
    info = PngImagePlugin.PngInfo()
    info.add_itxt(ROUTE_PNG_KEY, payload)
    with NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as stream:
        temp = Path(stream.name)
    try:
        image.convert("RGB").save(temp, format="PNG", pnginfo=info)
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def read_route_png(path):
    with path.open("rb") as stream:
        if stream.read(8) != b"\x89PNG\r\n\x1a\n":
            return None
        stream.seek(0)
        with Image.open(stream, formats=("PNG",)) as image:
            metadata = image.info.get(ROUTE_PNG_KEY)
    if metadata is None:
        return None
    try:
        payload = json.loads(metadata)
        region, routes, overlays = payload["region"], payload["drawings"], payload["overlays"]
        if payload["version"] != 1 or region not in REGIONS or not all(isinstance(x, list) for x in (routes, overlays)):
            raise ValueError
        if not all(isinstance(item["id"], str) and item["id"] for item in (*routes, *overlays)):
            raise ValueError
        routes = [make_route(line["points"], line["color"], line["id"]) for line in routes]
        for layer in overlays:
            if not (isinstance(layer["name"], str) and isinstance(layer["traced"], bool)):
                raise ValueError
            overlay_image(layer).close()
            overlay_tracks(layer)
    except (ValueError, TypeError, KeyError, OSError, Image.DecompressionBombError) as error:
        raise ValueError("这张 PNG 的内置路线数据损坏或版本不兼容。") from error
    return region, routes, overlays


def image_bgr(path):
    with Image.open(path) as image:
        full_size = max(image.size) <= 1800
    mode = cv2.IMREAD_COLOR if full_size else cv2.IMREAD_REDUCED_COLOR_2
    raw = cv2.imdecode(np.fromfile(path, np.uint8), mode)
    if raw is None:
        raise ValueError("无法读取路线图片。")
    span = max(raw.shape[:2])
    if span < 1050:
        raw = cv2.resize(raw, None, fx=1050 / span, fy=1050 / span, interpolation=cv2.INTER_CUBIC)
    elif span > 1800:
        raw = cv2.resize(raw, None, fx=1800 / span, fy=1800 / span, interpolation=cv2.INTER_AREA)
    return raw


def register_image(source, maps):
    sift = cv2.SIFT_create(nfeatures=7500, contrastThreshold=.014)
    query, descriptors = sift.detectAndCompute(cv2.cvtColor(source, cv2.COLOR_BGR2GRAY), None)
    if descriptors is None:
        raise ValueError("图片没有足够的地形特征。")
    best = None
    for region, image in maps.items():
        reference, features = sift.detectAndCompute(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), None)
        if features is None or len(features) < 2:
            continue
        matches = [pair[0] for pair in cv2.BFMatcher().knnMatch(descriptors, features, k=2)
                   if len(pair) == 2 and pair[0].distance < .72 * pair[1].distance]
        if len(matches) < 15:
            continue
        src = np.float32([query[match.queryIdx].pt for match in matches])
        dst = np.float32([reference[match.trainIdx].pt for match in matches])
        matrix, inliers = cv2.estimateAffinePartial2D(src, dst, ransacReprojThreshold=2.2, maxIters=3500)
        if matrix is None:
            continue
        good = inliers.ravel().astype(bool)
        area = cv2.contourArea(cv2.convexHull(dst[good])) if int(good.sum()) >= 3 else 0
        score = int(good.sum())
        if score >= 20 and score >= len(matches) * .22 and area > 700 and (best is None or score > best[0]):
            best = score, region, matrix
    if best is None:
        raise ValueError("无法把这张图可靠地对齐到地图。请使用带原始地形底图的截图，或导入地图坐标。")
    return best


def color_band(image, color, tolerance):
    center = np.array(tuple(reversed(bytes.fromhex(color[1:]))), dtype=np.int16)
    low = np.maximum(0, center - tolerance).astype(np.uint8)
    high = np.minimum(255, center + tolerance).astype(np.uint8)
    return cv2.inRange(image, low, high)


def paint_shapes(layer, mask, projection, color, smoothing=.55):
    contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    polygons = []
    for contour in contours:
        if cv2.contourArea(contour) < 2:
            continue
        shape = cv2.approxPolyDP(contour, smoothing, True).astype(np.float32)
        projected = cv2.transform(shape, projection)
        polygons.append(np.rint(projected * 16).astype(np.int32))
    if polygons:
        bgr = tuple(reversed(bytes.fromhex(color[1:])))
        cv2.fillPoly(layer, polygons, (*bgr, 255), cv2.LINE_AA, shift=4)


def thinning_tables():
    tables = []
    for step in (0, 1):
        table = np.zeros(256, np.uint8)
        for code in range(256):
            n = [(code >> bit) & 1 for bit in range(8)]
            transitions = sum(a == 0 and b == 1 for a, b in zip(n, n[1:] + n[:1]))
            if not 2 <= sum(n) <= 6 or transitions != 1:
                continue
            if step == 0:
                table[code] = not (n[0] * n[2] * n[4] or n[2] * n[4] * n[6])
            else:
                table[code] = not (n[0] * n[2] * n[6] or n[0] * n[4] * n[6])
        tables.append(table)
    return tables


THINNING_TABLES = thinning_tables()
RING_BITS = np.array([[128, 1, 2], [64, 0, 4], [32, 16, 8]], np.uint8)


def stroke_endpoints(strokes):
    line = (strokes != 0).astype(np.uint8)
    while True:
        removed = False
        for table in THINNING_TABLES:
            neighbors = cv2.filter2D(line, -1, RING_BITS, borderType=cv2.BORDER_CONSTANT)
            trim = line & table[neighbors]
            line -= trim
            removed |= bool(trim.any())
        if not removed:
            break

    _, labels, stats, _ = cv2.connectedComponentsWithStats(strokes)
    neighbors = cv2.boxFilter(line, -1, (3, 3), normalize=False, borderType=cv2.BORDER_CONSTANT)
    points = []
    for y, x in np.argwhere((line != 0) & (neighbors <= 2)):
        label = labels[y, x]
        if stats[label, cv2.CC_STAT_AREA] < 35:
            continue
        top, left = max(0, y - 11), max(0, x - 11)
        local = (line[top:y + 12, left:x + 12] != 0) & (labels[top:y + 12, left:x + 12] == label)
        ys, xs = np.where(local)
        end = np.array([x, y], dtype=np.float64)
        outward = end - (xs.mean() + left, ys.mean() + top)
        length = np.linalg.norm(outward)
        points.append((end, outward / length if length >= 2 else None, int(label)))
    return points


def bridge_endpoints(strokes, max_gap, thickness):
    ends = stroke_endpoints(strokes)
    candidates = []
    for vi, (start, outward, source) in enumerate(ends):
        for wi in range(vi + 1, len(ends)):
            finish, incoming, target = ends[wi]
            delta = finish - start
            distance = np.linalg.norm(delta)
            if source == target or not 0 < distance <= max_gap:
                continue
            alignment = [float(direction @ (delta / distance) * sign)
                         for direction, sign in ((outward, 1), (incoming, -1)) if direction is not None]
            if not alignment or min(alignment) < .37:
                continue
            joint = None
            if outward is not None and incoming is not None and min(alignment) < .90:
                rays = np.column_stack((outward, -incoming))
                if abs(np.linalg.det(rays)) > .18:
                    a, b = np.linalg.solve(rays, delta)
                    if min(a, b) >= 0 and a + b <= max_gap * 1.2:
                        joint = start + a * outward
            if joint is None and min(alignment) < .65:
                continue
            score = distance / (.45 + min(alignment))
            candidates.append((score, vi, wi, joint))

    used = set()
    for _, vi, wi, joint in sorted(candidates, key=lambda candidate: candidate[0]):
        if vi in used or wi in used:
            continue
        points = [ends[vi][0], ends[wi][0]] if joint is None else [ends[vi][0], joint, ends[wi][0]]
        cv2.polylines(strokes, [np.rint(points).astype(np.int32)], False, 255, thickness)
        used.update((vi, wi))


def complete_strokes(strokes, max_gap, thickness, *, min_area):
    if not strokes.any():
        return strokes
    bridge_endpoints(strokes, max_gap, thickness)
    _, labels, stats, _ = cv2.connectedComponentsWithStats(strokes)
    keep = stats[:, cv2.CC_STAT_AREA] >= min_area
    keep[0] = False
    if np.count_nonzero(keep) > 1:
        raise RouteGapError(GAP_ERROR)
    return keep[labels].astype(np.uint8) * 255


def trace_colors(source, matrix, base, *, require_continuity=True):
    """Redraw atlas paths and their pale direction arrows from detected geometry."""
    aligned = cv2.warpAffine(source, matrix, base.shape[1::-1])
    difference = cv2.absdiff(base, aligned).max(axis=2)
    route_mask = np.zeros(base.shape[:2], np.uint8)
    projection = np.array([[HD_SIZE / base.shape[1], 0, 0], [0, HD_SIZE / base.shape[0], 0]])
    layer = np.zeros((HD_SIZE, HD_SIZE, 4), np.uint8)
    narrow = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    colors = []
    for variants in COLOR_FAMILIES:
        pixels = np.zeros(source.shape[:2], np.uint8)
        for color in variants:
            pixels |= color_band(source, color, 17)
        pixels = cv2.warpAffine(pixels, matrix, base.shape[1::-1], flags=cv2.INTER_NEAREST)
        pixels[difference < 22] = 0
        pixels = cv2.morphologyEx(pixels, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
        pixels[:4] = pixels[-4:] = 0
        pixels[:, :4] = pixels[:, -4:] = 0
        count, labels, stats, _ = cv2.connectedComponentsWithStats(pixels)
        keep = np.zeros(count, dtype=bool)
        for index, (_, _, width, height, area) in enumerate(stats[1:], 1):
            keep[index] = area >= 26 and max(width, height) >= 12 and area / max(width, height) < 27
        strokes = keep[labels].astype(np.uint8) * 255
        cores = cv2.erode(strokes, narrow)
        shafts = cv2.HoughLinesP(cores, 1, np.pi / 180, 15, minLineLength=19, maxLineGap=35)
        if shafts is not None:
            for x1, y1, x2, y2 in shafts[:, 0, :]:
                length = max(2, round(math.hypot(x2 - x1, y2 - y1)))
                xs = np.linspace(x1, x2, length).round().astype(np.int32)
                ys = np.linspace(y1, y2, length).round().astype(np.int32)
                if (keep[labels[ys, xs]]).mean() >= .5:
                    cv2.line(strokes, (x1, y1), (x2, y2), 255, 3)
        if require_continuity:
            strokes = complete_strokes(strokes, 52, 5, min_area=48)
        route_mask |= strokes
        colors.append((variants[0], strokes))
    if np.count_nonzero(route_mask) < 260:
        return None
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (5, 5))
    paint_shapes(layer, cv2.dilate(route_mask, kernel), projection, "#152227", smoothing=1.25)
    for color, strokes in colors:
        paint_shapes(layer, strokes, projection, color, smoothing=1.1)
    pale = cv2.inRange(aligned, (219, 219, 219), (255, 255, 255))
    pale[(cv2.dilate(route_mask, kernel) == 0) | (difference < 35)] = 0
    count, labels, stats, _ = cv2.connectedComponentsWithStats(pale)
    keep = np.zeros(count, dtype=bool)
    for index, (_, _, width, height, area) in enumerate(stats[1:], 1):
        keep[index] = 4 <= area <= 170 and min(width, height) >= 2 and max(width, height) <= 18
    paint_shapes(layer, keep[labels].astype(np.uint8) * 255, projection, "#F8FAF7")
    return layer


def arrow_strokes(pixels, min_span, min_area, *, allow_crossings=False, elongation=2.1):
    count, labels, stats, _ = cv2.connectedComponentsWithStats(pixels)
    keep = np.zeros(count, dtype=bool)
    for index, (x, y, width, height, area) in enumerate(stats[1:], 1):
        span = max(width, height)
        if span < min_span or area < min_area or area / span > 12:
            continue
        if allow_crossings and span >= 2 * min_span and area / (width * height) < .15:
            keep[index] = True
            continue
        ys, xs = np.where(labels[y:y + height, x:x + width] == index)
        minor, major = np.linalg.eigvalsh(np.cov((xs, ys)))
        keep[index] = major >= elongation**2 * max(minor, 1)
    return keep[labels].astype(np.uint8) * 255


def blurred_arrows(source, matrix, base):
    """Recover high-contrast strokes whose colors shifted during resampling or JPEG compression."""
    background = cv2.warpAffine(base, matrix, source.shape[1::-1],
                                flags=cv2.WARP_INVERSE_MAP | cv2.INTER_LINEAR)
    b, g, r = cv2.split(source.astype(np.int16))
    bg_b, bg_g, bg_r = cv2.split(background.astype(np.int16))
    value = cv2.cvtColor(source, cv2.COLOR_BGR2GRAY).astype(np.int16)
    base_value = cv2.cvtColor(background, cv2.COLOR_BGR2GRAY).astype(np.int16)
    glow = value - cv2.morphologyEx(value, cv2.MORPH_OPEN, np.ones((11, 11), np.uint8))
    red = (r - g > 65) & ((r - g) - (bg_r - bg_g) > 80) & (r > 115)
    yellow = (g - b > 55) & (r - b > 30) & ((g - b) - (bg_g - bg_b) > 40) & (g > 108)
    aqua = (g > 145) & (g - r > 6) & (b - r > 4) & (g - b < 45) & (glow > 44) & (value - base_value > 56)
    kernel = np.ones((5, 5), np.uint8)
    for color, candidates, elongation in (("#FF0000", red, 2.35), ("#F2BA02", yellow, 2.3),
                                           ("#A9E9E4", aqua, 4)):
        mask = candidates.astype(np.uint8) * 255
        mask[:5] = mask[-5:] = 0
        mask[:, :5] = mask[:, -5:] = 0
        joined = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        yellow_ink = color == "#F2BA02"
        strokes = arrow_strokes(joined, 28 if yellow_ink else 21, 29,
                                allow_crossings=yellow_ink, elongation=elongation)
        if yellow_ink:
            # At a crossing, line detection still finds each shaft when it shares a component with the other.
            shafts = cv2.HoughLinesP(mask, 1, np.pi / 180, 27, minLineLength=39, maxLineGap=11)
            if shafts is not None:
                for x1, y1, x2, y2 in shafts[:, 0, :]:
                    cv2.line(strokes, (x1, y1), (x2, y2), 255, 2)
        if strokes.any():
            bridge_endpoints(strokes, 15, 3)
        yield color, strokes


def trace_screenshot(source, matrix, base):
    """Redraw a cropped map's strokes in map space."""
    projection = np.diag([HD_SIZE / base.shape[1], HD_SIZE / base.shape[0]]) @ matrix
    layer = np.zeros((HD_SIZE, HD_SIZE, 4), np.uint8)
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
    exact = []
    for variants in COLOR_FAMILIES:
        bands = [(color, color_band(source, color, 2)) for color in variants]
        color = max(bands, key=lambda band: np.count_nonzero(band[1]))[0]
        pixels = np.bitwise_or.reduce([band for _, band in bands], axis=0)
        pixels = cv2.morphologyEx(pixels, cv2.MORPH_CLOSE, kernel)
        strokes = arrow_strokes(pixels, 28, 35, allow_crossings=True)
        exact.append((color, strokes))
    needs_review = sum(np.count_nonzero(strokes) for _, strokes in exact) < 300
    candidates = blurred_arrows(source, matrix, base) if needs_review else exact
    for color, strokes in candidates:
        solid = complete_strokes(strokes, 44, 4, min_area=43)
        paint_shapes(layer, solid, projection, color)
    return (layer if np.count_nonzero(layer[:, :, 3]) >= 400 else None), needs_review


def draw_reference_tracks(source, base, matrix, reference):
    """Draw the checked centerlines of a supplied reference on the registered map."""
    projection = np.diag([HD_SIZE / base.shape[1], HD_SIZE / base.shape[0]]) @ matrix
    scale = source.shape[1] / reference["reference_width"]
    zoom = scale * math.hypot(projection[0, 0], projection[1, 0])
    thickness = max(2, round(reference["stroke"] * zoom))
    atlas = reference.get("atlas", False)
    layer = np.zeros((HD_SIZE, HD_SIZE, 4), np.uint8)
    tracks = [(track["color"], cv2.transform(np.float32([track["points"]]) * scale, projection)[0])
              for track in reference["tracks"]]
    if atlas:
        for _, points in tracks:
            cv2.polylines(layer, [np.rint(points * 16).astype(np.int32)], False,
                          (39, 34, 21, 255), thickness + max(3, thickness // 3), cv2.LINE_AA, shift=4)
    for color, points in tracks:
        ink = (*reversed(bytes.fromhex(color[1:])), 255)
        cv2.polylines(layer, [np.rint(points * 16).astype(np.int32)], False, ink, thickness, cv2.LINE_AA, shift=4)
        if not atlas:
            arm = 3.5 * thickness
            for start, finish in zip(points, points[1:]):
                delta = finish - start
                length = np.linalg.norm(delta)
                if length < arm:
                    continue
                direction = delta / length
                normal = np.array([-direction[1], direction[0]])
                tip = start + .77 * delta
                corners = np.array([tip - arm * (.8 * direction + sign * .6 * normal) for sign in (-1, 1)])
                arms = [np.rint(np.array([corner, tip]) * 16).astype(np.int32) for corner in corners]
                cv2.polylines(layer, arms, False, ink, thickness, cv2.LINE_AA, shift=4)
    if atlas:
        scanned = trace_colors(source, matrix, base, require_continuity=False)
        if scanned is not None:
            pale = (layer[:, :, 3] == 255) & (scanned[:, :, 3] > 140) & (scanned[:, :, :3].min(axis=2) > 211)
            layer[pale] = scanned[pale]
        marker_size = max(6, round(thickness * 1.45))
        border = (39, 34, 21, 255)
        for color, points in tracks:
            start, finish = [tuple(np.rint(point).astype(int)) for point in (points[0], points[-1])]
            ink = (*reversed(bytes.fromhex(color[1:])), 255)
            cv2.circle(layer, finish, marker_size, border, -1, cv2.LINE_AA)
            cv2.circle(layer, finish, marker_size - 3, ink, 2, cv2.LINE_AA)
            cv2.circle(layer, start, marker_size, border, -1, cv2.LINE_AA)
            cv2.circle(layer, start, marker_size - 3, ink, -1, cv2.LINE_AA)
    return layer, tracks


def reference_layers():
    return read_json(REFERENCE_TRACES) if REFERENCE_TRACES.is_file() else {}


def repair_route_layer(layer):
    if layer.get("redraw_revision") == REDRAW_REVISION:
        return layer
    tracks = overlay_tracks(layer)
    thickness = 5
    if not tracks:
        digest = layer["id"].split("-", 1)[0]
        refs = reference_layers()
        reference = refs.get(digest) or next((ref for ref in refs.values() if digest in ref.get("aliases", ())), None)
        if reference is not None:
            matrix = np.asarray(reference["map_matrix"])
            thickness = max(5, round(reference["stroke"] * np.linalg.norm(matrix[:, 0]) * HD_SIZE / MAP_SIZE))
            tracks = [make_route(cv2.transform(np.float32([route["points"]]), matrix)[0], route["color"], f"{digest}:{i}")
                      for i, route in enumerate(reference["tracks"], 1)]
    if not layer["traced"] and not tracks:
        raise RouteGapError("旧路线图缺少可核对的线条。请重新导入原始路线图。")
    if tracks:
        ink = np.zeros((HD_SIZE, HD_SIZE, 4), np.uint8)
        for track in tracks:
            color = (*reversed(bytes.fromhex(track["color"][1:])), 255)
            points = np.rint(np.asarray(track["points"]) * (HD_SIZE * 16 / MAP_SIZE)).astype(np.int32)
            cv2.polylines(ink, [points], False, color, thickness, cv2.LINE_AA, shift=4)
        solid = ink
        if layer["traced"]:
            base = Image.fromarray(cv2.cvtColor(ink, cv2.COLOR_BGRA2RGBA))
            base.alpha_composite(overlay_image(layer).resize(base.size, Image.Resampling.BILINEAR))
            solid = cv2.cvtColor(np.asarray(base), cv2.COLOR_RGBA2BGRA)
    else:
        small = np.asarray(overlay_image(layer).resize((1024, 1024), Image.Resampling.BILINEAR))
        pixels = cv2.cvtColor(small, cv2.COLOR_RGBA2BGR)
        pixels[small[:, :, 3] < 110] = 0
        solid = trace_colors(pixels, np.eye(2, 3), np.zeros_like(pixels))
        if solid is None:
            raise RouteGapError("旧路线图没有足够清晰的线条。请重新导入原始路线图。")
    return {**layer, "png": encode_layer(solid), "redraw_revision": REDRAW_REVISION, "traced": True, "tracks": tracks}


def import_image(path, maps):
    source = image_bgr(path)
    score, region, matrix = register_image(source, maps)
    base = maps[region]
    digest = sha256(path.read_bytes()).hexdigest()[:24]
    references = reference_layers()
    reference = references.get(digest)
    if reference is None:
        pixels = sha256(source).hexdigest()[:24]
        reference = next((item for item in references.values() if item.get("pixels") == pixels), None)
    projected_area = source.shape[0] * source.shape[1] * abs(np.linalg.det(matrix[:, :2]))
    tracks = []
    if reference is not None and reference["region"] == region:
        layer, paths = draw_reference_tracks(source, base, matrix, reference)
        tracks = [make_route(points * (MAP_SIZE / HD_SIZE), color, f"{digest}:{index}")
                  for index, (color, points) in enumerate(paths, 1)]
        needs_review = False
    elif projected_area < base.shape[0] * base.shape[1] * .35:
        layer, needs_review = trace_screenshot(source, matrix, base)
    else:
        layer, needs_review = trace_colors(source, matrix, base), False
    if layer is None:
        raise ValueError("地图已对齐，但路线太模糊或没有可辨认的彩色线条。请换一张路线图，或导入坐标。")
    return region, {"id": digest, "redraw_revision": REDRAW_REVISION, "tracks": tracks,
                    "name": path.stem, "png": encode_layer(layer),
                    "traced": True, "needs_review": needs_review}, score
