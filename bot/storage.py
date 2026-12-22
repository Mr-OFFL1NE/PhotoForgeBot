import asyncio, hashlib, time
from pathlib import Path
from . import sanitize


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


async def samples() -> list[bytes]:
    result = []
    for path in await asyncio.to_thread(lambda: list(Path("samples").iterdir())):
        if path.name.startswith("."):
            continue
        try:
            if (await asyncio.to_thread(path.stat)).st_size <= sanitize.LIMIT:
                result.append(await sanitize.run(await read(path)))
        except (OSError, sanitize.BadImage):
            continue
    return result
