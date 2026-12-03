"""Follow an APBetterMap line and pause on a matching minimap marker."""

import argparse
import ctypes as ct
from ctypes import wintypes as wt
import importlib.abc
import importlib.util
import json
import math
from pathlib import Path
import sys
import time
import winsound

import cv2
import numpy as np
from PyInstaller.archive.readers import CArchiveReader


HERE = Path(__file__).resolve().parent
APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else HERE
DEFAULT_MAP = APP_DIR / "APbetterMap.exe"
REGION = "xysg"
ROUTE_COLORS = {"west": "#FF5A5F", "north": "#F2C46D", "south": "#38D9F5"}
MARKERS = {"rare": "星彩／闪光标志", "starcolor": "星彩", "shiny": "闪光", "alternate": "异色"}
SCAN_HEIGHT = 641


class Pause(Exception):
    pass


class MapModules(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    """Use the local installation's screenshot and matching libraries."""

    def __init__(self, executable):
        self.directory = executable.parent
        self.archive = CArchiveReader(str(executable)).open_embedded_archive("PYZ.pyz")

    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] not in {"bsm", "mss"} or fullname not in self.archive.toc:
            return None
        package = self.archive.toc[fullname][0] == 1
        origin = self.directory.joinpath(*fullname.split("."))
        origin = origin / "__init__.py" if package else origin.with_suffix(".py")
        return importlib.util.spec_from_file_location(
            fullname, origin, loader=self, submodule_search_locations=[] if package else None
        )

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        exec(self.archive.extract(module.__name__), module.__dict__)
        if module.__name__ == "bsm.mapdata":
            # APBetterMap's frozen path normally points to its own executable.
            module.ROOT = self.directory


def read_bgr(path):
    return cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)


def write_bgr(path, image):
    success, data = cv2.imencode(".png", image)
    if not success:
        raise OSError(f"保存图片失败：{path}")
    data.tofile(path)


def load_route(executable, name, line_id):
    path = executable.parent / "data" / "user.json"
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    lines = data.get("drawings", {}).get(REGION, [])
    if line_id:
        selected = [line for line in lines if line["id"] == line_id]
    else:
        selected = [line for line in lines if line["color"].upper() == ROUTE_COLORS[name]]
    if len(selected) != 1:
        choices = ", ".join(f"{line['color']} {line['id']}" for line in lines)
        raise ValueError(f"找不到唯一的路线。可用 --line-id 指定：{choices}")
    points = np.asarray(selected[0]["points"], dtype=np.float32)
    if not np.isfinite(points).all() or not ((0 <= points) & (points < 8192)).all():
        raise ValueError("路线坐标超出地图。")
    # Remove dense samples inserted for the map's curve renderer.
    waypoints = cv2.approxPolyDP(points, 10, False).reshape(-1, 2)
    if len(waypoints) < 2:
        raise ValueError("这条路线需要至少两个不同的路点。")
    return waypoints


class Locator:
    def __init__(self, executable):
        sys.meta_path.insert(0, MapModules(executable))
        from bsm import capture, locator, mapdata, render

        class ReadOnlyCapture(capture.Capture):
            def _save_calibration(self, size):
                pass

        self.foreground = capture.foreground
        self.scales = locator.SCALES
        self.meters_per_pixel = render.METERS_PER_PIXEL[REGION]
        # The public MapData constructor repairs bad caches on disk.
        # Read the existing cache without changing the map installation.
        region_map = mapdata.MapData.__new__(mapdata.MapData)
        region_map.region = REGION
        region_map.cache = executable.parent / "maps" / "cache"
        region_map._load_cache()
        self.matcher = locator.Matcher({REGION: region_map})
        self.tracker = locator.Tracker(self.matcher, REGION)
        capture.configure_process()
        self.capture = ReadOnlyCapture()

    def in_game(self):
        return bool(self.capture.hwnd) and self.foreground() == self.capture.hwnd

    def frame(self):
        return self.capture.grab(time.perf_counter())

    def position(self, frame, allow_search):
        now = time.perf_counter()
        fix, state, _ = self.tracker.step(frame, now)
        if allow_search and self.tracker.visible and fix is None and self.tracker.search_due(now):
            found = self.matcher.global_search(frame, self.scales, REGION)
            fix = self.tracker.verify_search(found, frame, now, now, REGION)
            if fix is not None:
                state = "已定位"
        self.capture.report(state, now)
        if fix is None or state != "已定位" or fix.region != REGION:
            return None
        return np.array([fix.x, fix.y])


