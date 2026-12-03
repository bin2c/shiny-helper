"""Rounded, frosted controls drawn over a blurred map palette."""

import tkinter as tk
from tkinter import font

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageTk


SHELL = "#141B1A"
FILL = "#202B29"
FIELD = "#192321"
PANEL = "#25322D"
EDGE = "#40534C"
TEXT = "#EDF3EE"
MUTED = "#AABFB2"
ACCENT = "#91D4B5"
ATTENTION = "#D5AB76"
ERROR = "#E49789"


def frost(source, width, height, seed, radius=18):
    size = (width * 2, height * 2)
    movable = source.crop(((seed * 107) % 420, (seed * 139) % 490,
                          (seed * 107) % 420 + 470, (seed * 139) % 490 + 350))
    base = movable.resize(size, Image.Resampling.BILINEAR).filter(ImageFilter.GaussianBlur(28))
    base = ImageEnhance.Color(base).enhance(.45).convert("RGBA")
    base = Image.alpha_composite(base, Image.new("RGBA", size, (20, 31, 28, 210)))
    glaze = Image.new("RGBA", size)
    draw = ImageDraw.Draw(glaze)
    draw.ellipse((-width, -height, width * 1.68, height * 1.45), fill=(133, 189, 162, 39))
    draw.ellipse((width * 1.25, -height * .5, width * 2.2, height), fill=(192, 206, 157, 16))
    for y in range(min(size[1], 48)):
        draw.line((0, y, size[0], y), fill=(219, 235, 222, int(28 * (1-y/48))))
    base = Image.alpha_composite(base, glaze.filter(ImageFilter.GaussianBlur(17)))
    mask = Image.new("L", size)
    curve = min(radius * 2, min(size) // 2 - 2)
    ImageDraw.Draw(mask).rounded_rectangle((1, 1, size[0]-2, size[1]-2), radius=curve, fill=255)
    base.putalpha(mask)
    outline = ImageDraw.Draw(base)
    outline.rounded_rectangle((2, 2, size[0]-3, size[1]-3), radius=curve,
                              outline=(154, 184, 166, 70), width=2)
    outline.arc((2, 2, 2 + curve * 2, 2 + curve * 2), 180, 272,
                fill=(223, 242, 228, 134), width=2)
    outline.line((curve + 1, 2, size[0] * .68, 2), fill=(204, 231, 208, 87), width=2)
    return base.resize((width, height), Image.Resampling.LANCZOS)


class GlassStrip(tk.Canvas):
    def __init__(self, parent, height, source, seed, width=1, content_height=0):
        super().__init__(parent, height=height, width=width, bg=SHELL, highlightthickness=0)
        self.source, self.seed = source, seed
        self.content_height = content_height
        self.panel = self.create_image(0, 0, anchor="nw")
        self.trailing = []
        self.bind("<Configure>", self.paint)
        if self.content_height:
            self.configure(yscrollincrement=22)
            self.bind("<MouseWheel>", self.scroll)

    def mount_right(self, widget):
        width = widget.winfo_reqwidth()
        item = self.create_window(0, 0, anchor="e", window=widget, width=width)
        self.trailing.append((item, width))

    def mount(self, widget, x, y, width=None):
        item = self.create_window(x, y, anchor="nw", window=widget, width=width or widget.winfo_reqwidth())
        if self.content_height:
            widget.bind("<MouseWheel>", self.scroll)
        return item

    def scroll(self, event):
        if self.winfo_height() < self.content_height and event.delta:
            self.yview_scroll(-1 if event.delta > 0 else 1, "units")
        return "break"

    def paint(self, _event=None):
        width, height = self.winfo_width(), self.winfo_height()
        if width < 8 or height < 8:
            return
        content_height = max(height, self.content_height)
        if self.content_height:
            self.configure(scrollregion=(0, 0, width, content_height))
        self.surface = ImageTk.PhotoImage(frost(self.source, width, content_height, self.seed), master=self)
        self.itemconfigure(self.panel, image=self.surface)
        right = width - 14
        for item, item_width in self.trailing:
            self.coords(item, right, height / 2)
            right -= item_width + 8


def map_stage(source, width, height, inset):
    surface = Image.alpha_composite(Image.new("RGBA", (width, height), SHELL),
                                    frost(source, width, height, 5, radius=25))
    aperture = (inset, inset, width - inset - 1, height - inset - 1)
    corners = Image.new("L", (width * 2, height * 2))
    ImageDraw.Draw(corners).rounded_rectangle(tuple(x * 2 for x in aperture), radius=22, fill=255)
    mask = corners.resize((width, height), Image.Resampling.LANCZOS)
    rim = surface.copy()
    rim.paste((0, 0, 0, 0), (0, 0, width, height), mask)
    bevel = ImageDraw.Draw(rim)
    bevel.rounded_rectangle(aperture, radius=11, outline=(171, 196, 180, 75))
    return surface, rim


class Pill(tk.Canvas):
    def __init__(self, parent, label, command, variable=None, foreground=TEXT, width=None, primary=False,
                 swatch=None, disclosure=None):
        self.label, self.command, self.variable = label, command, variable
        self.foreground, self.primary, self.swatch = foreground, primary, swatch
        self.disclosure = disclosure
        self.typeface = font.Font(family="Microsoft YaHei UI", size=9)
        self.extent = width or self.typeface.measure(label) + (51 if variable else 26)
        super().__init__(parent, width=self.extent, height=32, bg=FILL, highlightthickness=0,
                         takefocus=True, cursor="hand2")
        self.hover = False
        self.bind("<Enter>", lambda _event: self.set_hover(True))
        self.bind("<Leave>", lambda _event: self.set_hover(False))
        self.bind("<Button-1>", self.invoke)
        self.bind("<space>", self.invoke)
        self.bind("<Return>", self.invoke)
        self.bind("<FocusIn>", lambda _event: self.paint())
        self.bind("<FocusOut>", lambda _event: self.paint())
        if variable is not None:
            self.listener = variable.trace_add("write", lambda *_: self.paint())
            self.bind("<Destroy>", self.remove_listener, add=True)
        self.paint()

    def remove_listener(self, _event):
        self.variable.trace_remove("write", self.listener)

    def set_hover(self, value):
        self.hover = value
        self.paint()

    def invoke(self, _event):
        if self.variable is not None:
            self.variable.set(not self.variable.get())
        self.command()
        if self.winfo_exists():
            self.paint()
        return "break"

    def paint(self):
        self.delete("all")
        w = self.extent
        on = self.variable is not None and self.variable.get()
        background = "#28443A" if on else "#2B4138" if self.primary else PANEL
        if self.hover:
            background = "#36594A" if on or self.primary else "#35453D"
        edge = ACCENT if self.focus_get() == self else "#628B77" if on else EDGE
        points = (10, 1, w-10, 1, w-1, 1, w-1, 10,
                  w-1, 22, w-1, 31, w-10, 31, 10, 31, 1, 31, 1, 22, 1, 10, 1, 1, 10, 1)
        self.create_polygon(points, smooth=True, fill=background, outline=edge)
        if self.variable is not None:
            self.create_text(12, 16, text=self.label, anchor="w", fill=self.foreground, font=self.typeface)
            self.create_line(w-30, 16, w-16, 16, width=14, capstyle="round",
                             fill="#5F9E82" if on else "#374741")
            x = w - (16 if on else 30)
            self.create_oval(x-5, 11, x+5, 21, fill=TEXT if on else MUTED, outline="")
        elif self.swatch:
            self.create_oval(11, 9, 25, 23, fill=self.swatch, outline=MUTED)
            self.create_text(32, 16, text=self.label, anchor="w", fill=self.foreground, font=self.typeface)
        elif self.disclosure is not None:
            label = self.label
            if self.typeface.measure(label) > w - 42:
                while label and self.typeface.measure(label + "…") > w - 42:
                    label = label[:-1]
                label += "…"
            self.create_text(12, 16, text=label, anchor="w", fill=self.foreground, font=self.typeface)
            points = (w-22, 18, w-18, 14, w-14, 18) if self.disclosure else (w-22, 14, w-18, 18, w-14, 14)
            self.create_line(points, fill=MUTED, width=2, capstyle="round", joinstyle="round")
        else:
            self.create_text(w/2, 16, text=self.label, fill=self.foreground, font=self.typeface)
