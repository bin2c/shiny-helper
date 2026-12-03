"""Capture the game window and publish fresh map fixes and rare-marker alerts."""

from concurrent.futures import ThreadPoolExecutor
import ctypes as ct
from ctypes import wintypes as wt
from dataclasses import dataclass
from datetime import datetime, timezone
from logging import INFO, Formatter, Logger, NullHandler
from logging.handlers import RotatingFileHandler
import sys
from time import monotonic, perf_counter

import cv2
import numpy as np
from PIL import Image
from screen_locator import TerrainTracker, minimap_heading
from PIL import ImageGrab

from auto_keys import USER32, find_game_window
from mapdesk_routes import REGIONS, local_map_image, read_json
from run import HERE, MapModules, MarkerDetector
from watch import AlertGate


WEAK_TRACKING = "跟踪中(弱)"
TRACK_PERIOD = .08
MARKER_PERIOD = .45
CHARACTER_KEYS = (0x31, 0x32, 0x33)
USER32.GetClientRect.argtypes = (wt.HWND, ct.POINTER(wt.RECT))
USER32.ClientToScreen.argtypes = (wt.HWND, ct.POINTER(wt.POINT))
USER32.IsIconic.argtypes = (wt.HWND,)


def visible_client(hwnd):
    bounds = wt.RECT()
    origin = wt.POINT()
    if (not hwnd or USER32.IsIconic(hwnd) or not USER32.GetClientRect(hwnd, ct.byref(bounds))
            or not USER32.ClientToScreen(hwnd, ct.byref(origin))):
        return None
    width, height = bounds.right - bounds.left, bounds.bottom - bounds.top
    if width > 0 and height > 0:
        return origin.x, origin.y, width, height
    return None


@dataclass(frozen=True)
class LiveFrame:
    state: str
    modes: str = ""
    position: tuple | None = None
    heading: float | None = None
    sampled_at: float | None = None


class WindowFrames:
    def __init__(self):
        sys.path.append(str(HERE / "mapdesk_deps"))
        self.hwnd = None
        self.control = None
        self.latest = None
        self.sampled_at = None
        self.next_search = 0
        self.started = 0
        self.mode = "窗口捕获"

    def switch(self, hwnd, now):
        if self.control is not None:
            self.control.stop()
        self.hwnd = hwnd
        self.control = self.latest = None
        self.started = now
        if not hwnd:
            return
        try:
            from windows_capture import WindowsCapture
            target = WindowsCapture(window_hwnd=hwnd, cursor_capture=False, draw_border=False)

            @target.event
            def on_frame_arrived(frame, _control):
                seen = monotonic()
                last = self.latest
                if self.hwnd == hwnd and (last is None or seen - last[0] >= TRACK_PERIOD):
                    self.latest = seen, frame.frame_buffer[:, :, :3].copy()

            @target.event
            def on_closed():
                if self.hwnd == hwnd:
                    self.latest = None

            self.control = target.start_free_threaded()
        except (ImportError, OSError, RuntimeError):
            self.control = None

    def grab(self):
        now = monotonic()
        self.sampled_at = None
        if now >= self.next_search:
            hwnd = find_game_window()
            if hwnd != self.hwnd:
                self.switch(hwnd, now)
            self.next_search = now + 1
        rect = visible_client(self.hwnd)
        if not rect:
            return None, "等待游戏窗口"
        last = self.latest
        if last is not None and now - last[0] <= 1.7:
            self.mode = "窗口捕获"
            self.sampled_at = last[0]
            frame = last[1]
            left, top, width, height = rect
            if frame.shape[:2] != (height, width):
                bounds = wt.RECT()
                status = ct.windll.dwmapi.DwmGetWindowAttribute(
                    wt.HWND(self.hwnd), 9, ct.byref(bounds), ct.sizeof(bounds)
                )
                dx, dy = left - bounds.left, top - bounds.top
                if status == 0 and 0 <= dx <= frame.shape[1] - width and 0 <= dy <= frame.shape[0] - height:
                    frame = frame[dy:dy + height, dx:dx + width]
            return frame, self.mode
        if now - self.started < 2:
            return None, "等待游戏画面"
        if USER32.GetForegroundWindow() != self.hwnd:
            return None, "屏幕捕获模式 · 请切回游戏"
        try:
            self.mode = "屏幕捕获（仅可见区域）"
            left, top, width, height = rect
            with ImageGrab.grab((left, top, left + width, top + height), all_screens=True) as image:
                pixels = np.ascontiguousarray(np.asarray(image)[:, :, ::-1])
            self.sampled_at = monotonic()
            return pixels, self.mode
        except OSError:
            return None, "暂时无法捕获游戏画面"

    def close(self):
        if self.control is not None:
            self.control.stop()

    def character_keys(self):
        if USER32.GetForegroundWindow() != self.hwnd:
            return None
        states = {key: USER32.GetAsyncKeyState(key) for key in CHARACTER_KEYS}
        return {key for key, state in states.items() if state & 0x8000}, any(
            state & 1 for state in states.values())


