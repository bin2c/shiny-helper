"""Find or prepare a local map source before opening the main window."""

from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event, Thread
import tkinter as tk
from tkinter import filedialog, ttk

from map_dependency import MAP_EXECUTABLE, SetupCancelled, cached_regions, prepare_dependency
from mapdesk_routes import atomic_json, read_json
from shiny_glass import MUTED, SHELL, TEXT


def resolve_map_source(root, selected, directory, app_dir, icon):
    settings = directory / "map-source.json"
    if selected is None:
        try:
            value = read_json(settings)
        except (OSError, ValueError):
            value = {}
        path = value.get("map") if isinstance(value, dict) else None
        bundled = Path(__file__).resolve().parent / "local-map" / MAP_EXECUTABLE
        candidates = [bundled, app_dir / MAP_EXECUTABLE, app_dir / "APbetterMap" / MAP_EXECUTABLE]
        if not bundled.is_file() and isinstance(path, str) and path:
            candidates.insert(0, Path(path))
        selected = next((candidate for candidate in candidates if candidate.is_file()), None)
    if selected is not None:
        selected = selected.resolve()
    if selected is None or not cached_regions(selected):
        selected = prepare_map_window(root, selected, directory, app_dir, icon)
    if selected is not None and selected.parent != Path(__file__).resolve().parent / "local-map":
        directory.mkdir(parents=True, exist_ok=True)
        atomic_json(settings, {"map": str(selected)})
    return selected


def prepare_map_window(root, selected, directory, app_dir, icon):
    window = tk.Toplevel(root, bg=SHELL)
    window.title("Shiny helper")
    window.iconbitmap(str(icon))
    window.resizable(False, False)
    width, height = 510, 214
    x = max(0, (window.winfo_screenwidth() - width) // 2)
    y = max(0, (window.winfo_screenheight() - height) // 2)
    window.geometry(f"{width}x{height}+{x}+{y}")
    title = tk.Label(window, text="正在准备地图", font=("Microsoft YaHei UI", 16, "bold"),
                     bg=SHELL, fg=TEXT)
    title.pack(anchor="w", padx=24, pady=(22, 6))
    status = tk.StringVar(value="只需首次准备，完成后自动打开地图。")
    tk.Label(window, textvariable=status, bg=SHELL, fg=MUTED, wraplength=455,
             justify="left", font=("Microsoft YaHei UI", 10)).pack(anchor="w", padx=24)
    bar = ttk.Progressbar(window, maximum=100)
    bar.pack(fill="x", padx=24, pady=14)
    buttons = tk.Frame(window, bg=SHELL)
    buttons.pack(fill="x", padx=24, pady=(0, 12))

    events, cancelled = SimpleQueue(), Event()
    result = None

    def close():
        cancelled.set()
        window.destroy()

    def prepare():
        try:
            path = prepare_dependency(directory, app_dir, selected,
                                      lambda message, progress: events.put(("progress", message, progress)), cancelled)
        except SetupCancelled:
            return
        except Exception as error:
            events.put(("error", str(error), None))
        else:
            events.put(("ready", path, None))

    def start():
        retry.pack_forget()
        existing.pack_forget()
        title.configure(text="正在准备地图")
        mode("indeterminate")
        Thread(target=prepare, name="map-setup", daemon=True).start()

    def choose_existing():
        nonlocal selected
        value = filedialog.askopenfilename(parent=window, title="选择 APbetterMap.exe",
                                           filetypes=(("APBetterMap", MAP_EXECUTABLE),))
        if value:
            selected = Path(value).resolve()
            start()

    def mode(value):
        if bar.cget("mode") == value:
            return
        bar.stop()
        bar.configure(mode=value, value=0)
        if value == "indeterminate":
            bar.start(20)

    def poll():
        nonlocal result
        try:
            while True:
                kind, value, fraction = events.get_nowait()
                if kind == "ready":
                    result = value
                    close()
                    return
                if kind == "error":
                    title.configure(text="地图准备未完成")
                    status.set(f"{value}\n请检查网络，或选择一份已有的 APBetterMap。")
                    mode("determinate")
                    retry.pack(side="left")
                    existing.pack(side="left", padx=8)
                else:
                    status.set(value)
                    mode("indeterminate" if fraction is None else "determinate")
                    if fraction is not None:
                        bar.configure(value=100 * fraction)
        except Empty:
            pass
        window.after(80, poll)

    ttk.Button(buttons, text="取消", command=close).pack(side="right")
    retry = ttk.Button(buttons, text="重试", command=start)
    existing = ttk.Button(buttons, text="选择已有地图", command=choose_existing)
    window.protocol("WM_DELETE_WINDOW", close)
    start()
    window.after(80, poll)
    root.wait_window(window)
    return result
