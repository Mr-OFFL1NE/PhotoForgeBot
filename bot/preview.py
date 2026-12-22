import arabic_reshaper
from bidi.algorithm import get_display
import logging
from pathlib import Path
import io
from PIL import Image, ImageFilter, ImageDraw, ImageFont

FONT = Path(__file__).resolve().parent.parent / "assets" / "font.ttf"
if not FONT.is_file():
    logging.warning("Watermark font unavailable")


def render(data: bytes, radius: float, mark: str) -> bytes:
    with Image.open(io.BytesIO(data)) as im:
        im.thumbnail((900, im.height), Image.Resampling.LANCZOS)
        img = im.convert("RGB").filter(ImageFilter.GaussianBlur(radius))
    size = max(14, img.width // 24)
    try:
        font = ImageFont.truetype(str(FONT), size, layout_engine=ImageFont.Layout.BASIC)
        mask = font.getmask("م")
        missing = font.getmask("\ue000")
        if not (font.getlength("م") > 0 and mask.getbbox()) or (
            mask.size == missing.size and bytes(mask) == bytes(missing)
        ):
            raise OSError("Missing Persian glyph")
    except (OSError, TypeError, AttributeError):
        if any("\u0600" <= char <= "\u06ff" for char in mark):
            logging.warning("Persian watermark may render incorrectly")
        font = ImageFont.load_default(size=size)
    if any("\u0600" <= char <= "\u06ff" for char in mark):
        mark = get_display(arabic_reshaper.reshape(mark))
    draw = ImageDraw.Draw(img, "RGBA")
    draw.text(
        (img.width - 16, img.height - 16),
        mark,
        font=font,
        anchor="rb",
        fill=(255, 255, 255, 160),
        stroke_width=1,
        stroke_fill=(0, 0, 0, 110),
    )
    out = io.BytesIO()
    img.save(out, "JPEG", quality=86)
    return out.getvalue()
