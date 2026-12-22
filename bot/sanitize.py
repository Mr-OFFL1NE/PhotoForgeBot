from contextlib import closing
import ctypes
import logging
import asyncio, multiprocessing, resource
from multiprocessing.connection import Connection
import io
from PIL import Image, ImageFile

Image.MAX_IMAGE_PIXELS = 24_000_000
ImageFile.LOAD_TRUNCATED_IMAGES = False
LIMIT = 10 << 20


class BadImage(ValueError):
    """Invalid or unsupported image."""


def webp_pixels(raw: bytes, size: tuple[int, int]) -> Image.Image:
    # Pillow's animation decoder retains several full canvases even for stills.
    # Decode into one bounded four-channel buffer shared with Pillow.
    from PIL import _webp

    decode = ctypes.CDLL(_webp.__file__).WebPDecodeRGBAInto
    decode.argtypes = [
        ctypes.c_char_p,
        ctypes.c_size_t,
        ctypes.c_void_p,
        ctypes.c_size_t,
        ctypes.c_int,
    ]
    decode.restype = ctypes.c_void_p
    width, height = size
    buffer = bytearray(width * height * 4)
    output = (ctypes.c_ubyte * len(buffer)).from_buffer(buffer)
    if not decode(raw, len(raw), output, len(buffer), width * 4):
        raise BadImage
    return Image.frombuffer("RGBX", size, buffer, "raw", "RGBX", 0, 1)


def rgb_pixels(src: Image.Image, fmt: str) -> Image.Image:
    if fmt in ("JPEG", "PNG"):
        src.draft("RGB", (1600, 1600))
    if fmt != "JPEG":
        src.thumbnail((1600, 1600), Image.Resampling.BOX, reducing_gap=None)
    return src.convert("RGB")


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
        with closing(Image.open(io.BytesIO(raw), formats=[fmt])) as src:
            small, large = sorted(src.size)
            if (
                small < 512
                or large > 6000
                or small * large > 24000000
                or large > 4 * small
                or getattr(src, "is_animated", False)
            ):
                raise BadImage
            if (
                fmt == "PNG"
                and bytes.fromhex("0000000049454e44ae426082") not in raw[-32:]
            ):
                raise BadImage
            native = fmt == "WEBP" and large > 1600
            size = src.size
            if not native:
                pixels = rgb_pixels(src, fmt)
        if native:
            del src
            try:
                new_src = webp_pixels(raw, size)
            except (AttributeError, OSError):
                logging.debug("Native WebP decoder unavailable, using Pillow")
                new_src = Image.open(io.BytesIO(raw), formats=["WEBP"])
            with closing(new_src):
                pixels = rgb_pixels(new_src, fmt)
        with closing(pixels), closing(Image.new("RGB", pixels.size)) as clean:
            clean.paste(pixels)
            size = clean.size
            out = io.BytesIO()
            clean.save(out, "JPEG", exif=b"", icc_profile=None, quality=92)
        with Image.open(out, formats=["JPEG"]) as check:
            check.load()
            if check.size != size:
                raise BadImage
        return out.getvalue()
    except Exception as exc:
        raise BadImage from exc


def _worker(raw: bytes, writer: Connection) -> None:
    with writer:
        resource.setrlimit(resource.RLIMIT_AS, (256 << 20, 256 << 20))
        resource.setrlimit(resource.RLIMIT_CPU, (10, 10))
        try:
            writer.send_bytes(sanitize(raw))
        except BadImage:
            return


_gate: asyncio.Semaphore | None = None


def configure(n: int) -> None:
    global _gate
    if n < 1:
        raise ValueError("Invalid concurrency")
    _gate = asyncio.Semaphore(n)


async def run(raw: bytes) -> bytes:
    if len(raw) > LIMIT:
        raise BadImage
    if _gate is None:
        configure(1)
    async with _gate:
        ctx = multiprocessing.get_context("spawn")
        reader, writer = ctx.Pipe(False)
        proc = ctx.Process(target=_worker, args=(raw, writer))

        start_failed = False
        closed = False

        def close_writer() -> None:
            nonlocal closed
            if not closed:
                closed = True
                writer.close()

        async def receive() -> bytes:
            nonlocal start_failed
            start = asyncio.create_task(asyncio.to_thread(proc.start))
            try:
                try:
                    await asyncio.shield(start)
                except asyncio.CancelledError:
                    await start
                    raise
            except Exception as exc:
                start_failed = True
                reader.close()
                close_writer()
                raise BadImage from exc
            finally:
                close_writer()
            return await asyncio.to_thread(reader.recv_bytes, 64 << 20)

        try:
            return await asyncio.wait_for(receive(), 15)
        except (OSError, EOFError, TimeoutError) as exc:
            raise BadImage from exc
        finally:

            def cleanup() -> None:
                if start_failed:
                    try:
                        proc.close()
                    except ValueError:
                        logging.warning("Failed to close partially started sanitizer")
                    return
                try:
                    if proc.pid:
                        if proc.is_alive():
                            proc.kill()
                        proc.join(1)
                finally:
                    try:
                        if not reader.closed:
                            reader.close()
                    finally:
                        try:
                            proc.close()
                        except ValueError:
                            proc.join(2)
                            try:
                                proc.close()
                            except ValueError:
                                logging.warning(
                                    "Sanitizer still alive after final join"
                                )

            task = asyncio.create_task(asyncio.to_thread(cleanup))
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise
