import asyncio
import aiosqlite
from .db import DB


class Limits:
    def __init__(self, db: DB, n: int, cap: int) -> None:
        self.db = db
        self.gate = asyncio.Semaphore(n)
        self.cap = cap

    async def available(self, u: int) -> bool:
        return await self.db.available(u, self.cap)

    async def position(self, j: str) -> int:
        row = await self.db.one(
            "SELECT count(*) n FROM jobs WHERE status IN ('pending_admin','previewing') AND rowid<=(SELECT rowid FROM jobs WHERE job_id=?)",
            j,
        )
        return row["n"]

    async def pop(self) -> aiosqlite.Row | None:
        return await self.db.one(
            """UPDATE jobs SET status=CASE status WHEN 'ready' THEN 'sending' ELSE 'editing' END
        WHERE job_id=(SELECT job_id FROM jobs JOIN users USING(user_id) WHERE status IN ('queued','ready') AND (banned=0 OR paid_at IS NOT NULL) ORDER BY queued,jobs.rowid LIMIT 1) RETURNING *"""
        )