class MarkerDetector:
    def __init__(self, directory, threshold, require_targets):
        self.templates = []
        self.previous = None
        groups = set()
        for path in sorted(directory.glob("*.png")):
            group = path.stem.split("-")[0]
            if group not in MARKERS:
                continue
            source = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_UNCHANGED)
            if source is None or source.ndim != 3 or min(source.shape[:2]) < 7 or max(source.shape[:2]) > 72:
                raise ValueError(f"请把模板裁成 7–72 像素宽高：{path}")
            img = source[:, :, :3]
            alpha = source[:, :, 3] if source.shape[2] == 4 else None
            if np.std(cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)) < 6:
                raise ValueError(f"模板缺少能区分图标的细节：{path}")
            groups.add(group)
            for scale in (0.7, 0.83, 1.0, 1.19, 1.42, 1.69):
                template = cv2.resize(img, None, fx=scale, fy=scale)
                mask = np.full(template.shape[:2], 255, np.uint8) if alpha is None else (
                    cv2.resize(alpha, template.shape[1::-1], interpolation=cv2.INTER_NEAREST)
                )
                ys, xs = np.where(mask > 127)
                colors = template[ys, xs].astype(np.float32)
                values = colors - colors.mean(axis=0)
                norm = np.linalg.norm(values)
                if norm > 1:
                    gray = cv2.cvtColor(template, cv2.COLOR_BGR2GRAY)
                    self.templates.append((group, gray, mask, ys, xs, values / norm))
        missing = set() if "rare" in groups else {"starcolor", "shiny"} - groups
        if require_targets and missing:
            names = "、".join(MARKERS[group] for group in sorted(missing))
            raise ValueError(f"缺少{names}的画面图标样本。请先用 --add-marker 添加。")
        self.threshold = threshold

    def best(self, frame):
        height, width = frame.shape[:2]
        scaled = cv2.resize(frame[:, :, :3], (round(SCAN_HEIGHT * width / height), SCAN_HEIGHT),
                            interpolation=cv2.INTER_AREA if height > SCAN_HEIGHT else cv2.INTER_LINEAR)
        top = round(SCAN_HEIGHT * 0.085)
        bottom = round(SCAN_HEIGHT * 0.88)
        search = np.ascontiguousarray(scaled[top:bottom])
        gray_scene = cv2.cvtColor(search, cv2.COLOR_BGR2GRAY)
        best = None
        for group, template, mask, ys, xs, colors in self.templates:
            if any(a < b for a, b in zip(search.shape[:2], template.shape[:2])):
                continue
            result = cv2.matchTemplate(gray_scene, template, cv2.TM_CCOEFF_NORMED, mask=mask)
            result[~np.isfinite(result) | (result > 1.0001)] = -1
            peaks = np.flatnonzero((result > 0.50) & (result == cv2.dilate(result, None)))
            if not peaks.size:
                continue
            if peaks.size > 56:
                ranks = np.argpartition(result.flat[peaks], -56)[-56:]
                peaks = peaks[ranks]
            rows, columns = np.unravel_index(peaks, result.shape)
            patches = search[rows[:, None] + ys, columns[:, None] + xs].astype(np.float32)
            patches -= patches.mean(axis=1, keepdims=True)
            norms = np.sqrt(np.sum(patches * patches, axis=(1, 2)))
            scores = np.sum(patches * colors, axis=(1, 2)) / np.maximum(norms, 1)
            index = int(np.argmax(scores))
            score = float(scores[index])
            center = (columns[index] + template.shape[1] / 2,
                      top + rows[index] + template.shape[0] / 2)
            if best is None or score > best[1]:
                best = group, score, center
        return best

    def detect(self, frame):
        current = self.best(frame)
        if current is None or current[1] < self.threshold:
            self.previous = None
            return None
        group, score, center = current
        previous, self.previous = self.previous, current
        if score >= max(self.threshold, 0.95):
            return current
        if previous and previous[0] == group and math.dist(center, previous[2]) < 28:
            return current
        return None