class MarkerScan:
    """Process at most one marker image at a time, independently of location matching."""

    def __init__(self, detector, executor):
        self.detector = detector
        self.executor = executor
        self.gate = AlertGate()
        self.future = None
        self.next_scan = 0.
        self.reset_detector = False
        self.discard_result = False
        self.sampled_at = None

    def sample(self, frame, tick, enabled):
        if not enabled:
            self.gate.last_seen = None
            self.discard_result = True
        if not enabled or frame is None:
            self.reset_detector = True
        detected_at = None
        if self.future is not None and self.future.done():
            found = self.future.result()
            self.future = None
            sampled_tick, sampled_time = self.sampled_at
            if not self.discard_result and self.gate.observe(found, sampled_tick):
                detected_at = sampled_time
        if enabled and frame is not None and self.future is None and tick >= self.next_scan:
            if self.reset_detector:
                self.detector.previous = None
            self.reset_detector = self.discard_result = False
            self.next_scan = tick + MARKER_PERIOD
            self.sampled_at = tick, datetime.now(timezone.utc)
            self.future = self.executor.submit(self.detector.detect, frame)
        return detected_at


def use_map_modules(executable):
    if not any(isinstance(loader, MapModules) and loader.directory == executable.parent for loader in sys.meta_path):
        sys.meta_path.insert(0, MapModules(executable))


