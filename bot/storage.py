import asyncio, time
from pathlib import Path


async def save(path: Path, data: bytes) -> None:
    def write() -> None:
        tmp = path.with_suffix(".part")
        tmp.write_bytes(data)
        tmp.replace(path)

    await asyncio.to_thread(write)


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
            for p in (Path(__file__).resolve().parent.parent / "samples").glob("*")
            if not p.name.startswith(".") and p.is_file()
        ]
    )
