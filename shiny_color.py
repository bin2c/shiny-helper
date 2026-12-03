"""HSV color picker for route strokes."""

import colorsys
import re
import tkinter as tk
from tkinter import ttk

import numpy as np
from PIL import Image, ImageTk

from shiny_glass import EDGE, ERROR, MUTED, Pill, SHELL, TEXT


COLOR_WIDTH = 316
COLOR_HEIGHT = 174
HUE_HEIGHT = 20
SWATCHES = ("#FF5A5F", "#FB913E", "#F2C46D", "#FAE85B", "#46BA68", "#7CFC8A",
            "#38D9F5", "#5379F5", "#AD8BFF", "#F36FB5", "#FFFFFF", "#000000")


def normalized_hex(text):
    match = re.fullmatch(r"#?([0-9A-Fa-f]{3}|[0-9A-Fa-f]{6})", text.strip())
    if match is None:
        return None
    digits = match[1].upper()
    if len(digits) == 3:
        digits = "".join(digit * 2 for digit in digits)
    return f"#{digits}"


class RouteColorDialog(tk.Toplevel):
    def __init__(self, parent, initial):
        super().__init__(parent, bg=SHELL)
        self.withdraw()
        self.title("划线颜色")
        self.transient(parent)
        self.resizable(False, False)
        self.result = None
        self.hue = 0.
        self.field_hue = None
        self.hex_text = tk.StringVar(self, value=initial)
        self.feedback = tk.StringVar(self)
        self.saturation_axis = np.linspace(0, 1, COLOR_WIDTH)[None, :, None]
        self.value_axis = np.linspace(1, 0, COLOR_HEIGHT)[:, None, None]

        body = tk.Frame(self, bg=SHELL)
        body.pack(padx=16, pady=16)
        self.field = tk.Canvas(body, width=COLOR_WIDTH, height=COLOR_HEIGHT,
                               bg=SHELL, highlightthickness=0, cursor="crosshair")
        self.field.pack()
        self.field_art = self.field.create_image(0, 0, anchor="nw")
        self.field_border = self.field.create_oval(0, 0, 0, 0, outline="#101820", width=3)
        self.field_cursor = self.field.create_oval(0, 0, 0, 0, outline="#FFFFFF")
        self.hue_bar = tk.Canvas(body, width=COLOR_WIDTH, height=HUE_HEIGHT,
                                 bg=SHELL, highlightthickness=0, cursor="hand2")
        self.hue_bar.pack(pady=(10, 12))
        rainbow = Image.new("RGB", (COLOR_WIDTH, 1))
        rainbow.putdata([tuple(round(c * 255) for c in colorsys.hsv_to_rgb(x / (COLOR_WIDTH - 1), 1, 1))
                         for x in range(COLOR_WIDTH)])
        self.hue_art = ImageTk.PhotoImage(rainbow.resize((COLOR_WIDTH, HUE_HEIGHT)), master=self)
        self.hue_bar.create_image(0, 0, anchor="nw", image=self.hue_art)
        self.hue_cursor = self.hue_bar.create_rectangle(0, 0, 0, 0, outline="#FFFFFF", width=2)
        for event in ("<Button-1>", "<B1-Motion>"):
            self.field.bind(event, self.choose_field)
            self.hue_bar.bind(event, self.choose_hue)

        swatches = tk.Frame(body, bg=SHELL, width=COLOR_WIDTH, height=24)
        swatches.pack(fill="x")
        for index, color in enumerate(SWATCHES):
            button = tk.Button(swatches, bg=color, activebackground=color, relief="flat", borderwidth=0,
                               highlightthickness=1, highlightbackground=EDGE, takefocus=True,
                               command=lambda value=color: self.load_color(value))
            button.place(x=26 * index, y=0, width=22, height=22)

        values = tk.Frame(body, bg=SHELL)
        values.pack(fill="x", pady=(12, 0))
        tk.Label(values, text="HEX", bg=SHELL, fg=TEXT, font=("Segoe UI", 9)).pack(side="left")
        self.hex_entry = ttk.Entry(values, textvariable=self.hex_text, style="Glass.TEntry",
                                   width=12, font=("Consolas", 11))
        self.hex_entry.pack(side="left", padx=(8, 12))
        self.preview = tk.Canvas(values, width=90, height=29, bg=SHELL, highlightthickness=0)
        self.preview.pack(side="left")
        self.sample = self.preview.create_rectangle(1, 1, 89, 28, outline=MUTED)
        tk.Label(body, textvariable=self.feedback, bg=SHELL, fg=ERROR, height=1,
                 font=("Microsoft YaHei UI", 9)).pack(anchor="w", pady=(3, 4))

        actions = tk.Frame(body, bg=SHELL)
        actions.pack(fill="x")
        Pill(actions, "使用颜色", self.confirm, width=100, primary=True).pack(side="right")
        Pill(actions, "取消", self.destroy, width=72).pack(side="right", padx=(0, 8))
        self.bind("<Escape>", lambda _event: self.destroy())
        self.bind("<Return>", self.confirm)
        self.bind("<KP_Enter>", self.confirm)
        self.load_color(initial)
        self.hex_text.trace_add("write", self.preview_hex)

        self.update_idletasks()
        x = max(0, parent.winfo_rootx() + (parent.winfo_width() - self.winfo_reqwidth()) // 2)
        y = max(0, parent.winfo_rooty() + (parent.winfo_height() - self.winfo_reqheight()) // 2)
        self.geometry(f"+{x}+{y}")

    def show(self):
        self.deiconify()
        if not self.winfo_viewable():
            self.wait_visibility()
        self.grab_set()
        self.hex_entry.focus_set()
        self.hex_entry.selection_range(0, "end")
        self.wait_window()
        return self.result

    def load_color(self, color, *, write_hex=True):
        rgb = tuple(int(color[index:index + 2], 16) / 255 for index in (1, 3, 5))
        hue, self.saturation, self.value = colorsys.rgb_to_hsv(*rgb)
        if self.saturation:
            self.hue = hue
        self.refresh(write_hex=write_hex)

    def choose_field(self, event):
        self.saturation = min(1, max(0, event.x / (COLOR_WIDTH - 1)))
        self.value = 1 - min(1, max(0, event.y / (COLOR_HEIGHT - 1)))
        self.refresh()

    def choose_hue(self, event):
        self.hue = min(1, max(0, event.x / (COLOR_WIDTH - 1)))
        self.refresh()

    def refresh(self, *, write_hex=True):
        if self.field_hue != self.hue:
            hue = colorsys.hsv_to_rgb(self.hue, 1, 1)
            light = 1 - self.saturation_axis * (1 - np.array(hue))
            pixels = np.rint(255 * self.value_axis * light).astype(np.uint8)
            self.field_photo = ImageTk.PhotoImage(Image.fromarray(pixels), master=self)
            self.field.itemconfigure(self.field_art, image=self.field_photo)
            self.field_hue = self.hue
        x = self.saturation * (COLOR_WIDTH - 1)
        y = (1 - self.value) * (COLOR_HEIGHT - 1)
        for cursor in (self.field_border, self.field_cursor):
            self.field.coords(cursor, x - 5, y - 5, x + 5, y + 5)
        hue_x = min(COLOR_WIDTH - 4, max(3, self.hue * (COLOR_WIDTH - 1)))
        self.hue_bar.coords(self.hue_cursor, hue_x - 3, 1, hue_x + 3, HUE_HEIGHT - 2)
        rgb = colorsys.hsv_to_rgb(self.hue, self.saturation, self.value)
        self.color = "#" + "".join(f"{round(channel * 255):02X}" for channel in rgb)
        self.preview.itemconfigure(self.sample, fill=self.color)
        self.feedback.set("")
        if write_hex and self.hex_text.get() != self.color:
            self.hex_text.set(self.color)

    def preview_hex(self, *_):
        color = normalized_hex(self.hex_text.get())
        if color is not None:
            if color != self.color:
                self.load_color(color, write_hex=False)
            self.feedback.set("")

    def confirm(self, _event=None):
        color = normalized_hex(self.hex_text.get())
        if color is None:
            self.feedback.set("请输入 HEX 色值，例如 #38D9F5")
            self.hex_entry.focus_set()
        else:
            self.result = color
            self.destroy()
        return "break"