def add_marker(group, screenshot, directory):
    frame = read_bgr(Path(screenshot))
    if frame is None:
        raise ValueError(f"无法读取截图：{screenshot}")
    scaled_width = round(SCAN_HEIGHT * frame.shape[1] / frame.shape[0])
    frame = cv2.resize(frame, (scaled_width, SCAN_HEIGHT))
    x, y, width, height = cv2.selectROI("Select world marker, Enter to save", frame, False, False)
    cv2.destroyAllWindows()
    if not (7 <= width <= 72 and 7 <= height <= 72):
        raise ValueError("请框选画面里的图标本身，宽高应为 7–72 像素。")
    directory.mkdir(parents=True, exist_ok=True)
    destination = directory / f"{group}-{time.time_ns()}.png"
    write_bgr(destination, frame[y:y + height, x:x + width])
    print(f"已保存 {MARKERS[group]} 图标：{destination}", flush=True)


class KeyInput(ct.Structure):
    _fields_ = [("vk", wt.WORD), ("scan", wt.WORD), ("flags", wt.DWORD),
                ("time", wt.DWORD), ("extra", ct.c_size_t)]


class MouseInput(ct.Structure):
    _fields_ = [("x", wt.LONG), ("y", wt.LONG), ("data", wt.DWORD),
                ("flags", wt.DWORD), ("time", wt.DWORD), ("extra", ct.c_size_t)]


class InputPayload(ct.Union):
    _fields_ = [("keyboard", KeyInput), ("mouse", MouseInput)]


class Input(ct.Structure):
    _fields_ = [("kind", wt.DWORD), ("payload", InputPayload)]


USER32 = ct.WinDLL("user32", use_last_error=True)
USER32.SendInput.argtypes = (wt.UINT, ct.POINTER(Input), ct.c_int)
USER32.SendInput.restype = wt.UINT
USER32.GetAsyncKeyState.argtypes = (ct.c_int,)
USER32.GetAsyncKeyState.restype = ct.c_short
SCANCODES = {"W": 0x11, "A": 0x1E, "S": 0x1F, "D": 0x20}


def key_down(vk):
    return bool(USER32.GetAsyncKeyState(vk) & 0x8000)


def send_keys(keys, released=False):
    if not keys:
        return
    flags = 0x0008 | (0x0002 if released else 0)
    events = (Input * len(keys))(*[
        Input(1, InputPayload(keyboard=KeyInput(0, SCANCODES[key], flags, 0, 0)))
        for key in keys
    ])
    if USER32.SendInput(len(events), events, ct.sizeof(Input)) != len(events):
        raise OSError(ct.get_last_error(), "Windows 未接收完整按键事件")


def pulse(keys, duration, locator, *, stop_key=0x78):
    if not locator.in_game() or (stop_key is not None and key_down(stop_key)):
        raise Pause("游戏失焦或已停止路线")
    if any(key_down(ord(key)) for key in SCANCODES):
        raise Pause("检测到手动方向键")
    try:
        send_keys(keys)
        end = time.perf_counter() + duration
        while time.perf_counter() < end:
            if not locator.in_game() or (stop_key is not None and key_down(stop_key)):
                raise Pause("游戏失焦或已停止路线")
            time.sleep(0.01)
    finally:
        send_keys(keys, released=True)


def unit(vector):
    length = np.linalg.norm(vector)
    return vector / length if length > 1e-8 else vector


DIRECTIONS = {
    ("W",): (1, 0), ("W", "D"): (1, 1), ("D",): (0, 1), ("S", "D"): (-1, 1),
    ("S",): (-1, 0), ("S", "A"): (-1, -1), ("A",): (0, -1), ("W", "A"): (1, -1),
}


