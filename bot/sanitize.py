import io
from PIL import Image, ImageFile

Image.MAX_IMAGE_PIXELS = 24_000_000
ImageFile.LOAD_TRUNCATED_IMAGES = False
LIMIT = 10 << 20


class BadImage(ValueError):
    """Invalid or unsupported image."""


def sanitize(raw: bytes) -> bytes:
    if len(raw) > LIMIT:
        raise BadImage
    head = raw[:16]
    if head.startswith(bytes.fromhex("ffd8ff")):
        fmt = "JPEG"
    elif head.startswith(bytes.fromhex("89504e470d0a1a0a")):
        fmt = "PNG"
    elif head.startswith(b"RIFF") and head[8:12] == b"WEBP":
        fmt = "WEBP"
    else:
        raise BadImage
    try:
        with Image.open(io.BytesIO(raw), formats=[fmt]) as src:
            small, large = sorted(src.size)
            if (
                small < 512
                or large > 6000
                or small * large > 24000000
                or large > 4 * small
                or getattr(src, "is_animated", False)
            ):
                raise BadImage
            if fmt == "PNG" and not raw.endswith(
                bytes.fromhex("0000000049454e44ae426082")
            ):
                raise BadImage
            src.draft("RGB", (1600, 1600))
            with src.convert("RGB") as pixels:
                clean = Image.new("RGB", pixels.size)
                clean.paste(pixels)
        size = clean.size
        out = io.BytesIO()
        clean.save(out, "JPEG", exif=b"", icc_profile=None, quality=92)
        clean.close()
        with Image.open(out, formats=["JPEG"]) as check:
            check.load()
            if check.size != size:
                raise BadImage
        return out.getvalue()
    except Exception as exc:
        raise BadImage from exc
