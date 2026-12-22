import logging
from contextvars import ContextVar
import sqlite3
import asyncio
from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
import time
from pathlib import Path
import aiosqlite as sql

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS users(user_id INTEGER PRIMARY KEY, previews_used INTEGER DEFAULT 0, free_preview_left INTEGER DEFAULT 1, paid_count INTEGER DEFAULT 0, last_preview_at TEXT, banned INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS jobs(job_id TEXT PRIMARY KEY, user_id INTEGER, file_hash TEXT, file_path TEXT, preset TEXT, custom_prompt TEXT, status TEXT, invoice_id TEXT UNIQUE, created_at TEXT, expires_at TEXT, paid_at TEXT, prompt TEXT, amount TEXT, url TEXT, queued REAL);
CREATE TABLE IF NOT EXISTS invoice_recovery(job_id TEXT PRIMARY KEY,invoice_id TEXT UNIQUE NOT NULL,url TEXT NOT NULL,created_at INTEGER);
CREATE TABLE IF NOT EXISTS admin_cards(chat_id INTEGER, message_id INTEGER, job_id TEXT, PRIMARY KEY(chat_id,message_id));
CREATE TABLE IF NOT EXISTS daily_counter(date TEXT PRIMARY KEY, previews INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY, enabled INTEGER, credits INTEGER);
INSERT OR IGNORE INTO settings VALUES(1,1,0);
CREATE TABLE IF NOT EXISTS deletions(uid INTEGER,mid INTEGER,due INTEGER,PRIMARY KEY(uid,mid));
CREATE INDEX IF NOT EXISTS jobs_hash ON jobs(file_hash);
CREATE INDEX IF NOT EXISTS pending ON jobs(status,user_id);
CREATE TRIGGER IF NOT EXISTS delivered AFTER UPDATE OF status ON jobs
WHEN NEW.status='done' AND OLD.status='sending'
BEGIN
 UPDATE users SET paid_count=paid_count+1,free_preview_left=free_preview_left+1 WHERE user_id=NEW.user_id;
END;
CREATE TRIGGER IF NOT EXISTS previewed AFTER UPDATE OF status ON jobs
WHEN NEW.status='previewed' AND OLD.status='previewing'
BEGIN
 UPDATE users SET previews_used=previews_used+1,free_preview_left=free_preview_left-1,last_preview_at=datetime('now','localtime') WHERE user_id=NEW.user_id;
 INSERT INTO daily_counter VALUES(date('now','localtime'),1) ON CONFLICT(date) DO UPDATE SET previews=previews+1;
END;
"""
AVAILABLE = """free_preview_left>(SELECT count(*) FROM jobs WHERE user_id=users.user_id AND status IN ('pending_admin','previewing'))
AND COALESCE((SELECT previews FROM daily_counter WHERE date=date('now','localtime')),0)
+(SELECT count(*) FROM jobs WHERE status IN ('pending_admin','previewing'))<?"""


class DB:
    async def open(self, path: Path, admin_id: int) -> None:
        self.lock = asyncio.Lock()
        self.admin_id = admin_id
        self.leak_warned = False
        self.inside = ContextVar("db_transaction", default=False)
        self.conn = await sql.connect(path, isolation_level=None)
        self.conn.row_factory = sql.Row
        await self.run("DROP TRIGGER IF EXISTS previewed")
        await self.conn.executescript(SCHEMA)
        async with self.transaction() as conn:
            if not await conn.execute_fetchall(
                "SELECT 1 FROM pragma_table_info('invoice_recovery') WHERE name='created_at'"
            ):
                await conn.execute(
                    "ALTER TABLE invoice_recovery ADD COLUMN created_at INTEGER"
                )
            if not await conn.execute_fetchall(
                "SELECT 1 FROM pragma_table_info('deletions') WHERE name='job_id'"
            ):
                await conn.execute("ALTER TABLE deletions ADD COLUMN job_id TEXT")
            if not await conn.execute_fetchall(
                "SELECT 1 FROM pragma_table_info('admin_cards') WHERE name='chat_id'"
            ):
                await conn.execute("ALTER TABLE admin_cards RENAME TO old_cards")
                await conn.execute(
                    "CREATE TABLE admin_cards(chat_id INTEGER,message_id INTEGER,job_id TEXT,PRIMARY KEY(chat_id,message_id))"
                )
                await conn.execute(
                    "INSERT INTO admin_cards SELECT ?,message_id,job_id FROM old_cards",
                    (admin_id,),
                )
                await conn.execute("DROP TABLE old_cards")
        await self.run(
            "UPDATE jobs SET status='pending_admin' WHERE status='previewing'"
        )
        await self.run(
            "UPDATE jobs SET status='failed' WHERE status IN ('editing','sending')"
        )
        await self.run(
            """UPDATE jobs SET status='draft' WHERE status='creating'
            AND invoice_id IS NULL AND job_id NOT IN (SELECT job_id FROM invoice_recovery)"""
        )
        await self.recover_invoices()

    async def recover_invoices(self) -> None:
        await self.run(
            """UPDATE jobs SET status='waiting',
            invoice_id=COALESCE(invoice_id,(SELECT r.invoice_id FROM invoice_recovery r WHERE r.job_id=jobs.job_id)),
            url=COALESCE(url,(SELECT r.url FROM invoice_recovery r WHERE r.job_id=jobs.job_id)),
            expires_at=COALESCE(
                datetime((SELECT r.created_at FROM invoice_recovery r WHERE r.job_id=jobs.job_id),'unixepoch','+30 minutes','localtime'),
                datetime(jobs.created_at,'+30 minutes'), datetime('now','localtime'))
            WHERE status='creating' AND (invoice_id IS NOT NULL OR job_id IN (SELECT job_id FROM invoice_recovery))"""
        )
        await self.run(
            """DELETE FROM invoice_recovery WHERE EXISTS
            (SELECT 1 FROM jobs WHERE jobs.job_id=invoice_recovery.job_id AND jobs.invoice_id=invoice_recovery.invoice_id)"""
        )

    async def run(self, q: str, *args: object) -> list[sql.Row]:
        if self.inside.get():
            raise RuntimeError(
                "Inside a transaction use the yielded connection directly"
            )
        async with self.lock:
            if self.conn.in_transaction and not self.leak_warned:
                logging.warning(
                    "Unexpected open SQLite transaction outside transaction context"
                )
                self.leak_warned = True
            return await self.conn.execute_fetchall(q, args)

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[sql.Connection]:
        if self.inside.get():
            raise RuntimeError(
                "Inside a transaction use the yielded connection directly"
            )
        async with self.lock:
            if self.conn.in_transaction:
                raise RuntimeError("SQLite transaction already active")
            await self.conn.execute("BEGIN IMMEDIATE")
            token = self.inside.set(True)
            try:
                yield self.conn
                await self.conn.execute("COMMIT")
            except BaseException:
                try:
                    await self.conn.rollback()
                except sqlite3.OperationalError:
                    pass
                raise
            finally:
                self.inside.reset(token)

    async def one(self, q: str, *args: object) -> sql.Row | None:
        return next(iter(await self.run(q, *args)), None)

    async def available(self, u: int, cap: int) -> bool:
        return bool(
            await self.one(
                "SELECT 1 FROM users WHERE user_id=? AND (banned=0 OR user_id=?) AND (SELECT enabled FROM settings) AND "
                + AVAILABLE,
                u,
                self.admin_id,
                cap,
            )
        )

    async def add(
        self,
        j: str,
        u: int,
        path: Path,
        digest: str,
        preset: str,
        custom: str | None,
        prompt: str,
        price: str,
        preview: bool,
        timeout: int,
        cap: int,
    ) -> bool:
        query = """INSERT INTO jobs(job_id,user_id,file_path,file_hash,preset,custom_prompt,prompt,amount,status,created_at,expires_at)
        SELECT ?,user_id,?,?,?,?,?,?,?,datetime('now','localtime'),datetime('now','localtime',?) FROM users
        WHERE user_id=? AND (banned=0 OR user_id=?) AND (SELECT enabled FROM settings)
        AND (SELECT count(*) FROM jobs WHERE user_id=? AND status IN ('pending_admin','previewing','draft','creating','waiting','queued','editing','sending','ready'))<2"""
        args = [
            j,
            str(path),
            digest,
            preset,
            custom,
            prompt,
            price,
            "pending_admin" if preview else "draft",
            f"+{timeout} seconds",
            u,
            self.admin_id,
            u,
        ]
        if preview:
            query += " AND " + AVAILABLE
            args.append(cap)
        return bool(await self.one(query + " RETURNING job_id", *args))

    async def transition(self, j: str, old: str, new: str) -> bool:
        return bool(
            await self.one(
                "UPDATE jobs SET status=? WHERE job_id=? AND status=? RETURNING job_id",
                new,
                j,
                old,
            )
        )

    async def confirm(self, j: str, invoice: str) -> bool:
        return bool(
            await self.one(
                "UPDATE jobs SET status='queued',paid_at=datetime('now','localtime'),queued=? WHERE job_id=? AND invoice_id=? AND paid_at IS NULL RETURNING job_id",
                time.time(),
                j,
                invoice,
            )
        )

    async def prune_history(self) -> None:
        async with self.transaction() as conn:
            await conn.execute(
                "DELETE FROM invoice_recovery WHERE job_id NOT IN (SELECT job_id FROM jobs)"
            )
            await conn.execute(
                "DELETE FROM daily_counter WHERE date<date('now','localtime','-30 days')"
            )
            await conn.execute(
                "DELETE FROM deletions WHERE due<unixepoch('now','-30 days')"
            )
