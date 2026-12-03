"""Watch the visible game and alert once per occurrence of the reference icon."""

import argparse
import ctypes
from datetime import datetime
from pathlib import Path
from queue import Empty, SimpleQueue
import sys
from threading import Event, Thread
from time import monotonic
import tkinter as tk
import winsound

import numpy as np

from run import DEFAULT_MAP, HERE, MapModules, MarkerDetector, read_bgr


ALERT_SOUND = HERE / "rare-alert.wav"
ALERT_SURFACE = "#342B21"


class AlertGate:
    def __init__(self):
        self.last_seen = None

    def observe(self, hit, now):
        if not hit:
            return False
        alert = self.last_seen is None or now - self.last_seen >= 4
        self.last_seen = now
        return alert


def watch(executable, events, stop):
    try:
        sys.meta_path.insert(0, MapModules(executable))
        from bsm import capture
        import mss

        detector = MarkerDetector(HERE / "markers", 0.79, True)
        gate = AlertGate()
        game = None
        next_search = 0
        last_status = None
        with mss.mss() as screen:
            while not stop.is_set():
                now = monotonic()
                foreground = capture.foreground()
                if game != foreground and now >= next_search:
                    game = capture.find_game()
                    next_search = now + 1
                rect = capture.window_client(game) if game and game == foreground else None
                status = "正在监控游戏画面" if rect else "等待游戏切到前台"
                if status != last_status:
                    events.put(("status", status))
                    last_status = status
                if not rect:
                    detector.previous = None
                    # Preserve the current alert when temporarily tabbing away.
                    if gate.last_seen is not None:
                        gate.last_seen = now
                    stop.wait(0.2)
                    continue
                left, top, width, height = rect
                try:
                    frame = np.asarray(screen.grab(dict(left=left, top=top, width=width, height=height)))
                except mss.exception.ScreenShotError:
                    detector.previous = None
                    stop.wait(0.2)
                    continue
                hit = detector.detect(frame)
                if gate.observe(hit, now):
                    events.put(("alert", datetime.now().strftime("%H:%M:%S")))
                stop.wait(0.07)
    except Exception as error:
        events.put(("error", str(error)))


def popup(root):
    window = tk.Toplevel(root)
    window.withdraw()
    window.overrideredirect(True)
    window.attributes("-topmost", True)
    window.configure(bg=ALERT_SURFACE, highlightthickness=1, highlightbackground="#B78F5B")
    tk.Label(window, text="发现星彩／闪光标志", bg=ALERT_SURFACE, fg="#FFE6BE",
             font=("Microsoft YaHei UI", 17, "bold")).pack(padx=20, pady=(16, 3))
    tk.Label(window, text="请查看游戏画面", bg=ALERT_SURFACE, fg="#D8C4A8",
             font=("Microsoft YaHei UI", 10)).pack(pady=(0, 16))
    window.update_idletasks()
    width = window.winfo_reqwidth()
    height = window.winfo_reqheight()
    window.geometry(f"{width}x{height}-{24}-{70}")
    window.deiconify()
    window.after(4500, window.destroy)
    try:
        winsound.PlaySound(str(ALERT_SOUND), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
    except RuntimeError:
        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)


def gui(executable, preview):
    root = tk.Tk()
    root.title("星彩／闪光监控")
    root.resizable(False, False)
    stop = Event()
    events = SimpleQueue()
    status = tk.StringVar(value="等待游戏切到前台")
    latest = tk.StringVar(value="还没有触发警报")
    tk.Label(root, textvariable=status, width=32, font=("Microsoft YaHei UI", 12, "bold")).pack(padx=18, pady=(18, 5))
    tk.Label(root, textvariable=latest, font=("Microsoft YaHei UI", 10)).pack(padx=18, pady=5)
    buttons = tk.Frame(root)
    buttons.pack(pady=(5, 16))

    def close():
        stop.set()
        root.destroy()

    tk.Button(buttons, text="测试弹窗", command=lambda: popup(root)).pack(side="left", padx=6)
    tk.Button(buttons, text="退出监控", command=close).pack(side="left", padx=6)
    root.protocol("WM_DELETE_WINDOW", close)

    def refresh():
        try:
            while True:
                kind, value = events.get_nowait()
                if kind == "alert":
                    latest.set(f"最近警报 {value}")
                    popup(root)
                else:
                    status.set(value)
        except Empty:
            root.after(120, refresh)

    if preview:
        status.set("截图识别测试")
        detector = MarkerDetector(HERE / "markers", 0.79, True)
        frame = read_bgr(preview)
        if frame is None:
            status.set("无法打开测试截图")
        elif detector.detect(frame) or detector.detect(frame):
            events.put(("alert", datetime.now().strftime("%H:%M:%S")))
        else:
            status.set("截图未触发警报")
    else:
        Thread(target=watch, args=(executable, events, stop), daemon=True).start()
    refresh()
    root.mainloop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--map", type=Path, default=DEFAULT_MAP)
    parser.add_argument("--test-image", type=Path)
    args = parser.parse_args()
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    gui(args.map, args.test_image)
