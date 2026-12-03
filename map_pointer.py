"""Render the map pointer and accept a local two-frame pointer image."""

from PIL import Image, ImageDraw, ImageFilter


POINTER_SIZE = 48


def load_pointer(path):
    if path.is_file():
        try:
            with Image.open(path, formats=("PNG",)) as source:
                width, height = source.size
                if width == 2 * height and 16 <= height <= 128:
                    image = source.convert("RGBA")
                    return (image.crop((0, 0, height, height)), image.crop((height, 0, width, height)))
        except (OSError, Image.DecompressionBombError):
            pass
    return None


def default_pointer(directional):
    image = Image.new("RGBA", (128, 128))
    draw = ImageDraw.Draw(image)
    if directional:
        shape = ((64, 29), (88, 92), (64, 79), (40, 92))
        draw.polygon(shape, fill="#E99D34")
    else:
        draw.ellipse((48, 48, 80, 80), fill="#E99D34")
    glow = image.filter(ImageFilter.GaussianBlur(9))
    if directional:
        draw.polygon(shape, fill="#FFC461", outline="#231E18", width=8)
        draw.polygon(((64, 35), (83, 87), (64, 76), (45, 87)), fill="#FFC461",
                     outline="#FFF2D0", width=4)
        draw.line(((64, 39), (64, 74)), fill="#DD9D45", width=3)
    else:
        draw.ellipse((48, 48, 80, 80), fill="#FFC461", outline="#231E18", width=4)
        draw.ellipse((51, 51, 77, 77), outline="#FFF2D0", width=3)
    return Image.alpha_composite(glow, image)


def paint_pointer(art, step, stale):
    arrow, position = art
    image = position if step is None else arrow
    if step:
        image = image.rotate(-step * 5, resample=Image.Resampling.BICUBIC)
    if stale:
        muted = Image.blend(image, image.convert("L").convert("RGBA"), .28)
        muted.putalpha(image.getchannel("A"))
        image = muted
    return image.resize((POINTER_SIZE, POINTER_SIZE), Image.Resampling.LANCZOS)
