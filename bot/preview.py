import io
from PIL import Image, ImageFilter, ImageDraw, ImageFont


def render(data: bytes, radius: float, mark: str) -> bytes:
    with Image.open(io.BytesIO(data)) as im:
        im.thumbnail((900, im.height), Image.Resampling.LANCZOS)
        img = im.convert("RGB").filter(ImageFilter.GaussianBlur(radius))
    size = max(14, img.width // 24)
    try:
        font = ImageFont.truetype("assets/font.ttf", size)
    except OSError:
        font = ImageFont.load_default(size=size)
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
