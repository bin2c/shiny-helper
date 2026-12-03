"""Follow a route from fresh minimap coordinates with bounded movement taps."""

from threading import Event, Thread
from time import monotonic

import numpy as np

from run import Pause, Runner


MAX_FIX_AGE = .65
START_RADIUS = 14.
ROUTE_RADIUS = 19.
LOOK_AHEAD = 9.


class RouteInput:
    def __init__(self, driver, region, metres_per_pixel):
        self.driver = driver
        self.region = region
        self.meters_per_pixel = metres_per_pixel

    def position(self, *, after=0.):
        position, sampled_at = self.driver.fix
        if (position is None or position[0] != self.region or sampled_at is None
                or sampled_at < after or monotonic() - sampled_at > MAX_FIX_AGE):
            return None
        return np.asarray(position[1:], dtype=float)

    def in_game(self):
        return (not self.driver.cancelled.is_set() and self.driver.game_status() is None
                and self.position() is not None)


class LiveRunner(Runner):
    movement_stop_key = None  # The desktop cancels movement through RouteDriver.

    def __init__(self, source, points, publish):
        super().__init__(source, None, points, .20, False)
        self.publish = publish

    def follow(self, start):
        self.publish("正在校准前进和横移方向")
        super().follow(start)

    def align_keys(self, start):
        calibrated = super().align_keys(start)
        self.locator.driver.calibrated.set()
        self.publish("沿线行进 · F8 停止")
        return calibrated

    def read_after_pulse(self):
        earliest = monotonic() + .045
        deadline = earliest + .85
        while monotonic() < deadline:
            if self.locator.driver.cancelled.is_set():
                raise Pause("已手动停止")
            if self.locator.driver.game_status() is not None:
                raise Pause("游戏离开前台")
            point = self.locator.position(after=earliest)
            if point is not None:
                return point
            self.locator.driver.cancelled.wait(.02)
        raise Pause("小地图定位更新超时")

    def steering_delta(self, position, delta):
        start = self.waypoints[self.waypoint - 1]
        finish = self.waypoints[self.waypoint]
        segment = finish - start
        length = np.linalg.norm(segment)
        if length < 1.e-6:
            return delta
        direction = segment / length
        along = float(np.clip((position - start) @ direction, 0., length))
        if np.linalg.norm(position - (start + along * direction)) * self.locator.meters_per_pixel > ROUTE_RADIUS:
            raise Pause("偏离路线过远")
        aim = min(length, along + LOOK_AHEAD / self.locator.meters_per_pixel)
        return start + aim * direction - position

    def route_progress(self):
        self.publish(f"沿线行进 · 路点 {self.waypoint + 1}/{len(self.waypoints)}")


class RouteDriver:
    def __init__(self, game_status, publish, finished):
        self.game_status, self.publish, self.finished = game_status, publish, finished
        self.fix = None, None
        self.cancelled = Event()
        self.calibrated = Event()
        self.thread = None
        self.source = None
        self.cancel_reason = ""

    @property
    def active(self):
        return self.thread is not None and self.thread.is_alive()

    def update_fix(self, position, sampled_at):
        self.fix = position, sampled_at

    def auxiliary_ready(self):
        return (self.calibrated.is_set() and not self.cancelled.is_set()
                and self.source is not None and self.source.position() is not None)

    def start(self, region, points, metres_per_pixel):
        if self.active:
            return False
        coordinates = np.asarray(points, dtype=float)
        if coordinates.ndim != 2 or coordinates.shape[1] != 2 or len(coordinates) < 2 or not np.isfinite(coordinates).all():
            raise ValueError("路线缺少有效坐标")
        source = RouteInput(self, region, metres_per_pixel)
        point = source.position()
        if point is None:
            raise ValueError("等待本区域定位后再开启跟跑")
        if np.linalg.norm(point - coordinates[0]) * metres_per_pixel > START_RADIUS:
            raise ValueError(f"请到路线起点 {START_RADIUS:g} 米内再开启跟跑")
        if self.game_status() is not None:
            raise ValueError("请确认游戏在前台且权限一致")
        self.cancel_reason = ""
        self.cancelled.clear()
        self.calibrated.clear()
        self.source = source
        self.thread = Thread(target=self._run, args=(source, coordinates, point),
                             name="map-route-driver", daemon=True)
        self.thread.start()
        return True

    def cancel(self, reason, *, wait=False):
        if self.active:
            self.cancel_reason = reason
            self.cancelled.set()
            if wait:
                self.thread.join(timeout=.45)

    def _run(self, source, points, start):
        result = "沿线跑意外结束"
        try:
            LiveRunner(source, points, self.publish).follow(start)
        except Pause as error:
            if self.cancel_reason:
                result = self.cancel_reason
            elif self.game_status() is not None:
                result = "游戏离开前台或无法发送按键"
            elif source.position() is None:
                result = "小地图定位已丢失"
            else:
                result = str(error)
        except OSError as error:
            result = f"按键发送失败 · {error}"
        else:
            result = "已到路线终点"
        finally:
            self.calibrated.clear()
            self.finished(result)
