import asyncio, hashlib, io, time
from pathlib import Path
from PIL import Image, ImageOps

LIMIT = 10 * 1024**2


class InvalidPhoto(ValueError):
    """Unsupported or oversized image."""


def clean(raw: bytes) -> bytes:
    try:
        if len(raw) > LIMIT:
            raise InvalidPhoto
        with Image.open(io.BytesIO(raw), formats=["JPEG", "PNG", "WEBP"]) as src:
            if (
                min(src.size) < 512
                or src.width * src.height > 25000000
                or getattr(src, "is_animated", False)
            ):
                raise InvalidPhoto
            im = ImageOps.exif_transpose(src).convert("RGB")
            im.info.clear()
            out = io.BytesIO()
            im.save(out, "JPEG", quality=95)
            return out.getvalue()
    except Exception as exc:
        raise InvalidPhoto from exc


async def save(path: Path, data: bytes) -> str:
    def write() -> str:
        tmp = path.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(path)
        return hashlib.sha256(data).hexdigest()

    return await asyncio.to_thread(write)


async def read(path: str | Path) -> bytes:
    return await asyncio.to_thread(Path(path).read_bytes)


async def sweep(root: Path, ttl: int) -> None:
    def remove() -> None:
        for path in root.glob("job-*"):
            try:
                if path.is_file() and time.time() - path.stat().st_mtime >= ttl:
                    path.unlink()
            except FileNotFoundError:
                continue

    await asyncio.to_thread(remove)


async def samples() -> list[Path]:
    return await asyncio.to_thread(
        lambda: [
            p
            for p in Path("samples").iterdir()
            if p.is_file() and p.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp"}
        ]
    )
