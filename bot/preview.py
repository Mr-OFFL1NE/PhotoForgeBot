import logging
from pathlib import Path
import io
from PIL import Image, ImageFilter, ImageDraw, ImageFont

try:
    import arabic_reshaper
    from bidi.algorithm import get_display
except ImportError:
    arabic_reshaper = None
    logging.warning("Persian shaping unavailable")

FONT = Path(__file__).resolve().parent.parent / "assets" / "font.ttf"
if not FONT.is_file():
    logging.warning("Watermark font unavailable")


def supports(font: ImageFont.FreeTypeFont, text: str) -> bool:
    missing = font.getmask("\ue000")
    for char in set(text):
        if char.isspace() or char in "\u200c\u200d":
            continue
        mask = font.getmask(char)
        if not mask.getbbox() or (
            mask.size == missing.size and bytes(mask) == bytes(missing)
        ):
            return False
    return True


def render(data: bytes, radius: float, mark: str) -> bytes:
    with Image.open(io.BytesIO(data)) as im:
        im.thumbnail((900, im.height), Image.Resampling.LANCZOS)
        img = im.convert("RGB").filter(ImageFilter.GaussianBlur(radius))
    size = max(14, img.width // 24)
    original = mark
    if arabic_reshaper is not None and any(
        "\u0600" <= char <= "\u06ff" for char in mark
    ):
        mark = get_display(arabic_reshaper.reshape(mark))
    try:
        font = ImageFont.truetype(str(FONT), size, layout_engine=ImageFont.Layout.BASIC)
        if not supports(font, mark):
            logging.warning("Missing shaped watermark glyphs")
            font = ImageFont.truetype(str(FONT), size)
            mark = original
            if not supports(font, mark):
                raise OSError("Missing base glyphs")
    except (OSError, TypeError, AttributeError):
        logging.warning("Watermark font unavailable, using default")
        font = ImageFont.load_default(size=size)
        try:
            mark = original if supports(font, original) else "PhotoForge"
        except (TypeError, AttributeError):
            mark = "PhotoForge"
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