def worker(executable, options, publish, stop, log_path):
    log = Logger("Shiny helper tracking", level=INFO)
    log.addHandler(NullHandler())
    handler = None
    try:
        handler = RotatingFileHandler(log_path, maxBytes=256_000, backupCount=1, encoding="utf-8")
    except OSError:
        pass
    else:
        handler.setFormatter(Formatter("%(asctime)s %(levelname)s %(message)s"))
        log.addHandler(handler)

    last_state = None

    def send_live(data):
        nonlocal last_state
        state = data.state, data.modes
        if state != last_state:
            log.info("%s | %s", *state)
            last_state = state
        publish(("live", data))

    try:
        if executable is not None:
            use_map_modules(executable)
            from bsm import calibrate, heading, locator, mapdata

            maps = {}
            cache = executable.parent / "maps" / "cache"
            for key in REGIONS:
                if not (cache / f"{key}_z7_d8.png").is_file():
                    continue
                data = mapdata.MapData.__new__(mapdata.MapData)
                data.region, data.cache = key, cache
                data._load_cache()
                maps[key] = data
            matcher = locator.Matcher(maps)
            tracker = locator.Tracker(matcher, None)
            settings = executable.parent / "config.json"
            calibration = read_json(settings).get("calibration", {}) if settings.is_file() else {}
        native = None
        if executable is None:
            native_maps = {}
            for region in REGIONS:
                path = local_map_image(HERE / "assets" / "tracking-maps", region)
                if not path.is_file():
                    path = local_map_image(HERE / "assets" / "player-maps", region)
                if path.is_file():
                    with Image.open(path) as image:
                        native_maps[region] = cv2.cvtColor(np.asarray(image.convert("RGB")), cv2.COLOR_RGB2BGR)
            if native_maps:
                native = TerrainTracker(native_maps)
        next_native_search = 0.
        last_heading = None
        heading_at = float('-inf')
        marker_dir = log_path.parent / "markers"
        if not any(marker_dir.glob("*.png")):
            marker_dir = HERE / "assets" / "markers"
        source = WindowFrames()
        next_calibration = 0
        circle = None
        size = None
        future = None
        tracking_window = None
        last_native_sample = None
        last_keys = None
        pressed_until = -1.
        try:
            with ThreadPoolExecutor(max_workers=1) as searches, ThreadPoolExecutor(max_workers=1) as marker_checks:
                alert_scan = None
                while not stop.is_set():
                    started = perf_counter()
                    frame, state = source.grab()
                    sampled_at = monotonic()
                    tick = perf_counter()
                    if options["monitor"] and alert_scan is None:
                        try:
                            alert_scan = MarkerScan(MarkerDetector(marker_dir, .79, True), marker_checks)
                        except (OSError, ValueError, cv2.error) as error:
                            options["monitor"] = False
                            publish(("monitor-error", f"闪光模板加载失败 · {error}"))
                    detected_at = alert_scan.sample(frame, tick, options["monitor"]) if alert_scan else None
                    if detected_at is not None:
                        publish(("alert", detected_at))
                    if executable is None:
                        if frame is not None and source.sampled_at == last_native_sample:
                            stop.wait(max(0., TRACK_PERIOD - (perf_counter() - started)))
                            continue
                        last_native_sample = source.sampled_at
                        fix = None
                        if native and frame is not None:
                            context = source.hwnd, frame.shape[:2]
                            if context != tracking_window:
                                tracking_window = context
                                native.reset()
                                heading_at = float('-inf')
                                if future is not None:
                                    task, _ = future
                                    task.cancel()
                                    future = task, None
                                next_native_search = 0.
                            crop = native.minimap(frame)
                            if crop is not None:
                                fix = native.track(crop, tick)
                                if fix is None and native.candidate is not None:
                                    proposal, sampled = native.candidate
                                    native.candidate = None if tick - sampled > native.HOLD_SECONDS else native.candidate
                                    if native.candidate:
                                        fix = native.confirm(proposal, crop, sampled, tick)
                                if future is not None and future[0].done():
                                    task, captured = future
                                    future = None
                                    if fix is None and captured is not None:
                                        fix = native.confirm(task.result(), crop, captured, tick)
                                if fix is None and native.candidate is None and future is None and tick >= next_native_search:
                                    future = searches.submit(native.find, crop.copy()), tick
                                    next_native_search = tick + .5
                        if fix:
                            angle = minimap_heading(crop)
                            if angle is not None:
                                last_heading, heading_at = angle, tick
                            angle = last_heading if tick - heading_at <= native.HOLD_SECONDS else None
                            data = LiveFrame("已定位", source.mode, fix, angle, source.sampled_at)
                            if options.get("sweep"):
                                keys = source.character_keys()
                                switched = bool(keys and (keys[1] or (last_keys is not None and keys[0] - last_keys)))
                                last_keys = keys[0] if keys else None
                                publish(("sweep", (data, switched, tick)))
                        elif native and tick - native.last_at <= native.HOLD_SECONDS:
                            data = LiveFrame(WEAK_TRACKING, source.mode)
                        elif frame is not None:
                            data = LiveFrame("正在重新定位" if native else "离线路线 · 游戏画面已连接", source.mode)
                        else:
                            data = LiveFrame(state, source.mode)
                        send_live(data)
                        stop.wait(max(0., TRACK_PERIOD - (perf_counter() - started)))
                        continue
                    keys = source.character_keys() if frame is not None and options.get("sweep") else None
                    if keys is None:
                        last_keys, pressed_until = None, -1.
                    else:
                        down, tapped = keys
                        if last_keys is not None and (down - last_keys or (tapped and not down)):
                            pressed_until = tick + 1
                        last_keys = down
                    if frame is None:
                        tracking_window = None
                        send_live(LiveFrame(state, source.mode))
                        stop.wait(.15)
                        continue
                    height, width = frame.shape[:2]
                    if size != (width, height) or tracking_window != source.hwnd:
                        size = (width, height)
                        tracking_window = source.hwnd
                        cached = calibration.get(f"{width}x{height}") or calibrate.prior_circle(width, height)
                        circle = tuple(cached[:3])
                        tracker = locator.Tracker(matcher, None)
                        if future is not None:
                            task, _, _ = future
                            task.cancel()
                            future = task, None, None
                        next_calibration = 0
                    mini = calibrate.crop_roi(frame, calibrate.roi_bounds(*circle))
                    fix, state, _ = tracker.step(mini, tick)
                    if not tracker.visible and tick >= next_calibration:
                        next_calibration = tick + 5
                        new_circle, _ = calibrate.calibrate_minimap(frame, size, circle)
                        if new_circle is not None:
                            # The result adds a confidence score. The next calibration expects geometry only.
                            circle = tuple(new_circle[:3])
                    if future is not None and future[0].done():
                        task, captured, region = future
                        future = None
                        if captured is not None and tracker.visible and tick - captured < 5:
                            locked = tracker.verify_search(task.result(), mini, tick, captured, region)
                            if locked is not None:
                                fix, state = locked, "已定位"
                    if tracker.visible and fix is None and future is None and tracker.search_due(tick):
                        region = tracker.search_region

                        task = searches.submit(matcher.global_search, mini.copy(), locator.SCALES, region)
                        future = task, tick, region
                    if fix is not None and state == "已定位":
                        position = (fix.region, float(fix.x), float(fix.y))
                        angle = heading.estimate_heading(mini)
                        data = LiveFrame(state, source.mode, position, angle, sampled_at)
                        if keys is not None:
                            publish(("sweep", (data, tick <= pressed_until, tick)))
                            pressed_until = -1.
                        send_live(data)
                    else:
                        send_live(LiveFrame(state, source.mode))
                    stop.wait(max(0., TRACK_PERIOD - (perf_counter() - started)))
        finally:
            source.close()
    except Exception as error:
        log.exception("实时捕获失败")
        publish(("error", f"实时捕获失败：{error}"))
    finally:
        if handler is not None:
            handler.close()