class Runner:
    movement_stop_key = 0x78

    def __init__(self, locator, detector, waypoints, seconds, dry_run):
        self.locator = locator
        self.detector = detector
        self.waypoints = waypoints
        self.duration = seconds
        self.dry_run = dry_run
        self.waypoint = None
        self.locked_frames = 0

    def inspect(self, allow_search):
        if key_down(0x78):
            raise Pause("按下 F9")
        frame, state = self.locator.frame()
        if frame is None or not self.locator.in_game():
            return None, state or "请切回游戏"
        scene = self.locator.capture.grab_client()
        if scene is None:
            return None, "无法截取游戏画面"
        hit = self.detector.detect(scene)
        if hit is None and self.detector.previous is not None:
            # Confirm a possible marker while movement keys are already released.
            time.sleep(0.06)
            if key_down(0x78):
                raise Pause("按下 F9")
            scene = self.locator.capture.grab_client()
            if scene is None:
                return None, "无法确认画面中的图标"
            hit = self.detector.detect(scene)
        if hit:
            group, score, (x, y) = hit
            try:
                ratio = scene.shape[0] / SCAN_HEIGHT
                x, y = round(x * ratio), round(y * ratio)
                radius = round(38 * ratio)
                crop = scene[max(y - radius, 0):y + radius, max(x - radius, 0):x + radius]
                write_bgr(HERE / "last-detection.png", crop)
            except OSError as error:
                print(f"停车截图未保存：{error}", flush=True)
            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            raise Pause(f"发现{MARKERS[group]}，匹配分数 {score:.2f}。请查看游戏")
        return self.locator.position(frame, allow_search), "小地图尚未稳定定位"

    def read_after_pulse(self):
        for _ in range(4):
            position, status = self.inspect(False)
            if position is not None:
                return position
            if not self.locator.in_game():
                break
            time.sleep(0.04)
        raise Pause(status)

    def align_keys(self, start):
        positions = [start]
        for key in ("W", "D"):
            for _ in range(3):
                pulse((key,), self.duration, self.locator, stop_key=self.movement_stop_key)
                position = self.read_after_pulse()
                if math.dist(position, positions[-1]) * self.locator.meters_per_pixel >= 0.9:
                    positions.append(position)
                    break
            else:
                raise Pause(f"{key} 的位移太小。请把人物移到开阔地再试")
        forward, right = map(unit, np.diff(positions, axis=0))
        if abs(np.dot(forward, right)) > 0.4:
            raise Pause("W 和 D 的位移方向不稳定。请固定镜头后再试")
        return forward, right, positions[-1]

    def follow(self, start):
        scale = self.locator.meters_per_pixel
        if self.waypoint is None:
            if math.dist(start, self.waypoints[0]) * scale > 28:
                raise Pause("离所选路线起点超过 28 米，请先到起点")
        forward, right, position = self.align_keys(start)
        if self.waypoint is None:
            self.waypoint = 1
        movement = {keys: unit(f * forward + r * right) for keys, (f, r) in DIRECTIONS.items()}
        stalled = 0
        while self.waypoint < len(self.waypoints):
            delta = self.waypoints[self.waypoint] - position
            if np.linalg.norm(delta) * scale <= 4.0:
                self.route_progress()
                self.waypoint += 1
                continue
            direction = unit(self.steering_delta(position, delta))
            keys = max(movement, key=lambda item: np.dot(movement[item], direction))
            pulse(keys, self.duration, self.locator, stop_key=self.movement_stop_key)
            next_position = self.read_after_pulse()
            progress = (np.linalg.norm(delta)
                        - np.linalg.norm(self.waypoints[self.waypoint] - next_position)) * scale
            stalled = stalled + 1 if progress < 0.45 else 0
            if stalled >= 5:
                raise Pause("连续未能接近路点，可能遇到障碍或镜头转动")
            if math.dist(position, next_position) * scale >= 2.5:
                observed = unit(next_position - position)
                if np.dot(movement[keys], observed) < 0.25:
                    raise Pause("实际移动方向与校准结果不符")
            position = next_position
        raise Pause("已到路线终点")

    def steering_delta(self, position, delta):
        return delta

    def route_progress(self):
        print(f"通过路线点 {self.waypoint + 1}/{len(self.waypoints)}", flush=True)

    def wait_and_run(self):
        print("切到游戏。F8 开始／继续，F9 停止，Ctrl+C 退出。", flush=True)
        armed = self.dry_run
        previous_f8 = False
        next_log = 0
        while True:
            f8 = key_down(0x77)
            if f8 and not previous_f8:
                if self.waypoint == len(self.waypoints):
                    self.waypoint = None
                armed = True
                self.locked_frames = 0
                self.detector.previous = None
            previous_f8 = f8
            if not armed:
                time.sleep(0.04)
                continue
            try:
                position, state = self.inspect(True)
                now = time.monotonic()
                if position is None:
                    self.locked_frames = 0
                    if now >= next_log:
                        print(state, flush=True)
                        next_log = now + 2
                else:
                    self.locked_frames += 1
                    if now >= next_log:
                        start = math.dist(position, self.waypoints[0]) * self.locator.meters_per_pixel
                        print(f"已定位 x={position[0]:.0f} y={position[1]:.0f}，距起点 {start:.0f} 米", flush=True)
                        next_log = now + 2
                    if self.locked_frames >= 2 and not self.dry_run:
                        self.follow(position)
            except Pause as error:
                print(f"已停止：{error}", flush=True)
                armed = False
            time.sleep(0.08)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", choices=ROUTE_COLORS, nargs="?", default="west")
    parser.add_argument("--map", type=Path, default=DEFAULT_MAP)
    parser.add_argument("--line-id", help="选择 APBetterMap 保存的路线 ID")
    parser.add_argument("--markers", type=Path, default=HERE / "markers")
    parser.add_argument("--dry-run", action="store_true", help="只定位和检测图标")
    parser.add_argument("--probe", action="store_true", help="等待 15 秒内获得两帧有效定位后退出")
    parser.add_argument("--check", action="store_true", help="检查地图缓存和路线")
    parser.add_argument("--snapshot", action="store_true", help="切回游戏后保存小地图样本")
    parser.add_argument("--add-marker", nargs=2, metavar=("TYPE", "SCREENSHOT"))
    parser.add_argument("--test-image", type=Path, help="在一张游戏画面截图中试测模板")
    parser.add_argument("--threshold", type=float, default=0.79)
    parser.add_argument("--pulse", type=float, default=0.23)
    args = parser.parse_args()
    if not 0.70 <= args.threshold <= 1 or not 0.1 <= args.pulse <= 0.35:
        parser.error("阈值须为 0.70–1，按键时长须为 0.10–0.35 秒")
    if args.add_marker:
        group, screenshot = args.add_marker
        if group not in MARKERS:
            parser.error("TYPE 须为 rare、starcolor、shiny 或 alternate")
        add_marker(group, screenshot, args.markers)
        return
    movement = not (args.dry_run or args.check or args.probe or args.snapshot or args.test_image)
    detector = MarkerDetector(args.markers, args.threshold, movement)
    if args.test_image:
        image = read_bgr(args.test_image)
        if image is None:
            raise ValueError(f"无法读取截图：{args.test_image}")
        print(detector.best(image) or "没有可用图标模板")
        return
    waypoints = load_route(args.map, args.route, args.line_id)
    locator = Locator(args.map)
    try:
        if args.check:
            print(f"地图缓存和定位模块可读，{args.route} 路线有 {len(waypoints)} 个路点。")
        elif args.snapshot or args.probe:
            print("等待游戏在前台且小地图可见，最多 15 秒。", flush=True)
            end = time.monotonic() + 15
            stable = 0
            while time.monotonic() < end:
                frame, _ = locator.frame()
                if frame is not None and locator.in_game():
                    position = locator.position(frame, True)
                    stable = stable + 1 if position is not None else 0
                    if stable == 2:
                        print(f"已定位至新芽山谷 x={position[0]:.0f} y={position[1]:.0f}", flush=True)
                        if args.snapshot:
                            saved = HERE / f"minimap-{time.time_ns()}.png"
                            write_bgr(saved, frame)
                            print(saved, flush=True)
                        return
                time.sleep(0.1)
            raise ValueError("没有捕捉到小地图，请确认游戏在前台且左上角小地图可见。")
        else:
            Runner(locator, detector, waypoints, args.pulse, args.dry_run).wait_and_run()
    finally:
        locator.capture.close()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\n已退出。")
    except (OSError, ValueError) as error:
        sys.exit(str(error))
