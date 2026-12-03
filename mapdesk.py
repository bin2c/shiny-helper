"""Desktop route map for the local APBetterMap maps and game window."""

import argparse
import csv
import ctypes as ct
from datetime import datetime, timedelta, timezone
import json
import math
from pathlib import Path
from queue import Empty, SimpleQueue
from subprocess import list2cmdline
import sys
from threading import Event, Thread
from time import monotonic, perf_counter
import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageTk

from map_setup import resolve_map_source
from map_pointer import default_pointer, load_pointer, paint_pointer
from mapdesk_live import LiveFrame, WEAK_TRACKING, use_map_modules, visible_client, worker
from mapdesk_routes import (HD_SIZE, MAP_SIZE, PALETTE, REDRAW_REVISION, REGIONS, atomic_json, coordinate_import,
                            import_image, local_map_image, make_route, merge_by_id, overlay_image, read_json,
                            overlay_tracks, read_route_png, repair_route_layer, RouteGapError,
                            route_collections, save_route_png)
from route_driver import START_RADIUS, RouteDriver
from run import APP_DIR, HERE
from shiny_color import RouteColorDialog
from shiny_glass import (ACCENT, ATTENTION, EDGE, ERROR, FIELD, MUTED, PANEL, SHELL, TEXT,
                         GlassStrip, Pill, frost, map_stage)
from shiny_shell import attach_window, launch_as_admin, move_window, set_process_identity, window_origin
from watch import popup
from auto_keys import AutoKeys, NEEDS_ELEVATION, find_game_window
from update_manager import CHECK_INTERVAL_MS, PortableUpdater, VERSION, gitee_repository


DATA = APP_DIR / "mapdesk_data"
KIBO_POINT = "#8EBBC3"
TITLE = "Shiny helper"
LAUNCHER = Path(sys.executable) if getattr(sys, "frozen", False) else APP_DIR / "Shiny helper.exe"
ICON = HERE / "assets" / "shiny-helper.ico"
PRESET_DATA = HERE / "assets" / "scan-routes.json"
BASE_ONLY = "Wiki 原图"
BASE_MAPS = {f"{title}原图": region for region, title in REGIONS.items()}
DRAFT_MAP = "Wiki 原图 · 画线草稿"
SAVED_LINES = "已保存路线"
NAMED_MAP_PREFIX = "路线图 · "
IMPORT_IMAGE = "导入路线图片…"
IMPORT_COORDS = "导入坐标或 JSON…"
REFERENCE_DIR = APP_DIR / "references"
FULL_MAP_PRESETS = {"新芽山谷扫图路线": ("xysg", REFERENCE_DIR / "新芽山谷_扫图路线_8192.png"),
                    "弗利斯扫图路线": ("fls", REFERENCE_DIR / "弗利斯_扫图路线_8192.png")}
PRESETS = {**FULL_MAP_PRESETS,
           "新芽山谷极简路线": ("xysg", REFERENCE_DIR / "新芽山谷_极简扫图路线_8192.png"),
           "弗利斯极简路线": ("fls", REFERENCE_DIR / "弗利斯_极简扫图路线_8192.png"),
           "幻蝶×影蝠定向路线": ("xysg", REFERENCE_DIR / "新芽山谷_幻蝶影蝠定向路线_8192.png")}
MAP_SCALE = {"xysg": .25634765625, "fls": .30517578125, "xll": .1708984375}
MAP_INSET = 14
MAP_VIEW_MARGIN = 72
FLOAT_RESIZE_EDGE = 9
MAP_OVERVIEW_SIZE = 1024
LIVE_UI_POLL_MS = 40
MAP_REDRAW_DELAY_MS = 8
ZOOM_STEP = 1.16
MOUNT_SWEEP_RADIUS = 55
SWEEP_INTERVAL_SECONDS = 10
MIN_SWEEP_RADIUS = 5
MAX_SWEEP_RADIUS = 200
SIDEBAR_HEIGHT = 605
FOLLOW_RUN_OPTIONS_HEIGHT = 100
FOLLOW_RUN_ADMIN_HEIGHT = 38
FOLLOW_RUN_STATUS = {
    "waiting-game": "等待游戏窗口",
    "waiting-focus": "请切回游戏窗口",
    NEEDS_ELEVATION: "游戏以管理员权限运行",
    "ready": "游戏已在前台 · 跟跑已就绪",
    "send-failed": "Windows 未接收自动按键",
}
BEIJING = timezone(timedelta(hours=8))
ROUTE_OUTLINE = "#101820"
ROUTE_HIGHLIGHT = "#F4F8F8"


def capture_day(stamp=None):
    stamp = datetime.now(BEIJING) if stamp is None else stamp.astimezone(BEIJING)
    return (stamp - timedelta(hours=4)).date().isoformat()


def route_outline(color):
    red, green, blue = bytes.fromhex(color[1:])
    brightness = .2126 * red + .7152 * green + .0722 * blue
    return ROUTE_HIGHLIGHT if brightness < 95 else ROUTE_OUTLINE


def route_grid():
    image = Image.new("RGBA", (MAP_OVERVIEW_SIZE,) * 2, FIELD)
    draw = ImageDraw.Draw(image)
    for offset in range(0, MAP_OVERVIEW_SIZE, 32):
        color = PANEL if offset % 128 else EDGE
        draw.line((0, offset, MAP_OVERVIEW_SIZE, offset), fill=color)
        draw.line((offset, 0, offset, MAP_OVERVIEW_SIZE), fill=color)
    return image


class Desk:
    def __init__(self, root, executable, data_dir=DATA, connect=True):
        self.root = root
        self.directory = data_dir
        self.directory.mkdir(exist_ok=True, parents=True)
        self.save_file = self.directory / "routes.json"
        self.live_file = self.directory / "live-position.json"
        self.sweep_file = self.directory / "sweep.json"
        self.alert_file = self.directory / "alert-count.json"
        self.routes_only = executable is None
        self.connected = connect
        self.base = {}
        self.hd_base = {}
        if self.routes_only:
            for region in REGIONS:
                path = local_map_image(HERE / 'assets' / 'player-maps', region)
                if path.is_file():
                    with Image.open(path) as image:
                        self.base[region] = image.convert('RGBA').resize((MAP_OVERVIEW_SIZE,) * 2, Image.Resampling.LANCZOS)
                    self.hd_base[region] = path
            if self.base:
                self.base_maps = {f"{REGIONS[region]}底图": region for region in self.base}
            else:
                self.base = dict.fromkeys(REGIONS, route_grid())
                self.base_maps = {f"{title}路线网格": region for region, title in REGIONS.items()}
        else:
            cache = executable.parent / "maps" / "cache"
            self.base_maps = BASE_MAPS
            for key in REGIONS:
                path = cache / f"{key}_z7_d8.png"
                if path.is_file():
                    with Image.open(path) as image:
                        self.base[key] = image.convert("RGBA")
                    hd = cache / f"{key}_z7_d2.png"
                    if hd.is_file():
                        self.hd_base[key] = hd
        if not self.routes_only:
            for region in self.base:
                path = local_map_image(HERE / "assets" / "player-maps", region)
                if path.is_file():
                    with Image.open(path) as image:
                        self.base[region] = image.convert("RGBA").resize((MAP_OVERVIEW_SIZE,) * 2, Image.Resampling.LANCZOS)
                    self.hd_base[region] = path
        if not self.base:
            raise ValueError("找不到地图缓存。请检查地图依赖是否完整，再重新打开助手。")
        self.routes, self.overlays, self.drafts = {}, {}, {}
        self.startup_region = None
        self.startup_map = None
        self.overlay_images = {}
        self.repaired_overlays = {}
        self.preset_layers = {}
        preset_data = read_json(PRESET_DATA)
        full_routes, _ = route_collections(preset_data)
        self.preset_routes = {name: full_routes.get(region, ()) for name, (region, _) in FULL_MAP_PRESETS.items()}
        self.preset_overlays = {}
        for name, preset in preset_data.get("presets", {}).items():
            if name in PRESETS and PRESETS[name][0] == preset["region"]:
                self.preset_routes[name] = [make_route(line["points"], line["color"], line["id"])
                                            for line in preset["drawings"]]
                self.preset_overlays[name] = preset.get("overlays", ())
        self.named_maps = {}
        self.named_view = None
        self.named_import_pending = False
        self.image_folder = REFERENCE_DIR if REFERENCE_DIR.is_dir() else None
        if self.save_file.is_file():
            saved = read_json(self.save_file)
            if isinstance(saved, dict) and "drawings" in saved:
                self.routes, self.overlays = route_collections(saved)
                self.drafts, _ = route_collections({"drawings": saved.get("drafts", {})})
                names = saved.get("named_maps", {})
                if isinstance(names, dict):
                    self.named_maps = {name: Path(path) for name, path in names.items()
                                       if name.startswith(NAMED_MAP_PREFIX) and isinstance(path, str) and path}
                if saved.get("startup_region") in self.base:
                    self.startup_region = saved["startup_region"]
                    startup_map = saved.get("startup_map")
                    if isinstance(startup_map, str) and (startup_map == BASE_ONLY or
                            startup_map in self.named_maps or self.has_builtin_routes(startup_map)):
                        self.startup_map = startup_map
            else:
                self.routes, self.overlays = coordinate_import(self.save_file, next(iter(self.base)))
        elif executable is not None:
            original = executable.parent / "data" / "user.json"
            if original.is_file():
                drawings, _ = coordinate_import(original, next(iter(self.base)))
                merge_by_id(self.routes, drawings)
            self.save_routes()
        self.alert_day = capture_day()
        self.alert_dirty = False
        self.alert_count = self.load_alert_count()
        self.sweep = None
        self.sweep_dirty = False
        self.sweep_stats = {}
        self.coverage_cleared_at = {}
        self.sweep_points = {}
        if executable is not None:
            use_map_modules(executable)
            from bsm.poi import POIIndex
            from bsm.render import composite_sweep_bgr, player_marker
            from bsm import sweep as sweep_module

            sweep_module.SCAN_INTERVAL_SECONDS = SWEEP_INTERVAL_SECONDS
            sweep_data = read_json(self.sweep_file) if self.sweep_file.is_file() else {}
            sweep_data.setdefault("mount_radius", MOUNT_SWEEP_RADIUS)
            self.sweep = sweep_module.SweepTracker(**sweep_data)
            self.sweep_dirty = self.sweep.ensure_fresh_day()
            for region in self.base:
                try:
                    self.sweep_points[region] = POIIndex.load(region).points
                except (ValueError, OSError, KeyError):
                    self.sweep_points[region] = ()
            self.composite_sweep = composite_sweep_bgr
            self.player_marker = player_marker
        self.native_map = self.routes_only and bool(self.hd_base)
        if self.native_map:
            from local_sweep import LocalSweep, color_coverage
            self.sweep = LocalSweep(read_json(self.sweep_file) if self.sweep_file.is_file() else {}, MAP_SCALE)
            self.sweep_dirty = self.sweep.ensure_fresh_day()
            self.composite_sweep = color_coverage
        self.stop = Event()
        self.options = {"monitor": False, "sweep": bool(self.sweep and self.sweep.enabled)}
        self.events = SimpleQueue()
        self.latest = LiveFrame("离线路线" if self.routes_only else "等待游戏窗口")
        self.last_fix = None
        self.display_fix = None
        self.last_heading = None
        self.display_heading = None
        self.region = self.startup_region or next(iter(self.base))
        self.zoom = 1.
        self.center = np.array([MAP_SIZE / 2, MAP_SIZE / 2])
        self.follow_offset = np.zeros(2)
        self.follow_view_changed = False
        self.origin = np.zeros(2)
        self.scale = 1.
        self.stroke = None
        self.last_point = None
        self.last_save = 0.
        self.last_publication = 0.
        self.last_trace = 0.
        self.frame_photo = None
        self.stage_key = None
        self.viewport_key = None
        self.viewport_center = None
        self.raster_key = None
        self.raster_levels = {}
        self.detail_loading = False
        self.detail_failed = False
        self.scale_badges = {}
        self.scale_badge_key = None
        self.scale_drawn = None
        self.marker_step = None
        self.marker_photo = None
        self.pointer_art = load_pointer(self.directory / "player-pointer.png")
        if self.routes_only and self.pointer_art is None:
            self.pointer_art = default_pointer(True), default_pointer(False)
        self.floating_active = Event()
        self.autokeys = AutoKeys(lambda status: self.events.put(("autokeys", status)),
                                 hotkey=(lambda key: self.events.put(("shortcut", key)))
                                 if connect and (not self.routes_only or self.native_map) else None,
                                 floating=self.floating_active)
        self.route_driver = RouteDriver(
            self.autokeys.game_status, lambda status: self.events.put(("route-status", status)),
            lambda reason: self.events.put(("route-finished", reason)))
        self.needs_redraw = False
        self.redraw_job = None
        self.updater = None
        self.update_offer = None
        self.declined_update = None
        if connect and getattr(sys, "frozen", False):
            try:
                repository = gitee_repository(read_json(HERE / "assets" / "update-source.json").get("gitee", ""))
            except (OSError, ValueError):
                repository = ""
            self.updater = PortableUpdater(self.directory, LAUNCHER,
                                           lambda kind, value: self.events.put((kind, value)), repository)
        self.setup()
        if self.startup_map in self.named_maps:
            self.open_named_map(self.startup_map)
        elif self.has_builtin_routes(self.startup_map):
            self.select_source(self.startup_map)
        elif self.startup_map is None and (self.routes_only or executable.parent == HERE / "local-map"):
            first_preset = next((name for name, (region, _) in PRESETS.items() if region == self.region), None)
            if first_preset:
                self.select_source(first_preset)
        if self.native_map:
            self.follow.set(True)
        self.invalidate()
        self.publish_position()
        if connect:
            log_path = self.directory / "live-tracking.log"
            Thread(target=worker, args=(executable, self.options, self.events.put, self.stop, log_path),
                   daemon=True).start()
        self.tick_job = root.after(LIVE_UI_POLL_MS, self.tick)
        if self.updater:
            if result := self.updater.previous_result():
                self.notice.set(result)
            self.update_job = root.after(2500, self.check_updates)

    def setup(self):
        root = self.root
        root.title(TITLE)
        root.iconbitmap(str(ICON))
        root.geometry("1190x850")
        root.minsize(675, 665)
        root.configure(bg=SHELL)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.source_mode = SAVED_LINES if self.startup_region and self.startup_map != BASE_ONLY else BASE_ONLY
        self.map_sources_expanded = False
        self.map_sources_height = 0
        self.rename_editor = None
        self.rename_button = None
        self.position_text = tk.StringVar(value=self.latest.state if self.routes_only else "等待定位")
        self.notice = tk.StringVar(value="路线编辑与导出可离线使用" if self.routes_only else "等待游戏窗口")
        self.follow = tk.BooleanVar(value=not self.routes_only and self.startup_region is None)
        self.show_coverage = tk.BooleanVar(value=bool(self.sweep and self.sweep.visible))
        self.record = tk.BooleanVar(value=self.options["sweep"])
        self.monitor = tk.BooleanVar(value=False)
        self.alert_count_text = tk.StringVar()
        self.show_capture_count()
        self.follow_run = tk.BooleanVar(value=False)
        self.follow_run_height = 0
        self.auto_key_status = "off"
        self.route_status = ""
        self.route_requires_admin = False
        self.route_pending = False
        self.drive_selection = None
        self.auto_switch = tk.BooleanVar(value=True)
        self.auto_shift = tk.BooleanVar(value=True)
        self.docked = tk.BooleanVar(value=False)
        self.drawing = tk.BooleanVar(value=False)
        self.sidebar_visible = True
        self.floating_restore = None
        self.floating_geometry = None
        self.floating_drag = None
        radius = self.sweep.mount_radius if self.sweep else MOUNT_SWEEP_RADIUS
        self.mount_radius_input = tk.StringVar(value=f"{radius:g}")
        self.color = PALETTE[0]
        style = ttk.Style(root)
        style.theme_use("clam")
        style.configure("Glass.TEntry", fieldbackground=FIELD, foreground=TEXT, insertcolor=TEXT,
                        bordercolor=EDGE, lightcolor=FIELD, darkcolor=FIELD, padding=(6, 6))
        style.map("Glass.TEntry", bordercolor=[("invalid", ERROR), ("focus", ACCENT)])
        style.configure("MapSource.TButton", background=FIELD, foreground=TEXT, bordercolor=FIELD,
                        lightcolor=FIELD, darkcolor=FIELD, anchor="w", padding=(8, 6),
                        font=("Microsoft YaHei UI", 9))
        style.map("MapSource.TButton", background=[("pressed", PANEL), ("alternate", "#28443A"), ("active", PANEL)],
                  bordercolor=[("focus", ACCENT)], foreground=[("alternate", ACCENT)])
        style.configure("MapRemove.TButton", background=FIELD, foreground=MUTED, bordercolor=FIELD,
                        lightcolor=FIELD, darkcolor=FIELD, padding=(5, 3), width=1,
                        font=("Segoe UI", 11))
        style.map("MapRemove.TButton", background=[("active", PANEL)], bordercolor=[("focus", ACCENT)],
                  foreground=[("active", ERROR)])
        style.configure("Glass.Vertical.TScrollbar", background=PANEL, troughcolor=SHELL, bordercolor=EDGE,
                        lightcolor=PANEL, darkcolor=PANEL, arrowcolor=MUTED)
        backdrop = self.base[self.region]
        top = self.top_bar = GlassStrip(root, 54, backdrop, 4)
        top.pack(fill="x", padx=12, pady=(10, 0))
        with Image.open(ICON) as icon:
            self.brandmark = ImageTk.PhotoImage(icon.resize((38, 38), Image.Resampling.LANCZOS), master=root)
        top.create_image(29, 27, image=self.brandmark)
        top.create_text(55, 27, text=TITLE, anchor="w", fill=TEXT, font=("Segoe UI", 16, "bold"))
        top.mount_right(Pill(top, "悬浮窗 F12", self.toggle_floating_map, width=101))
        top.mount_right(Pill(top, "单屏置顶", self.dock, self.docked))
        self.sidebar_toggle = Pill(top, "收起侧栏", self.toggle_sidebar, width=86)
        top.mount_right(self.sidebar_toggle)
        body = self.body = tk.Frame(root, bg=SHELL)
        status = self.status_bar = GlassStrip(root, 46, backdrop, 6)
        status.pack(side="bottom", fill="x", padx=12, pady=(0, 10))
        if self.updater:
            status.mount_right(Pill(status, "检查更新", lambda: self.updater.check(manual=True), width=91))
            status.mount_right(Pill(status, "更新设置", self.update_menu, width=83))
        body.pack(fill="both", expand=True)
        rail = self.sidebar_rail = tk.Frame(body, bg=SHELL)
        rail.pack(side="left", fill="y", padx=(12, 10), pady=10)
        side = self.sidebar = GlassStrip(rail, 1, backdrop, 0, width=248, content_height=SIDEBAR_HEIGHT)
        side.pack(side="left", fill="y")
        self.sidebar_scrollbar = ttk.Scrollbar(rail, orient="vertical", command=side.yview,
                                               style="Glass.Vertical.TScrollbar")
        side.configure(yscrollcommand=self.sidebar_scrollbar.set)
        side.bind("<Configure>", self.update_sidebar_scrollbar, add=True)

        self.section(side, "星彩闪光警报", 24)
        side.mount(Pill(side, "实时监控", self.toggle_monitor, self.monitor, width=134, primary=True), 16, 43)
        side.mount(Pill(side, "试听", lambda: popup(self.root), width=72), 160, 43)
        count = side.create_text(16, 86, anchor="w", text=self.alert_count_text.get(), fill=MUTED,
                                 font=("Microsoft YaHei UI", 9))
        self.alert_count_text.trace_add("write", lambda *_: side.itemconfigure(count, text=self.alert_count_text.get()))

        alert_items = set(side.find_all())
        side.create_line(16, 98, 232, 98, fill=EDGE)
        side.mount(Pill(side, "开始跟跑 F8", self.sync_follow_run, self.follow_run, width=216), 16, 113)
        follow_item = side.mount(Pill(side, "跟随角色 F9", self.toggle_follow, self.follow, width=216), 16, 151)
        switch = side.mount(Pill(side, "自动切人", self.sync_follow_run, self.auto_switch, width=100), 16, 189)
        shift = side.mount(Pill(side, "自动 shift", self.sync_follow_run, self.auto_shift, width=108), 124, 189)
        self.follow_status_item = side.create_text(16, 235, anchor="w", fill=MUTED,
                                                   font=("Microsoft YaHei UI", 9))
        self.route_button = Pill(side, "沿路线跑", self.choose_driving_route, width=216)
        route_control = side.mount(self.route_button, 16, 250)
        self.follow_admin_item = side.mount(
            Pill(side, "以管理员身份重启助手", self.restart_as_admin, width=216, primary=True), 16, 287)
        side.itemconfigure(self.follow_admin_item, state="hidden")
        for item in (switch, shift, self.follow_status_item, route_control):
            side.addtag_withtag("follow-run-options", item)
        side.itemconfigure("follow-run-options", state="hidden")
        top_items = set(side.find_all())

        self.section(side, "地图与路线", 229, divider=True)
        side.mount(Pill(side, "导入", self.import_named_map, width=64, primary=True), 168, 213)
        side.mount(Pill(side, "全图", self.show_full_map, width=60), 172, 248)
        self.source_choice = Pill(side, self.source_mode, self.toggle_source_choices, width=148, disclosure=False)
        side.mount(self.source_choice, 16, 248)
        self.source_rows = tk.Frame(side, bg=FIELD, highlightthickness=1, highlightbackground=EDGE)
        self.source_rows_item = side.mount(self.source_rows, 16, 286, 216)
        side.itemconfigure(self.source_rows_item, state="hidden")
        above_source_rows = set(side.find_all())

        self.section(side, "奇波扫图", 355, divider=True)
        side.mount(Pill(side, "记录路线", self.toggle_sweep, self.record, width=104), 128, 339)
        side.create_text(16, 390, anchor="w", text="骑乘半径", fill=TEXT, font=("Microsoft YaHei UI", 9))
        self.mount_radius_entry = ttk.Entry(side, textvariable=self.mount_radius_input, justify="right",
                                           style="Glass.TEntry", font=("Microsoft YaHei UI", 9))
        side.mount(self.mount_radius_entry, 97, 374, 58)
        self.mount_radius_entry.bind("<Return>", self.apply_mount_radius)
        self.mount_radius_entry.bind("<KP_Enter>", self.apply_mount_radius)
        side.create_text(161, 390, anchor="w", text="米", fill=MUTED, font=("Microsoft YaHei UI", 9))
        side.mount(Pill(side, "应用", self.apply_mount_radius, width=52), 180, 374)
        side.create_text(16, 419, anchor="w", text=f"每 {SWEEP_INTERVAL_SECONDS} 秒标记覆盖", fill=MUTED,
                         font=("Microsoft YaHei UI", 9))
        self.mount_radius_feedback = side.create_text(232, 419, anchor="e", fill=ACCENT,
                                                      font=("Microsoft YaHei UI", 9))
        self.mount_radius_input.trace_add("write", self.clear_mount_radius_feedback)
        side.mount(Pill(side, "显示覆盖", self.toggle_coverage, self.show_coverage, width=104), 16, 434)
        side.mount(Pill(side, "清除覆盖", self.clear_coverage, foreground=ERROR, width=104), 128, 434)
        above_editor = set(side.find_all())

        self.section(side, "路线编辑", 502, divider=True)
        side.mount(Pill(side, "画线", self.draw_mode, self.drawing, width=104), 16, 521)
        self.color_button = Pill(side, "划线颜色", self.choose_route_color, width=104, swatch=self.color)
        side.mount(self.color_button, 128, 521)
        side.mount(Pill(side, "撤销", self.undo, width=114), 16, 559)
        side.mount(Pill(side, "导出", self.export_menu, width=92), 140, 559)
        side.mount(Pill(side, "保存编辑", self.save_edit, width=114, primary=True), 16, 597)
        side.mount(Pill(side, "保存成图", self.save_current_map, width=92), 140, 597)
        for item in side.find_all():
            if item not in top_items:
                side.addtag_withtag("below-follow-run", item)
            if item not in above_source_rows:
                side.addtag_withtag("below-map-sources", item)
        side.move("below-map-sources", 0, -38)
        if self.native_map:
            for item in top_items - alert_items:
                if item != follow_item:
                    side.itemconfigure(item, state="hidden")
        elif self.routes_only:
            for item in (top_items - alert_items) | (above_editor - above_source_rows):
                side.itemconfigure(item, state="hidden")
            for item in above_source_rows - top_items:
                side.move(item, 0, -105)
            for item in set(side.find_all()) - above_editor:
                side.move(item, 0, -253)
            side.content_height -= 253
        self.update_source_choices()

        self.canvas = tk.Canvas(body, bg=SHELL, highlightthickness=0)
        self.canvas.pack(side="left", fill="both", expand=True, padx=(0, 12), pady=10)
        self.stage_item = self.canvas.create_image(0, 0, anchor="nw")
        self.map_item = self.canvas.create_image(0, 0, anchor="nw")
        self.coverage_range_outline = self.canvas.create_oval(0, 0, 0, 0, outline="#102A30", width=5, state="hidden")
        self.coverage_range_item = self.canvas.create_oval(0, 0, 0, 0, outline="#81F1E5", width=2, state="hidden")
        self.stroke_outline = self.canvas.create_line(0, 0, 0, 0, width=9, capstyle="round",
                                                      joinstyle="round", state="hidden")
        self.stroke_item = self.canvas.create_line(0, 0, 0, 0, width=5, capstyle="round",
                                                   joinstyle="round", state="hidden")
        self.marker_item = self.canvas.create_image(0, 0, state="hidden", tags=("player",))
        self.rim_item = self.canvas.create_image(0, 0, anchor="nw")
        self.scale_item = self.canvas.create_image(0, 0, anchor="nw")
        self.scale_text = self.canvas.create_text(0, 0, fill=TEXT, anchor="w", font=("Microsoft YaHei UI", 8))
        self.scale_rule = self.canvas.create_line(0, 0, 0, 0, fill=ACCENT, width=2)
        self.canvas.bind("<Configure>", lambda event: self.invalidate())
        self.canvas.bind("<MouseWheel>", self.zoom_at_mouse)
        self.canvas.bind("<Motion>", self.floating_cursor)
        for number in (1, 3):
            self.canvas.bind(f"<ButtonPress-{number}>", self.mouse_down)
            self.canvas.bind(f"<B{number}-Motion>", self.mouse_drag)
            self.canvas.bind(f"<ButtonRelease-{number}>", self.mouse_up)
        dot = status.create_oval(15, 12, 23, 20, fill=ATTENTION, outline="")
        position = status.create_text(31, 16, text=self.position_text.get(), anchor="w", fill=TEXT,
                                      font=("Microsoft YaHei UI", 10, "bold"))
        notice = status.create_text(31, 33, text=self.notice.get(), anchor="w", fill=MUTED,
                                    font=("Microsoft YaHei UI", 9))
        if self.updater:
            def fit_status(event):
                for item in (notice, position):
                    status.itemconfigure(item, width=max(1, event.width - 238))

            status.bind("<Configure>", fit_status, add=True)
        def update_position(*_):
            status.itemconfigure(position, text=self.position_text.get())
            status.itemconfigure(dot, fill=ACCENT if self.latest.position else ATTENTION)

        self.position_text.trace_add("write", update_position)
        self.notice.trace_add("write", lambda *_: status.itemconfigure(notice, text=self.notice.get()))
        root.bind("<Control-z>", self.undo)
        root.bind("<Control-s>", lambda event: self.save_edit())
        if not self.connected or (self.routes_only and not self.native_map):
            root.bind("<F12>", lambda _event: self.toggle_floating_map())

    @staticmethod
    def section(side, title, y, divider=False):
        if divider:
            side.create_line(16, y-19, 232, y-19, fill=EDGE)
        side.create_text(16, y, text=title, anchor="w", fill=TEXT, font=("Microsoft YaHei UI", 10, "bold"))

    def update_sidebar_scrollbar(self, _event=None):
        if self.sidebar.winfo_height() < self.sidebar.content_height:
            self.sidebar_scrollbar.pack(side="right", fill="y")
        else:
            self.sidebar_scrollbar.pack_forget()

    def toggle_sidebar(self):
        self.sidebar_visible = not self.sidebar_visible
        self.update_map_layout()
        self.sidebar_toggle.label = "收起侧栏" if self.sidebar_visible else "展开侧栏"
        self.sidebar_toggle.focus_set()

    def update_map_layout(self):
        if self.map_only:
            self.sidebar_rail.pack_forget()
            self.canvas.pack_configure(padx=0, pady=0)
        elif self.sidebar_visible:
            self.sidebar_rail.pack(before=self.canvas, side="left", fill="y", padx=(12, 10), pady=10)
            self.canvas.pack_configure(padx=(0, 12), pady=10)
        else:
            self.sidebar_rail.pack_forget()
            self.canvas.pack_configure(padx=12, pady=10)

    @property
    def map_only(self):
        return self.floating_restore is not None

    def apply_map_layout(self):
        if self.map_only:
            self.top_bar.pack_forget()
            self.status_bar.pack_forget()
        elif not self.top_bar.winfo_manager():
            self.top_bar.pack(before=self.body, fill="x", padx=12, pady=(10, 0))
            self.status_bar.pack(before=self.body, side="bottom", fill="x", padx=12, pady=(0, 10))
        self.update_map_layout()
        for item in (self.stage_item, self.rim_item):
            self.canvas.itemconfigure(item, state="hidden" if self.map_only else "normal")
        self.canvas.focus_set()
        self.invalidate()

    def toggle_floating_map(self):
        root = self.root
        remembered_origin = None
        self.floating_drag = None
        self.stroke = self.last_point = None
        if self.floating_restore is not None:
            self.floating_geometry = root.winfo_width(), root.winfo_height(), window_origin(root)
            geometry, minimum, topmost, window_state = self.floating_restore
            self.floating_restore = None
            self.floating_active.clear()
            root.minsize(*minimum)
            root.attributes("-topmost", topmost)
        else:
            self.floating_restore = root.geometry(), root.minsize(), root.attributes("-topmost"), root.state()
            width, height = root.winfo_screenwidth(), root.winfo_screenheight()
            client = visible_client(find_game_window())
            hud_size = round(246 * min(client[2] / 2560, client[3] / 1440)) if client else 0
            limit = min(width - 48, height - 90)
            minimum = min(limit, max(310, hud_size + 24))
            size = min(limit, max(380, minimum, round(height * .28)))
            if root.state() != "normal":
                root.state("normal")
            root.minsize(minimum, minimum)
            root.attributes("-topmost", True)
            self.floating_active.set()
            if self.floating_geometry is None:
                geometry = f"{size}x{size}+{max(0, width - size - 32)}+115"
            else:
                saved_width, saved_height, remembered_origin = self.floating_geometry
                geometry = f"{max(saved_width, minimum)}x{max(saved_height, minimum)}"
            window_state = "normal"
        root.withdraw()
        root.overrideredirect(self.map_only)
        self.canvas.configure(cursor="" if self.map_only or not self.drawing.get() else "crosshair")
        self.apply_map_layout()
        root.update_idletasks()
        root.geometry(geometry)
        root.deiconify()
        if window_state != "normal":
            root.state(window_state)
        if remembered_origin is not None:
            root.update_idletasks()
            move_window(root, *remembered_origin)
        return "break"

    def check_updates(self):
        self.updater.check()
        self.update_job = self.root.after(CHECK_INTERVAL_MS, self.check_updates)

    def update_menu(self):
        enabled = "关闭后台检查" if self.updater.automatic else "开启后台检查"
        self.menu((("设置 Gitee 镜像", self.set_update_repository),
                   (enabled, lambda: self.configure_updates(self.updater.repository, not self.updater.automatic))))

    def set_update_repository(self):
        repository = simpledialog.askstring("更新来源", "输入 Gitee 仓库地址，留空使用 GitHub。",
                                            initialvalue=self.updater.repository, parent=self.root)
        if repository is not None:
            self.configure_updates(repository, self.updater.automatic)

    def configure_updates(self, repository, automatic):
        try:
            self.updater.configure(repository, automatic)
        except (OSError, ValueError) as error:
            self.notice.set(str(error))
            return
        self.update_offer = None
        provider = "Gitee" if self.updater.repository else "GitHub"
        self.notice.set(f"{provider} · 后台检查{'已开启' if automatic else '已关闭'}")
        self.updater.check()

    def confirm_update(self):
        if self.update_offer is None or self.map_only or self.root.state() not in ("normal", "zoomed"):
            return
        repository, update, manual = self.update_offer
        self.update_offer = None
        offer_key = (repository, update.version)
        if repository != self.updater.repository or self.updater.installing:
            return
        if not manual and offer_key == self.declined_update:
            return
        if messagebox.askyesno("检查更新", f"发现新版 {update.version}（当前 v{VERSION}）。\n\n"
                               "现在下载并更新吗？更新完成后会自动重启助手。",
                               default=messagebox.NO, parent=self.root):
            self.updater.install(update)
        else:
            self.declined_update = offer_key
            self.notice.set(f"已暂缓更新到 {update.version}")

    def dock(self):
        self.root.attributes("-topmost", self.docked.get())
        if self.docked.get():
            width = min(790, self.root.winfo_screenwidth())
            height = min(790, self.root.winfo_screenheight() - 80)
            self.root.geometry(f"{width}x{height}-12+110")
        else:
            self.root.geometry("1190x850")

    def toggle_monitor(self):
        self.options["monitor"] = self.monitor.get()
        self.notice.set("星彩／闪光监控已开启" if self.monitor.get() else "星彩／闪光监控已关闭")

    def load_alert_count(self):
        try:
            saved = read_json(self.alert_file)
        except (OSError, ValueError):
            return 0
        if isinstance(saved, dict) and saved.get("day") == self.alert_day:
            count = saved.get("count")
            if type(count) is int and count >= 0:
                return count
        self.alert_dirty = True
        return 0

    def show_capture_count(self):
        self.alert_count_text.set(f"今日捕捉 · 特殊奇波 {self.alert_count} 只")

    def roll_alert_day(self, day):
        if day != self.alert_day:
            self.alert_day, self.alert_count = day, 0
            self.alert_dirty = True
            self.show_capture_count()

    def save_alert_count(self):
        if self.alert_dirty:
            try:
                atomic_json(self.alert_file, {"day": self.alert_day, "count": self.alert_count})
            except OSError:
                return
            self.alert_dirty = False

    def on_alert(self, detected_at):
        self.route_driver.cancel("发现星彩／闪光，已停车")
        self.roll_alert_day(capture_day())
        if capture_day(detected_at) == self.alert_day:
            self.alert_count += 1
            self.show_capture_count()
            self.alert_dirty = True
            self.save_alert_count()
        self.notice.set(f"发现星彩／闪光标志 · {detected_at.astimezone():%H:%M:%S}")
        popup(self.root)

    def update_follow_run_panel(self):
        expanded = self.follow_run.get()
        enabled = expanded and (self.auto_switch.get() or self.auto_shift.get())
        driving = self.route_pending
        needs_admin = expanded and not driving and (self.route_requires_admin or
                                                      (enabled and self.auto_key_status == NEEDS_ELEVATION))
        if driving:
            words = self.route_status or "正在准备路线"
        elif needs_admin:
            words = FOLLOW_RUN_STATUS[NEEDS_ELEVATION]
        elif self.drive_selection and self.drive_selection[:2] == (self.region, self.source_mode):
            words = "路线已选 · 用 F8 重新开启跟跑"
        else:
            words = FOLLOW_RUN_STATUS.get(self.auto_key_status, "正在检查游戏窗口") if enabled else "选择要启用的跟跑操作"
        self.route_button.label = "停止沿线跑" if driving else "沿路线跑"
        self.route_button.paint()
        self.sidebar.itemconfigure(self.follow_status_item, text=words, fill=ATTENTION if needs_admin else MUTED)
        self.sidebar.itemconfigure("follow-run-options", state="normal" if expanded else "hidden")
        self.sidebar.itemconfigure(self.follow_admin_item, state="normal" if needs_admin else "hidden")
        height = (FOLLOW_RUN_OPTIONS_HEIGHT if expanded else 0) + (FOLLOW_RUN_ADMIN_HEIGHT if needs_admin else 0)
        if height != self.follow_run_height:
            self.sidebar.move("below-follow-run", 0, height - self.follow_run_height)
            self.follow_run_height = height
            self.layout_sidebar()

    def layout_sidebar(self):
        base_height = SIDEBAR_HEIGHT - 253 if self.routes_only and not self.native_map else SIDEBAR_HEIGHT
        self.sidebar.content_height = base_height + self.follow_run_height + self.map_sources_height
        self.sidebar.paint()
        self.update_sidebar_scrollbar()

    def sync_follow_run(self, stop_reason="跟跑已停止"):
        active = self.follow_run.get()
        if not active:
            self.route_driver.cancel(stop_reason)
            self.route_requires_admin = False
        guard = self.route_driver.auxiliary_ready if active and self.route_pending else None
        self.autokeys.configure(switch=active and self.auto_switch.get(), shift=active and self.auto_shift.get(), guard=guard)
        self.update_follow_run_panel()
        if not active:
            self.notice.set(stop_reason)

    def choose_driving_route(self):
        if self.route_pending:
            self.route_driver.cancel("已停止沿线跑")
            return
        if not self.connected:
            self.notice.set("离线模式无法沿路线跑")
            return
        try:
            tracks = self.driving_tracks()
        except ValueError as error:
            self.notice.set(str(error))
            return
        if not tracks:
            self.notice.set("当前地图没有路线坐标 · 请选择预设路线或先画线")
            return
        if len(tracks) == 1:
            self.select_driving_track(tracks[0]["id"])
            return
        position = self.latest.position
        choices = []
        for index, track in enumerate(tracks, 1):
            points = track["points"]
            name = f"路线 {index}"
            if position and position[0] == self.region:
                distance = math.dist(position[1:], points[0]) * MAP_SCALE[self.region]
                name += f" · 起点距当前 {distance:.0f} 米"
            choices.append((name, lambda track_id=track["id"]: self.select_driving_track(track_id)))
        self.menu(choices)

    def select_driving_track(self, track_id):
        self.drive_selection = self.region, self.source_mode, track_id
        self.update_follow_run_panel()
        self.notice.set("路线已选 · 到起点切回游戏后，用 F8 重新开启跟跑")

    def driving_tracks(self):
        try:
            tracks = list(self.visible_routes())
            for layer in self.visible_overlays():
                tracks.extend(overlay_tracks(layer))
            return [track for track in tracks if len({tuple(point) for point in track["points"]}) >= 2]
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("地图中的路线坐标不可用") from error

    def driving_target(self, tracks):
        if self.drive_selection and self.drive_selection[:2] == (self.region, self.source_mode):
            picked = next((track for track in tracks if track["id"] == self.drive_selection[2]), None)
            if picked is not None:
                return picked
        if len(tracks) == 1:
            return tracks[0]
        position = self.latest.position
        if position is None or position[0] != self.region:
            raise ValueError("等待本区域定位后再开启跟跑")
        ranked = sorted(tracks, key=lambda track: math.dist(position[1:], track["points"][0]))
        closest, other = (math.dist(position[1:], track["points"][0]) * MAP_SCALE[self.region] for track in ranked[:2])
        if closest > START_RADIUS:
            raise ValueError(f"请到路线起点 {START_RADIUS:g} 米内再开启跟跑")
        if other <= START_RADIUS and other - closest < 1:
            raise ValueError("附近有多个路线起点 · 请先选一条路线")
        return ranked[0]

    def start_follow_from_hotkey(self):
        if not self.connected:
            return
        permission = self.autokeys.game_status()
        self.follow_run.set(True)
        self.auto_switch.set(True)
        self.auto_shift.set(True)
        self.route_requires_admin = permission == NEEDS_ELEVATION
        if self.drawing.get():
            self.drawing.set(False)
            self.draw_mode()
        if not self.follow.get():
            self.follow.set(True)
            self.follow_view_changed = True
        self.follow_player()
        notice = "已按 F8 开启跟随、切人和 Shift"
        try:
            if self.route_requires_admin:
                notice = "已按 F8 开启 · 请以管理员身份重启助手"
            elif permission is not None:
                notice = f"已按 F8 开启 · {FOLLOW_RUN_STATUS[permission]}"
            elif not self.route_pending:
                tracks = self.driving_tracks()
                if tracks:
                    track = self.driving_target(tracks)
                    self.autokeys.configure(switch=False, shift=False)
                    self.route_pending = self.route_driver.start(self.region, track["points"], MAP_SCALE[self.region])
                    if self.route_pending:
                        self.route_status = "正在校准 · 随后启用切人与 Shift"
                        notice = "已按 F8 启动沿线跑 · 再按 F8 停止"
        except ValueError as error:
            notice = f"已按 F8 开启 · {error}"
        self.sync_follow_run()
        self.notice.set(notice)

    def stop_follow_from_hotkey(self):
        self.follow.set(False)
        self.follow_run.set(False)
        self.sync_follow_run("已按 F8 停止")

    def finish_driving_route(self, reason):
        self.route_pending = False
        self.follow_run.set(False)
        self.route_status = ""
        self.sync_follow_run()
        self.notice.set(reason)

    def restart_as_admin(self):
        try:
            self.save_alert_count()
            self.save_sweep()
        except OSError as error:
            self.notice.set(f"保存记录失败 · {error}")
            return
        if not LAUNCHER.is_file() or not launch_as_admin(LAUNCHER, list2cmdline(sys.argv[1:])):
            self.notice.set("管理员启动未完成 · 可以重试")
            return
        self.close()

    def draw_mode(self):
        self.canvas.configure(cursor="crosshair" if self.drawing.get() else "")
        if self.drawing.get():
            self.follow.set(False)
            self.set_source(DRAFT_MAP)
            self.notice.set("左键拖动画线 · 右键平移 · Ctrl+Z 撤销上一笔")
        self.invalidate()

    def choose_route_color(self):
        selected = RouteColorDialog(self.root, self.color).show()
        if selected is not None:
            self.color = self.color_button.swatch = selected
            self.invalidate()
            self.notice.set(f"划线颜色已设为 {selected}")

    def save_routes(self):
        atomic_json(self.save_file, {"version": 1, "drawings": self.routes, "overlays": self.overlays,
                                     "drafts": self.drafts,
                                     "startup_region": self.startup_region, "startup_map": self.startup_map,
                                     "named_maps": {name: str(path) for name, path in self.named_maps.items()}})

    def update_source_choices(self):
        self.cancel_map_rename()
        for widget in self.source_rows.winfo_children():
            widget.destroy()
        self.source_buttons = {}
        groups = (tuple(name for name, region in self.base_maps.items() if region in self.base),
                  (SAVED_LINES, *(name for name, (region, path) in PRESETS.items()
                                  if region in self.base and (self.has_builtin_routes(name) or path.is_file() or
                                      (APP_DIR / "presets" / f"{region}.json").is_file()))),
                  tuple(self.named_maps), (IMPORT_IMAGE, IMPORT_COORDS))
        for group in filter(None, groups):
            if self.source_buttons:
                tk.Frame(self.source_rows, bg=EDGE, height=1).pack(fill="x", padx=8, pady=3)
            for name in group:
                row = tk.Frame(self.source_rows, bg=FIELD)
                row.pack(fill="x")
                bar = tk.Frame(row, bg=FIELD)
                bar.pack(fill="x")
                button = ttk.Button(bar, text=name.removeprefix(NAMED_MAP_PREFIX), style="MapSource.TButton",
                                    command=lambda name=name: self.select_source(name))
                if name in self.named_maps:
                    remove = ttk.Button(bar, text="×", style="MapRemove.TButton",
                                        command=lambda name=name: self.delete_map(name))
                    remove.grid(row=0, column=1, padx=(2, 4))
                    remove.bind("<MouseWheel>", self.sidebar.scroll)
                    for gesture in ("<Double-Button-1>", "<F2>"):
                        button.bind(gesture, lambda event, name=name: self.edit_map_name(name, event.widget))
                bar.columnconfigure(0, weight=1)
                button.grid(row=0, column=0, sticky="ew")
                bar.rowconfigure(0, minsize=button.winfo_reqheight())
                button.bind("<MouseWheel>", self.sidebar.scroll)
                self.source_buttons[name] = button
        self.show_selected_source()
        if self.map_sources_expanded:
            self.layout_source_choices()

    def show_selected_source(self):
        base = next(name for name, region in self.base_maps.items() if region == self.region)
        selected = base if self.source_mode in (BASE_ONLY, DRAFT_MAP) else self.source_mode
        if self.source_mode == DRAFT_MAP:
            title = "路线网格 · 草稿" if self.routes_only else "原图 · 草稿"
        else:
            title = selected.removeprefix(NAMED_MAP_PREFIX)
        self.source_choice.label = title
        self.source_choice.paint()
        for name, button in self.source_buttons.items():
            button.state(("alternate" if name == selected else "!alternate",))

    def toggle_source_choices(self):
        self.map_sources_expanded = not self.map_sources_expanded
        self.source_choice.disclosure = self.map_sources_expanded
        if not self.map_sources_expanded:
            self.cancel_map_rename()
        self.layout_source_choices()

    def layout_source_choices(self):
        height = 0
        if self.map_sources_expanded:
            self.source_rows.update_idletasks()
            height = self.source_rows.winfo_reqheight() + 8
        self.sidebar.itemconfigure(self.source_rows_item, state="normal" if height else "hidden")
        self.sidebar.move("below-map-sources", 0, height - self.map_sources_height)
        self.map_sources_height = height
        self.layout_sidebar()

    def cancel_map_rename(self, event=None):
        if self.rename_editor is not None:
            self.rename_editor.destroy()
            self.rename_button.grid()
            if event is not None:
                self.rename_button.focus_set()
                self.notice.set("已取消改名")
            self.rename_editor = None
            self.rename_button = None
        return "break"

    def edit_map_name(self, label, button):
        self.cancel_map_rename()
        self.rename_button = button
        button.grid_remove()
        entry = self.rename_editor = ttk.Entry(button.master, style="Glass.TEntry", width=1,
                                               font=("Microsoft YaHei UI", 9))
        entry.grid(row=0, column=0, sticky="ew")
        entry.insert(0, label.removeprefix(NAMED_MAP_PREFIX))
        for key in ("<Return>", "<KP_Enter>"):
            entry.bind(key, lambda event: self.rename_map(label, entry))
        entry.bind("<Escape>", self.cancel_map_rename)
        entry.bind("<MouseWheel>", self.sidebar.scroll)
        entry.focus_set()
        entry.selection_range(0, "end")
        self.notice.set("输入地图名称 · 回车保存 · Esc 取消")
        return "break"

    def rename_map(self, label, entry):
        title = entry.get().strip()
        renamed = f"{NAMED_MAP_PREFIX}{title}"
        if not title or any(ord(char) < 32 for char in title):
            entry.state(("invalid",))
            self.notice.set("请输入一行地图名称")
            return
        if any(name != label and name.casefold() == renamed.casefold() for name in self.named_maps):
            entry.state(("invalid",))
            self.notice.set("这个地图名称已存在，请换一个")
            return
        if renamed != label:
            previous = self.named_maps, self.startup_map
            self.named_maps = {renamed if name == label else name: path for name, path in self.named_maps.items()}
            if self.startup_map == label:
                self.startup_map = renamed
            try:
                self.save_routes()
            except OSError as error:
                self.named_maps, self.startup_map = previous
                self.notice.set(f"地图改名失败 · {error}")
                return
            if self.source_mode == label:
                self.source_mode = renamed
            if self.drive_selection and self.drive_selection[1] == label:
                region, _, track_id = self.drive_selection
                self.drive_selection = region, renamed, track_id
            self.notice.set(f"地图已改名为 {title}")
        else:
            self.notice.set("已保留原地图名称")
        self.update_source_choices()
        self.source_buttons[renamed].focus_set()

    def delete_map(self, label):
        if label not in self.named_maps:
            return
        title = label.removeprefix(NAMED_MAP_PREFIX)
        if not messagebox.askyesno("删除地图", f"从地图列表删除「{title}」？\n保存的 PNG 文件会留在原位置。",
                                   parent=self.root):
            return
        previous = self.named_maps, self.startup_map
        self.named_maps = {name: path for name, path in self.named_maps.items() if name != label}
        if self.startup_map == label:
            self.startup_map = BASE_ONLY
        try:
            self.save_routes()
        except OSError as error:
            self.named_maps, self.startup_map = previous
            self.notice.set(f"删除地图失败 · {error}")
            return
        if self.source_mode == label:
            self.set_source(BASE_ONLY)
        if self.drive_selection and self.drive_selection[1] == label:
            self.drive_selection = None
            self.update_follow_run_panel()
        self.update_source_choices()
        self.notice.set(f"已从地图列表删除「{title}」")

    def has_builtin_routes(self, name):
        if name not in PRESETS:
            return False
        region = PRESETS[name][0]
        return region in self.base and bool(self.preset_routes.get(name))

    def preset_ready(self):
        name = self.source_mode
        return name not in PRESETS or self.has_builtin_routes(name) or name in self.preset_layers

    def save_edit(self):
        if self.source_mode == DRAFT_MAP:
            self.save_current_map(set_default=True)
            return
        if not self.preset_ready():
            self.notice.set("路线图正在对齐，完成后再保存")
            return
        previous = self.startup_region, self.startup_map
        self.startup_region = self.region
        if self.named_view is not None or self.source_mode == BASE_ONLY or self.has_builtin_routes(self.source_mode):
            self.startup_map = self.source_mode
        else:
            self.startup_map = None
        try:
            if self.named_view is not None:
                routes, overlays = self.visible_routes(), self.visible_overlays()
                save_route_png(self.named_maps[self.startup_map], self.map_image(HD_SIZE, include_sweep=False),
                               self.region, routes, overlays)
                self.named_view = self.region, list(routes), list(overlays)
            preset = self.preset_layers.get(self.source_mode)
            if preset is None or not self.merge_route_assets({}, {self.region: [preset]}):
                self.save_routes()
        except (OSError, ValueError) as error:
            self.startup_region, self.startup_map = previous
            messagebox.showerror("保存编辑失败", str(error), parent=self.root)
            return
        self.invalidate()
        self.notice.set(f"已保存 {REGIONS[self.region]} 的路线 · 下次默认打开")

    def set_source(self, name):
        if name != self.source_mode:
            self.route_driver.cancel("已切换地图 · 沿线跑停止")
        if name != DRAFT_MAP and self.drawing.get():
            self.drawing.set(False)
            self.canvas.configure(cursor="")
            self.stroke = self.last_point = None
        self.named_view = None
        self.source_mode = name
        self.show_selected_source()
        self.invalidate()

    def select_source(self, name):
        self.cancel_map_rename()
        if name == IMPORT_IMAGE:
            self.import_named_map()
        elif name == IMPORT_COORDS:
            self.import_coordinates()
        elif name in self.named_maps:
            self.open_named_map(name)
        elif name in self.base_maps:
            self.show_route_region(self.base_maps[name], BASE_ONLY)
        elif name in PRESETS:
            region, path = PRESETS[name]
            self.show_route_region(region, name)
            if self.has_builtin_routes(name):
                self.notice.set(f"已打开内置路线 · {name}")
                return
            if name not in self.preset_layers:
                bundled = APP_DIR / "presets" / f"{region}.json"
                if bundled.is_file():
                    try:
                        self.preset_layers[name] = repair_route_layer(read_json(bundled))
                    except (ValueError, OSError, cv2.error) as error:
                        self.set_source(SAVED_LINES)
                        self.notice.set(f"预设路线无法打开 · {error}")
                elif path.is_file():
                    self.prepare_picture(path, preset=name)
                else:
                    self.set_source(SAVED_LINES)
                    self.notice.set("原路线图片已移动，显示已保存的路线")
        else:
            self.set_source(name)

    def check_map_region(self):
        preset = PRESETS.get(self.source_mode)
        bound_region = self.named_view[0] if self.named_view is not None else (preset[0] if preset else None)
        if bound_region is not None and bound_region != self.region:
            self.set_source(BASE_ONLY)

    def reset_view(self):
        self.zoom = 1.
        self.center[:] = MAP_SIZE / 2
        self.follow_offset[:] = 0
        self.follow_view_changed = False
        self.invalidate()

    def show_full_map(self):
        self.follow.set(False)
        self.reset_view()
        self.notice.set("已显示全图 · 跟随已暂停")

    def toggle_follow(self):
        self.follow_view_changed = self.follow.get()
        self.follow_player()
        self.notice.set("已开启跟随角色" if self.follow.get() else "已暂停跟随 · 地图和指针已固定")

    def follow_player(self):
        if not self.follow.get():
            return
        self.display_fix = self.last_fix
        self.display_heading = self.last_heading
        if self.last_point is None and self.display_fix and self.display_fix.position:
            region, x, y = self.display_fix.position
            if self.region != region:
                self.region = region
                self.check_map_region()
                self.show_selected_source()
                self.follow_offset[:] = 0
                self.follow_view_changed = False
            player = np.array([x, y])
            offset = self.center - player if self.follow_view_changed else self.follow_offset
            width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
            half_view = np.array([width, height]) / 2 - self.map_inset
            visible = (np.abs(offset) * self.view_scale(width, height) < half_view).all()
            self.follow_offset[:] = offset if visible else 0
            self.follow_view_changed = False
            self.center[:] = player + self.follow_offset
        self.invalidate()

    def world(self, x, y):
        return (np.array([x, y]) - self.origin) / self.scale

    @property
    def map_inset(self):
        return 0 if self.map_only else MAP_INSET

    def view_scale(self, width, height):
        span = max(width, height) if self.map_only else min(width, height) - 2 * MAP_INSET
        return max(1, span) * self.zoom / MAP_SIZE

    def view_center(self, width, height, scale):
        if not self.map_only:
            return self.center
        half_span = np.array([width, height]) / (2 * scale)
        return np.clip(self.center, half_span, MAP_SIZE - half_span)

    def zoom_at_mouse(self, event):
        zoom = min(20., max(1., self.zoom * ZOOM_STEP ** (event.delta / 120)))
        if zoom == self.zoom:
            return "break"
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        old_scale = self.view_scale(width, height)
        center = self.view_center(width, height, old_scale)
        self.zoom = zoom
        offset = np.array([event.x - width / 2, event.y - height / 2])
        new_scale = self.view_scale(width, height)
        self.center[:] = center + offset * (1 / old_scale - 1 / new_scale)
        if self.follow.get():
            self.follow_view_changed = True
            self.follow_player()
        self.invalidate()
        return "break"

    def floating_edges(self, event):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        x = -1 if event.x < FLOAT_RESIZE_EDGE else int(event.x >= width - FLOAT_RESIZE_EDGE)
        y = -1 if event.y < FLOAT_RESIZE_EDGE else int(event.y >= height - FLOAT_RESIZE_EDGE)
        return x, y

    def floating_cursor(self, event):
        if self.map_only and self.floating_drag is None:
            x, y = self.floating_edges(event)
            cursor = ("size_nw_se" if x == y else "size_ne_sw") if x and y else (
                "size_we" if x else "size_ns" if y else "")
            self.canvas.configure(cursor=cursor)

    def mouse_down(self, event):
        if self.map_only and event.num == 1:
            self.floating_drag = ((event.x_root, event.y_root), window_origin(self.root),
                                  (self.root.winfo_width(), self.root.winfo_height()), self.floating_edges(event))
            return "break"
        self.last_point = np.array([event.x, event.y])
        if self.drawing.get() and event.num == 1:
            location = self.world(event.x, event.y)
            if ((0 <= location) & (location < MAP_SIZE)).all():
                self.follow.set(False)
                self.stroke = [location]

    def mouse_drag(self, event):
        if self.floating_drag is not None:
            (start_x, start_y), (left, top), (width, height), (edge_x, edge_y) = self.floating_drag
            dx, dy = event.x_root - start_x, event.y_root - start_y
            if not (edge_x or edge_y):
                move_window(self.root, left + dx, top + dy)
            else:
                min_width, min_height = self.root.minsize()
                new_width = max(min_width, width + edge_x * dx)
                new_height = max(min_height, height + edge_y * dy)
                move_window(self.root, left + (width - new_width if edge_x == -1 else 0),
                            top + (height - new_height if edge_y == -1 else 0), (new_width, new_height))
            return "break"
        current = np.array([event.x, event.y])
        if self.stroke is not None:
            point = self.world(event.x, event.y)
            if ((0 <= point) & (point < MAP_SIZE)).all() and math.dist(point, self.stroke[-1]) > 7:
                self.stroke.append(point)
        elif self.last_point is not None:
            width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
            scale = self.view_scale(width, height)
            self.center[:] = self.view_center(width, height, scale) - (current - self.last_point) / scale
            self.follow_view_changed = self.follow.get()
        self.last_point = current
        self.invalidate()

    def mouse_up(self, event):
        if self.floating_drag is not None and event.num == 1:
            self.floating_drag = None
            return "break"
        if self.stroke is not None and len(self.stroke) >= 2:
            points = cv2.approxPolyDP(np.float32(self.stroke), 5, False).reshape(-1, 2)
            if len(points) >= 2:
                lines = self.drafts.setdefault(self.region, [])
                lines.append(make_route(points, self.color))
                try:
                    self.save_routes()
                except OSError as error:
                    lines.pop()
                    self.notice.set(f"保存手绘路线失败 · {error}")
                else:
                    self.notice.set("已记录这一笔 · Ctrl+Z 可撤销")
        self.stroke = self.last_point = None
        self.follow_player()
        self.invalidate()

    def invalidate(self):
        self.needs_redraw = True
        if self.redraw_job is None and not self.stop.is_set():
            self.redraw_job = self.root.after(MAP_REDRAW_DELAY_MS, self.flush_redraw)

    def flush_redraw(self):
        self.redraw_job = None
        if self.needs_redraw and not self.stop.is_set():
            self.redraw()

    def undo(self, event=None):
        if event is not None and isinstance(event.widget, (tk.Entry, ttk.Entry, tk.Text)):
            return
        lines = self.drafts.get(self.region) if self.source_mode == DRAFT_MAP else None
        if lines:
            route = lines.pop()
            try:
                self.save_routes()
            except OSError as error:
                lines.append(route)
                self.notice.set(f"撤销失败 · {error}")
            else:
                self.notice.set("已撤销上一笔")
                self.invalidate()
        else:
            self.notice.set("当前画布没有可撤销的笔画")
        return "break"

    def menu(self, entries):
        menu = tk.Menu(self.root, tearoff=False)
        for name, command in entries:
            menu.add_command(label=name, command=command)
        menu.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())

    def export_menu(self):
        self.menu((("全部路线 JSON", self.export_routes), ("当前地图 PNG", self.export_map)))

    def merge_route_assets(self, routes, overlays):
        previous = self.routes, self.overlays
        merged_routes, merged_overlays = self.routes.copy(), self.overlays.copy()
        added = 0
        for source, target in ((routes, merged_routes), (overlays, merged_overlays)):
            for region in source:
                target[region] = list(target.get(region, ()))
            added += merge_by_id(target, source)
        if added:
            self.routes, self.overlays = merged_routes, merged_overlays
            try:
                self.save_routes()
            except OSError:
                self.routes, self.overlays = previous
                raise
        return added

    def import_coordinates(self):
        name = filedialog.askopenfilename(filetypes=(("路线和坐标", "*.json *.csv *.txt"),))
        if not name:
            return
        try:
            routes, overlays = coordinate_import(Path(name), self.region)
            self.merge_route_assets(routes, overlays)
            self.set_source(SAVED_LINES)
            self.invalidate()
            self.notice.set("已导入坐标与路线")
        except (ValueError, TypeError, KeyError, OSError) as error:
            messagebox.showerror("导入失败", str(error))

    def import_named_map(self):
        if self.named_import_pending:
            self.notice.set("正在处理当前导入的路线图")
            return
        folder = str(self.image_folder) if self.image_folder and self.image_folder.is_dir() else ""
        name = filedialog.askopenfilename(
            parent=self.root,
            title="选择路线图片",
            initialdir=folder,
            filetypes=(("图片文件", ("*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp")), ("所有文件", "*.*")),
        )
        if not name:
            return
        path = Path(name)
        self.image_folder = path.parent
        self.named_import_pending = True
        self.prepare_picture(path)

    def prepare_picture(self, path, preset=None):
        self.notice.set("正在识别并重绘路线…")

        def prepare():
            try:
                embedded = read_route_png(path) if not preset else None
                if embedded is not None:
                    region, routes, layers = embedded
                    if region not in self.base:
                        raise ValueError("这张路线图对应的地图尚未下载。")
                    try:
                        embedded = region, routes, [repair_route_layer(layer) for layer in layers]
                    except RouteGapError:
                        if all(layer["traced"] for layer in layers):
                            raise
                    else:
                        self.events.put(("named-map", (path.stem, *embedded)))
                        return
                bases = {PRESETS[preset][0]: self.base[PRESETS[preset][0]]} if preset else self.base
                maps = {region: cv2.cvtColor(np.asarray(image), cv2.COLOR_RGBA2BGR) for region, image in bases.items()}
                region, layer, _ = import_image(path, maps)
                if preset:
                    self.events.put(("preset", (preset, layer)))
                else:
                    self.events.put(("named-map", (path.stem, region, [], [layer])))
            except (ValueError, OSError, KeyError, cv2.error, Image.DecompressionBombError) as error:
                self.events.put(("import-error" if preset else "named-map-error", str(error)))

        Thread(target=prepare, daemon=True).start()

    def save_named_map(self, result):
        stem, region, routes, overlays = result
        try:
            self.save_map_snapshot((f"{stem}-路线", region, routes, overlays))
        finally:
            self.named_import_pending = False

    def save_map_snapshot(self, result, *, set_default=False, finish_draft=False):
        stem, region, routes, overlays = result
        try:
            name = filedialog.asksaveasfilename(
                parent=self.root, title="给新路线图取名并保存", defaultextension=".png",
                initialdir=str(self.image_folder) if self.image_folder else "",
                initialfile=f"{stem}.png", filetypes=(("PNG 路线图", "*.png"),))
            if not name:
                self.notice.set("已取消保存新路线图")
                return
            path = Path(name)
            image = self.terrain_image(region, HD_SIZE, overlays)
            self.paint_routes(image, routes, overlays=overlays)
            save_route_png(path, image, region, routes, overlays)
        except (ValueError, OSError) as error:
            self.notice.set("路线图保存失败")
            messagebox.showerror("保存路线图失败", str(error), parent=self.root)
            return

        base_label = f"{NAMED_MAP_PREFIX}{path.stem}"
        label = next((label for label, existing in self.named_maps.items() if existing == path), base_label)
        number = 2
        while label in self.named_maps and self.named_maps[label] != path:
            label = f"{base_label}（{number}）"
            number += 1
        previous = self.named_maps, self.startup_region, self.startup_map, self.drafts
        self.named_maps = {**self.named_maps, label: path}
        if set_default:
            self.startup_region, self.startup_map = region, label
        if finish_draft:
            self.drafts = {key: lines for key, lines in self.drafts.items() if key != region}
        self.image_folder = path.parent
        try:
            self.save_routes()
        except OSError as error:
            self.named_maps, self.startup_region, self.startup_map, self.drafts = previous
            self.notice.set(f"PNG 已保存，路线图列表保存失败 · {error}")
            return
        self.update_source_choices()
        if finish_draft and self.region == region:
            self.set_source(label)
        else:
            self.show_route_region(region, label)
        self.named_view = region, list(routes), list(overlays)
        if set_default:
            note = "已加入地图列表 · 下次默认打开"
        elif any(layer.get("needs_review") for layer in overlays):
            note = "低清路线请对照原图检查"
        else:
            note = "已加入地图列表"
        self.notice.set(f"已生成 {path.name} · {note}")

    def open_named_map(self, label):
        try:
            embedded = read_route_png(self.named_maps[label])
            if embedded is None or embedded[0] not in self.base:
                raise ValueError("路线图的数据或对应区域不可用。")
            region, routes, layers = embedded
            embedded = region, routes, [repair_route_layer(layer) for layer in layers]
        except (ValueError, OSError, cv2.error, Image.DecompressionBombError) as error:
            self.notice.set(f"无法打开 {label.removeprefix(NAMED_MAP_PREFIX)} · {error}")
            return
        self.show_route_region(embedded[0], label)
        self.named_view = embedded
        self.notice.set(f"已打开 {label.removeprefix(NAMED_MAP_PREFIX)}")

    def show_route_region(self, region, source=SAVED_LINES):
        if self.region != region and source == self.source_mode:
            self.route_driver.cancel("已切换区域 · 沿线跑停止")
        self.follow.set(False)
        self.region = region
        self.set_source(source)
        self.reset_view()

    def export_routes(self):
        name = filedialog.asksaveasfilename(defaultextension=".json", filetypes=(("路线", "*.json"),))
        if name:
            drawings = {region: list(routes) for region, routes in self.routes.items()}
            merge_by_id(drawings, self.drafts)
            atomic_json(Path(name), {"version": 1, "drawings": drawings, "overlays": self.overlays})
            self.notice.set("已导出完整路线数据")

    def save_current_map(self, *, set_default=False):
        if not self.preset_ready():
            self.notice.set("路线图正在对齐，完成后再保存")
            return
        stem = (self.source_mode.removeprefix(NAMED_MAP_PREFIX) if self.named_view is not None
                else f"{REGIONS[self.region]}-路线")
        result = stem, self.region, tuple(self.visible_routes()), tuple(self.visible_overlays())
        self.save_map_snapshot(result, set_default=set_default, finish_draft=self.source_mode == DRAFT_MAP)

    def export_map(self, include_sweep=True):
        if not self.preset_ready():
            self.notice.set("路线图正在对齐，完成后再保存")
            return
        name = filedialog.asksaveasfilename(parent=self.root, title="保存路线图", defaultextension=".png",
                                            initialfile=f"{REGIONS[self.region]}-路线.png",
                                            filetypes=(("PNG 路线图", "*.png"),))
        if not name:
            return
        path = Path(name)
        try:
            save_route_png(path, self.map_image(HD_SIZE, include_sweep=include_sweep), self.region,
                           self.visible_routes(), self.visible_overlays())
        except (OSError, ValueError) as error:
            messagebox.showerror("保存路线图失败", str(error), parent=self.root)
            return
        self.image_folder = path.parent
        self.notice.set(f"已保存 {path.name} · 可重新导入")

    def layer(self, layer):
        revision = layer.get("redraw_revision")
        key = layer["id"], revision if type(revision) is int else 0
        if key not in self.overlay_images:
            self.overlay_images[key] = overlay_image(layer)
        return self.overlay_images[key]

    def visible_routes(self):
        if self.source_mode == DRAFT_MAP:
            return self.drafts.get(self.region, ())
        if self.named_view is not None:
            return self.named_view[1]
        if self.source_mode == SAVED_LINES:
            return self.routes.get(self.region, ())
        if self.has_builtin_routes(self.source_mode):
            return self.preset_routes[self.source_mode]
        return ()

    def visible_overlays(self):
        if self.named_view is not None:
            return self.named_view[2]
        if self.has_builtin_routes(self.source_mode):
            return self.preset_overlays.get(self.source_mode, ())
        preset = self.preset_layers.get(self.source_mode)
        if preset:
            return [preset]
        if self.source_mode != SAVED_LINES:
            return ()
        layers = []
        for layer in self.overlays.get(self.region, ()):
            if layer.get("redraw_revision") == REDRAW_REVISION:
                layers.append(layer)
                continue
            revision = layer.get("redraw_revision")
            key = layer["id"], revision if type(revision) is int else 0
            if key not in self.repaired_overlays:
                try:
                    self.repaired_overlays[key] = repair_route_layer(layer)
                except (ValueError, OSError, cv2.error, Image.DecompressionBombError) as error:
                    self.repaired_overlays[key] = None
                    self.notice.set(f"请重新导入 {layer['name']} · {error}")
            checked = self.repaired_overlays[key]
            if checked is not None:
                layers.append(checked)
        return layers

    def terrain_image(self, region, size, overlays):
        hd = self.hd_base.get(region)
        if hd is not None and size > self.base[region].width:
            with Image.open(hd) as image:
                canvas = image.convert("RGBA").resize((size, size), Image.Resampling.BILINEAR)
        else:
            canvas = self.base[region].resize((size, size), Image.Resampling.BILINEAR)
        for layer in overlays:
            if not layer.get("tracks"):
                canvas.alpha_composite(self.layer(layer).resize(canvas.size, Image.Resampling.BILINEAR))
        return canvas

    def map_image(self, size, *, include_sweep=True):
        overlays = self.visible_overlays()
        canvas = self.terrain_image(self.region, size, overlays)
        if include_sweep:
            canvas = self.sweep_image(canvas, (0, 0, MAP_SIZE, MAP_SIZE))
        self.paint_routes(canvas, self.visible_routes(), overlays=overlays)
        return canvas

    def sweep_image(self, image, bounds, *, pixels=None):
        region = self.region
        if (self.sweep is None or self.source_mode == DRAFT_MAP or not self.sweep.visible
                or not (self.sweep.enabled or self.sweep.strokes.get(region))):
            return image
        if self.native_map:
            rgb = np.asarray(image.convert("RGB"))[:, :, ::-1]
            result = Image.fromarray(self.composite_sweep(rgb, self.sweep.mask(region), *bounds)[:, :, ::-1]); result.putalpha(image.getchannel("A"))
            return result
        cached = self.sweep_stats.get(region)
        if cached is None or cached[0] != self.sweep.version:
            stats = self.sweep.stats(region, self.sweep_points[region])
            cached = self.sweep.version, stats["uncovered"]
            self.sweep_stats[region] = cached
        terrain = cv2.cvtColor(np.asarray(image) if pixels is None else pixels, cv2.COLOR_RGBA2BGR)
        swept = self.composite_sweep(terrain, self.sweep.mask(region), *bounds)
        result = Image.fromarray(cv2.cvtColor(swept, cv2.COLOR_BGR2RGB))
        self.paint_uncovered(result, cached[1], bounds)
        result.putalpha(image.getchannel("A"))
        return result

    @staticmethod
    def paint_uncovered(image, points, bounds):
        left, top, right, bottom = bounds
        scale_x = image.width / (right - left)
        scale_y = image.height / (bottom - top)
        draw = ImageDraw.Draw(image)
        for point in points:
            if left <= point.x < right and top <= point.y < bottom:
                x = round((point.x - left) * scale_x)
                y = round((point.y - top) * scale_y)
                boss = point.category == "地区首领"
                radius = 3 if boss else 2
                draw.ellipse((x - radius, y - radius, x + radius, y + radius),
                             fill=ATTENTION if boss else KIBO_POINT, outline=SHELL)

    def paint_routes(self, canvas, routes, *, overlays=(), viewport=None):
        if viewport is None:
            scale, origin = canvas.width / MAP_SIZE, (0, 0)
            width = max(4, round(canvas.width / 360))
        else:
            scale, origin = viewport
            width = max(4, min(7, round(MAP_SIZE * scale / 360)))
        left, top = origin
        draw = ImageDraw.Draw(canvas)
        paths = (*routes, *(track for layer in overlays for track in layer.get("tracks", ())))
        for route in paths:
            points = [(x * scale + left, y * scale + top) for x, y in route["points"]]
            outline = route_outline(route["color"])
            draw.line(points, fill=outline, width=width + 4, joint="curve")
            draw.line(points, fill=route["color"], width=width, joint="curve")
            for x, y in (points[0], points[-1]):
                radius = width / 2 + 1
                draw.ellipse((x - radius, y - radius, x + radius, y + radius),
                             fill=route["color"], outline=outline, width=1)
            total = sum(math.dist(start, end) for start, end in zip(points, points[1:]))
            if total >= 24:
                x, y = points[0]
                radius = width / 2 + 2.5
                draw.ellipse((x - radius, y - radius, x + radius, y + radius),
                             fill=route["color"], outline=ROUTE_HIGHLIGHT, width=1)

    def redraw(self):
        width, height = self.canvas.winfo_width(), self.canvas.winfo_height()
        if min(width, height) <= 2 * self.map_inset + 4:
            return
        self.needs_redraw = False
        self.scale = self.view_scale(width, height)
        center = self.view_center(width, height, self.scale)
        self.origin = np.array([width / 2, height / 2]) - center * self.scale
        stage_key = self.region, width, height
        if not self.map_only and stage_key != self.stage_key:
            stage, rim = map_stage(self.base[self.region], width, height, MAP_INSET)
            self.stage_photo = ImageTk.PhotoImage(stage, master=self.canvas)
            self.rim_photo = ImageTk.PhotoImage(rim, master=self.canvas)
            self.canvas.itemconfigure(self.stage_item, image=self.stage_photo)
            self.canvas.itemconfigure(self.rim_item, image=self.rim_photo)
            self.stage_key = stage_key
        self.draw_map_layer(width, height, center)
        self.draw_coverage_range()
        if self.stroke and len(self.stroke) >= 2:
            line = np.ravel(np.asarray(self.stroke) * self.scale + self.origin)
            self.canvas.coords(self.stroke_outline, *line)
            self.canvas.itemconfigure(self.stroke_outline, fill=route_outline(self.color), state="normal")
            self.canvas.coords(self.stroke_item, *line)
            self.canvas.itemconfigure(self.stroke_item, fill=self.color, state="normal")
        else:
            self.canvas.itemconfigure(self.stroke_outline, state="hidden")
            self.canvas.itemconfigure(self.stroke_item, state="hidden")
        self.draw_player()
        self.draw_scale(height)

    def build_map_raster(self, size, region, overlays):
        return np.asarray(self.terrain_image(region, size, overlays))

    def load_map_detail(self, source):
        self.detail_loading = True

        def load():
            try:
                raster = self.build_map_raster(HD_SIZE, *source)
            except (OSError, ValueError, Image.DecompressionBombError):
                raster = None
            if not self.stop.is_set():
                self.events.put(("map-detail", (source, raster)))

        Thread(target=load, name="map-detail", daemon=True).start()

    def map_raster_size(self, source, full_width):
        if source != self.raster_key:
            self.raster_key = source
            self.raster_levels = {MAP_OVERVIEW_SIZE: self.build_map_raster(MAP_OVERVIEW_SIZE, *source)}
            self.detail_failed = False
        region, overlays = source
        if full_width > MAP_OVERVIEW_SIZE and (region in self.hd_base or overlays):
            if HD_SIZE in self.raster_levels:
                return HD_SIZE
            if not self.detail_loading and not self.detail_failed:
                self.load_map_detail(source)
        return MAP_OVERVIEW_SIZE

    def draw_map_layer(self, width, height, center):
        margin = MAP_VIEW_MARGIN
        routes = tuple(self.visible_routes())
        overlays = tuple(self.visible_overlays())
        source = self.region, overlays
        full_width = MAP_SIZE * self.scale
        raster_size = self.map_raster_size(source, full_width)
        sweep_version = self.sweep.version if self.sweep and self.sweep.visible and self.source_mode != DRAFT_MAP else None
        key = source, routes, raster_size, width, height, self.scale, sweep_version
        if key == self.viewport_key:
            dx, dy = (self.viewport_center - center) * self.scale
            if max(abs(dx), abs(dy)) <= margin - 2:
                self.canvas.coords(self.map_item, round(dx) - margin, round(dy) - margin)
                return

        terrain_pixels = self.raster_levels[raster_size]
        ratio = raster_size / full_width
        size = width + 2 * margin, height + 2 * margin
        transform = (ratio, 0, -(self.origin[0] + margin) * ratio,
                     0, ratio, -(self.origin[1] + margin) * ratio)
        matrix = np.asarray(transform, dtype=np.float64).reshape(2, 3)
        pixels = cv2.warpAffine(terrain_pixels, matrix, size, flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
        left, top = self.world(-margin, -margin)
        right, bottom = self.world(width + margin, height + margin)
        image = self.sweep_image(Image.fromarray(pixels), (left, top, right, bottom), pixels=pixels)
        self.paint_routes(image, routes, overlays=overlays, viewport=(self.scale, self.origin + margin))
        if self.frame_photo is not None and (self.frame_photo.width(), self.frame_photo.height()) == size:
            self.frame_photo.paste(image)
        else:
            photo = ImageTk.PhotoImage(image, master=self.canvas)
            self.canvas.itemconfigure(self.map_item, image=photo)
            self.frame_photo = photo
        self.canvas.coords(self.map_item, -margin, -margin)
        self.viewport_key, self.viewport_center = key, center.copy()

    def draw_player(self):
        display = self.display_fix
        position = display.position if display is not None else None
        if (self.source_mode == DRAFT_MAP and not self.follow.get()) or not position or position[0] != self.region:
            self.canvas.itemconfigure(self.marker_item, state="hidden")
            return
        x, y = np.array(position[1:]) * self.scale + self.origin
        angle = self.display_heading
        step = None if angle is None else round(angle / 5) % 72
        stale = self.latest.position is None and self.follow.get()
        marker_key = step, stale
        if self.marker_photo is None or marker_key != self.marker_step:
            if self.pointer_art is not None:
                marker = paint_pointer(self.pointer_art, step, stale)
            else:
                marker = self.player_marker(step).resize((44, 44), Image.Resampling.LANCZOS)
            self.marker_photo = ImageTk.PhotoImage(marker, master=self.canvas)
            self.marker_step = marker_key
            self.canvas.itemconfigure(self.marker_item, image=self.marker_photo)
        self.canvas.coords(self.marker_item, x, y)
        self.canvas.itemconfigure(self.marker_item, state="normal")

    def draw_coverage_range(self):
        position = self.display_fix.position if self.display_fix is not None else None
        if (self.sweep is None or not self.sweep.visible or self.source_mode == DRAFT_MAP
                or not position or position[0] != self.region):
            self.canvas.itemconfigure(self.coverage_range_outline, state="hidden")
            self.canvas.itemconfigure(self.coverage_range_item, state="hidden")
            return
        x, y = np.array(position[1:]) * self.scale + self.origin
        radius = self.sweep.mount_radius / MAP_SCALE[self.region] * self.scale
        bounds = x - radius, y - radius, x + radius, y + radius
        for item in (self.coverage_range_outline, self.coverage_range_item):
            self.canvas.coords(item, *bounds)
            self.canvas.itemconfigure(item, state="normal")

    def draw_scale(self, height):
        draw_key = self.region, self.scale, height, self.map_inset
        if draw_key == self.scale_drawn:
            return
        pixels_per_meter = self.scale / MAP_SCALE[self.region]
        distance = min((10, 25, 50, 100, 200, 500), key=lambda metres: abs(metres * pixels_per_meter - 98))
        length = distance * pixels_per_meter
        x, y = self.map_inset + 21, height - self.map_inset - 20
        badge_width = max(160, math.ceil((length + 24) / 32) * 32)
        key = self.region, badge_width
        if key not in self.scale_badges:
            badge = frost(self.base[self.region], badge_width, 34, 2, radius=12)
            self.scale_badges[key] = ImageTk.PhotoImage(badge, master=self.canvas)
        if key != self.scale_badge_key:
            self.canvas.itemconfigure(self.scale_item, image=self.scale_badges[key])
            self.scale_badge_key = key
        self.canvas.coords(self.scale_item, x-10, y-24)
        self.canvas.itemconfigure(self.scale_text, text=f"{distance} 米")
        self.canvas.coords(self.scale_text, x, y-11)
        self.canvas.coords(self.scale_rule, x, y-3, x, y, x+length, y, x+length, y-3)
        self.scale_drawn = draw_key

    def clear_mount_radius_feedback(self, *_):
        self.mount_radius_entry.state(["!invalid"])
        self.sidebar.itemconfigure(self.mount_radius_feedback, text="")

    def apply_mount_radius(self, _event=None):
        try:
            radius = float(self.mount_radius_input.get().strip())
        except ValueError:
            radius = 0
        if not MIN_SWEEP_RADIUS <= radius <= MAX_SWEEP_RADIUS:
            self.mount_radius_entry.state(["invalid"])
            self.sidebar.itemconfigure(self.mount_radius_feedback, text=f"输入 {MIN_SWEEP_RADIUS}–{MAX_SWEEP_RADIUS} 米",
                                       fill=ERROR)
            self.notice.set(f"骑乘半径请输入 {MIN_SWEEP_RADIUS}–{MAX_SWEEP_RADIUS} 米之间的数字")
            return "break"

        radius = round(radius, 1)
        previous, was_dirty = self.sweep.mount_radius, self.sweep_dirty
        self.sweep.mount_radius = radius
        self.sweep_dirty = True
        try:
            self.save_sweep()
        except OSError as error:
            self.sweep.mount_radius, self.sweep_dirty = previous, was_dirty
            self.sidebar.itemconfigure(self.mount_radius_feedback, text="保存失败", fill=ERROR)
            self.notice.set(f"保存骑乘半径失败 · {error}")
            return "break"
        self.mount_radius_input.set(f"{radius:g}")
        self.sidebar.itemconfigure(self.mount_radius_feedback, text="已应用", fill=ACCENT)
        self.notice.set(f"骑乘半径已设为 {radius:g} 米")
        return "break"

    def toggle_sweep(self):
        self.sweep.set_enabled(self.record.get())
        self.options["sweep"] = self.sweep.enabled
        self.show_coverage.set(self.sweep.visible)
        self.sweep_dirty = True
        self.invalidate()
        self.notice.set("正在记录路线和奇波覆盖" if self.sweep.enabled else "路线记录已暂停")

    def toggle_coverage(self):
        visible = self.show_coverage.get()
        self.sweep.set_visible(visible)
        if visible != self.record.get():
            self.record.set(visible)
            self.toggle_sweep()
        else:
            self.sweep_dirty = True
            self.invalidate()
        if visible and self.source_mode == DRAFT_MAP:
            self.notice.set("覆盖已开启 · 退出画线后显示")
        elif visible and not self.sweep.strokes.get(self.region):
            self.notice.set("覆盖已开启 · 当前区域定位后开始记录")

    def clear_coverage(self):
        region = self.region
        name = REGIONS[region]
        if not self.sweep.strokes.get(region):
            self.notice.set(f"{name}还没有扫图覆盖")
            return
        if not messagebox.askyesno("清除覆盖", f"清除{name}本轮的扫图覆盖？\n手绘路线和轨迹文件会保留。",
                                   parent=self.root):
            return
        data = self.sweep.to_data()
        data["strokes"] = {key: strokes for key, strokes in data["strokes"].items() if key != region}
        try:
            atomic_json(self.sweep_file, data)
        except OSError as error:
            self.notice.set(f"清除覆盖失败 · {error}")
            return
        cleared_at = perf_counter()
        last_scan = self.sweep._last_scan_mono
        self.sweep.clear(region)
        self.sweep.masks.pop(region, None)
        # Preserve the scan schedule in other regions and start a fresh interval here.
        self.sweep._last_scan_mono = cleared_at if self.sweep._last_region == region else last_scan
        self.coverage_cleared_at[region] = cleared_at
        self.sweep_dirty = False
        self.invalidate()
        self.notice.set(f"已清除{name}的扫图覆盖")

    def add_coverage(self, sample, switched, sampled_at):
        if sampled_at < self.coverage_cleared_at.get(sample.position[0], 0):
            return
        if self.sweep.record(*sample.position, mono=sampled_at, scan_triggered=switched,
                             radius_m=self.sweep.mount_radius):
            self.sweep_dirty = True
            self.invalidate()

    def save_sweep(self):
        if self.sweep_dirty:
            atomic_json(self.sweep_file, self.sweep.to_data())
            self.sweep_dirty = False

    def update_live(self, data):
        self.latest = data
        point = data.position
        self.route_driver.update_fix(point, data.sampled_at)
        if point:
            if data.heading is not None or self.last_fix is None or self.last_fix.position[0] != point[0]:
                self.last_heading = data.heading
            self.last_fix = data
            region, x, y = point
            self.position_text.set(f"{REGIONS[region]}   X {x:.1f}   Y {y:.1f}   ·   {data.modes}")
            if self.record.get() and monotonic() - self.last_trace >= 1:
                self.record_position(region, x, y)
        else:
            state = "跟踪信号偏弱" if data.state == WEAK_TRACKING else data.state
            self.position_text.set(f"{state} · 显示上次位置" if self.last_fix else state)
        self.follow_player()

    def record_position(self, region, x, y):
        now = datetime.now().astimezone()
        target = self.directory / f"轨迹-{now:%Y-%m-%d}.csv"
        first = not target.is_file()
        with target.open("a", encoding="utf-8", newline="") as file:
            rows = csv.writer(file)
            if first:
                rows.writerow(("time", "region", "x", "y"))
            rows.writerow((now.isoformat(timespec="seconds"), region, round(x, 1), round(y, 1)))
        self.last_trace = monotonic()

    def publish_position(self):
        point = self.latest.position
        payload = {"at": datetime.now(timezone.utc).isoformat(), "status": self.latest.state,
                   "region": point[0] if point else None, "x": point[1] if point else None,
                   "y": point[2] if point else None, "heading": self.latest.heading,
                   "capture": self.latest.modes}
        atomic_json(self.live_file, payload)

    def tick(self):
        live = None
        run_toggle = follow_toggle = floating_toggle = False
        alert_seen = False
        try:
            while True:
                kind, value = self.events.get_nowait()
                if kind == "live":
                    live = value
                elif kind == "sweep":
                    self.add_coverage(*value)
                elif kind == "alert":
                    self.on_alert(value)
                    alert_seen = True
                elif kind == "shortcut":
                    if value == "F8" and not self.native_map:
                        run_toggle = not run_toggle
                    elif value == "F9":
                        follow_toggle = not follow_toggle
                    elif value == "F12":
                        floating_toggle = not floating_toggle
                elif kind == "update-status":
                    self.notice.set(value)
                elif kind == "update-available":
                    self.update_offer = value
                elif kind == "update-ready":
                    self.close(restart_for_update=True)
                    return
                elif kind == "autokeys":
                    self.auto_key_status = value
                    self.update_follow_run_panel()
                elif kind == "route-status":
                    self.route_status = value
                    self.update_follow_run_panel()
                elif kind == "route-finished":
                    self.finish_driving_route(value)
                elif kind == "monitor-error":
                    self.monitor.set(False)
                    self.notice.set(value)
                elif kind == "map-detail":
                    source, raster = value
                    self.detail_loading = False
                    if source == self.raster_key:
                        if raster is None:
                            self.detail_failed = True
                        else:
                            self.raster_levels[HD_SIZE] = raster
                    self.invalidate()
                elif kind == "named-map":
                    self.save_named_map(value)
                elif kind == "preset":
                    name, layer = value
                    self.preset_layers[name] = layer
                    if self.source_mode == name:
                        self.notice.set(f"已对齐：{name}")
                        self.invalidate()
                elif kind in ("import-error", "named-map-error"):
                    if kind == "named-map-error":
                        self.named_import_pending = False
                    self.notice.set("导入未完成")
                    messagebox.showerror("导入图片", value)
                else:
                    self.notice.set(value)
                    live = LiveFrame(value)
        except Empty:
            pass
        if live is not None:
            self.update_live(live)
        if floating_toggle:
            self.toggle_floating_map()
        if run_toggle:
            if self.follow_run.get() or self.route_pending:
                self.stop_follow_from_hotkey()
            elif not alert_seen:
                self.start_follow_from_hotkey()
        if follow_toggle:
            self.follow.set(not self.follow.get())
            self.toggle_follow()
        self.confirm_update()
        now = monotonic()
        if now - self.last_publication >= .6:
            self.last_publication = now
            self.roll_alert_day(capture_day())
            self.save_alert_count()
            try:
                self.publish_position()
            except OSError:
                pass
            if self.sweep and self.sweep.ensure_fresh_day():
                self.sweep_dirty = True
                self.invalidate()
        if self.sweep_dirty and now - self.last_save >= 4:
            self.save_sweep()
            self.last_save = now
        if not self.stop.is_set():
            self.tick_job = self.root.after(LIVE_UI_POLL_MS, self.tick)

    def close(self, restart_for_update=False):
        self.stop.set()
        self.root.after_cancel(self.tick_job)
        if self.redraw_job is not None:
            self.root.after_cancel(self.redraw_job)
        self.route_driver.cancel("已关闭助手", wait=True)
        self.autokeys.stop()
        self.latest = LiveFrame("已关闭")
        self.publish_position()
        self.save_alert_count()
        self.save_sweep()
        if self.updater:
            self.root.after_cancel(self.update_job)
            self.updater.on_exit(restart=restart_for_update)
        self.root.destroy()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--map", type=Path)
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--routes-only", action="store_true")
    args = parser.parse_args(argv)
    ct.windll.shcore.SetProcessDpiAwareness(2)
    set_process_identity()
    root = tk.Tk()
    root.withdraw()
    try:
        source = None if args.routes_only else resolve_map_source(root, args.map, DATA, APP_DIR, ICON)
        if source is None and not args.routes_only:
            root.destroy()
            return
        Desk(root, source, connect=not args.offline)
    except (ValueError, OSError, ImportError) as error:
        messagebox.showerror(TITLE, str(error), parent=root)
        root.destroy()
        return
    root.deiconify()
    root.update_idletasks()
    attach_window(root, LAUNCHER)
    root.mainloop()


if __name__ == "__main__":
    main()
