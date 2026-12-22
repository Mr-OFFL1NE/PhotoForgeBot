from __future__ import annotations

import os
import hashlib
import asyncio, json, logging, random, time, uuid
from pathlib import Path
from typing import Any, Coroutine

# Spawned image workers only need bot.sanitize and its dependencies.
if __name__ != "__mp_main__":
    import httpx
    from aiogram import Bot, Dispatcher, F
    from aiogram.types import (
        Message,
        CallbackQuery,
        BufferedInputFile,
        InputMediaDocument,
        ErrorEvent,
    )
    from aiogram.exceptions import (
        TelegramAPIError,
        TelegramRetryAfter,
        TelegramBadRequest,
        TelegramForbiddenError,
    )
    from aiogram.fsm.state import State, StatesGroup
    from aiogram.fsm.context import FSMContext
    from aiogram.fsm.storage.memory import SimpleEventIsolation
    from . import admin, sanitize, storage, preview, venice, keyboards as kb, texts as t
    from .config import Settings
    from .db import DB
    from .limits import Limits
    from .payments import Pay, PaymentError

    class Flow(StatesGroup):
        waiting_photo = State()
        waiting_custom = State()


class App:
    def __init__(self, c: Settings, bot: Bot, client: httpx.AsyncClient) -> None:
        self.c = c
        self.bot = bot
        self.client = client
        self.db = DB()
        self.limits = Limits(self.db, c.api_concurrency, c.daily_preview_cap)
        self.pay = Pay(
            client,
            c.cryptopay_token.get_secret_value(),
            c.cryptopay_use_fiat,
            c.accepted_assets,
        )
        self.cool: dict[int, float] = {}
        self.retry_at: dict[int, float] = {}
        self.retry_entries = 0
        self.tasks: set[asyncio.Task[None]] = set()
        self.dp = Dispatcher(events_isolation=SimpleEventIsolation())
        self.dp.message.register(self.message, F.chat.type == "private")
        self.dp.callback_query.register(self.click, F.message.chat.type == "private")
        self.dp.errors.register(self.error)

    def spawn(self, coro: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(coro)
        self.tasks.add(task)
        task.add_done_callback(self.finished)

    def finished(self, task: asyncio.Task[None]) -> None:
        self.tasks.discard(task)
        if not task.cancelled() and (error := task.exception()):
            logging.error("Task failed %s", type(error).__name__)

    async def error(self, event: ErrorEvent) -> bool:
        logging.warning("Update failed %s", type(event.exception).__name__)
        msg = event.update.message or (
            event.update.callback_query and event.update.callback_query.message
        )
        if isinstance(msg, Message):
            await self.notify(msg.chat.id, t.ERROR)
        return True

    async def notify(self, u: int, text: str, keyboard: kb.Board | None = None) -> None:
        try:
            try:
                await self.bot.send_message(u, text, reply_markup=keyboard)
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after)
                await self.bot.send_message(u, text, reply_markup=keyboard)
        except TelegramAPIError:
            logging.warning("Notification failed")

    async def allowed(self, u: int) -> bool:
        await self.db.run("INSERT OR IGNORE INTO users(user_id) VALUES(?)", u)
        return bool(
            await self.db.one("SELECT 1 FROM users WHERE user_id=? AND banned=0", u)
        )

    async def message(self, msg: Message, state: FSMContext) -> None:
        u = msg.chat.id
        ok = await self.allowed(u)
        text = (msg.text or "").strip()
        cmd, _, arg = text.partition(" ")
        if u == self.c.admin_id:
            if cmd == "/paytest":
                capture: list[str] = []
                try:
                    invoice, url = await self.pay.create(
                        "test-" + uuid.uuid4().hex, f"{self.c.price_usd:.2f}", capture
                    )
                except PaymentError:
                    await msg.answer(t.ERROR)
                else:
                    notice = f"invoice_id={invoice}\nbot_invoice_url={url}"
                    await msg.answer(notice)
                if capture:
                    token = self.c.cryptopay_token.get_secret_value()
                    raw = capture[0].replace(token, "[redacted]")
                    try:
                        result = json.loads(capture[0]).get("result", {})
                    except (ValueError, AttributeError):
                        result = {}
                    if isinstance(result, dict) and result:
                        fields = (
                            "invoice_id",
                            "status",
                            "currency_type",
                            "fiat",
                            "currency",
                            "amount",
                            "payload",
                            "bot_invoice_url",
                        )
                        summary = " | ".join(
                            f"{key}={result.get(key, '-')} " for key in fields
                        )
                        await msg.answer(summary.replace(token, "[redacted]"))
                    await msg.answer("بدنه‌ی خام")
                    for pos in range(0, len(raw), 3500):
                        await msg.answer(raw[pos : pos + 3500])
                return
            if cmd == "/stats":
                await msg.answer(await admin.stats(self.db))
                return
            if cmd in ("/on", "/off"):
                await self.db.run("UPDATE settings SET enabled=?", int(cmd == "/on"))
                await msg.answer("صف باز شد" if cmd == "/on" else "صف بسته شد")
                return
            if cmd == "/reload_samples":
                self.files = await storage.samples()
                await msg.answer(str(len(self.files)))
                return
            if cmd == "/broadcast":
                if arg:
                    self.spawn(admin.broadcast(msg, self.db, arg))
                else:
                    await msg.answer("/broadcast متن پیام")
                return
            if msg.reply_to_message and (msg.photo or msg.document):
                row = await self.db.one(
                    "SELECT jobs.* FROM jobs JOIN admin_cards USING(job_id) WHERE chat_id=? AND message_id=? AND status='pending_admin' AND expires_at>datetime('now','localtime')",
                    u,
                    msg.reply_to_message.message_id,
                )
                if row:
                    try:
                        await self.deliver_preview(msg, row["job_id"], row["user_id"])
                    except sanitize.BadImage:
                        await msg.answer(t.INVALID)
                else:
                    await msg.answer("کارت معتبر نیست یا بسته شده.")
                return
        if not ok and u != self.c.admin_id:
            failed = await self.db.one(
                "SELECT job_id FROM jobs WHERE user_id=? AND paid_at IS NOT NULL AND status='failed' ORDER BY rowid DESC LIMIT 1",
                u,
            )
            now = time.monotonic()
            if failed and now >= self.retry_at.get(u, 0):
                self.retry_at[u] = now + 60
                self.retry_entries += 1
                if self.retry_entries >= 1000:
                    self.retry_at = {
                        uid: end for uid, end in self.retry_at.items() if end > now
                    }
                    self.retry_entries = 0
                await self.notify(u, t.RETRY, kb.retry(failed["job_id"]))
            return
        if cmd in ("/start", "/menu", "/cancel"):
            await state.clear()
            await msg.answer(
                t.MENU,
                reply_markup=kb.menu(await self.limits.available(u)),
            )
            for row in await self.db.run(
                "SELECT * FROM jobs WHERE user_id=? AND (status='failed' OR (status IN ('waiting','draft') AND expires_at>datetime('now','localtime')))",
                u,
            ):
                if row["status"] == "failed":
                    await msg.answer(t.RETRY, reply_markup=kb.retry(row["job_id"]))
                else:
                    await msg.answer(
                        "سفارش باز",
                        reply_markup=(
                            kb.link(row["url"])
                            if row["url"]
                            else kb.pay(row["job_id"], row["amount"])
                        ),
                    )
            return
        current = await state.get_state()
        if current == Flow.waiting_custom.state:
            if not 10 <= len(text) <= 500:
                await msg.answer(t.CUSTOM)
                return
            await state.update_data(custom=text)
            await state.set_state(Flow.waiting_photo)
            await msg.answer(t.PHOTO)
        elif current == Flow.waiting_photo.state:
            try:
                data = await self.download(msg)
            except sanitize.BadImage:
                await msg.answer(t.INVALID)
                return
            info = await state.get_data()
            await state.clear()
            await self.submit(u, data, **info)
        else:
            await msg.answer(
                t.MENU,
                reply_markup=kb.menu(await self.limits.available(u)),
            )

    async def download(self, msg: Message) -> bytes:
        file = msg.photo[-1] if msg.photo else msg.document
        if not file or (file.file_size or 0) > sanitize.LIMIT:
            raise sanitize.BadImage
        buf = await self.bot.download(file)
        if not buf:
            raise sanitize.BadImage
        return await sanitize.run(buf.read())

    async def submit(
        self, u: int, data: bytes, free: bool, preset: str, custom: str | None = None
    ) -> None:
        j = uuid.uuid4().hex
        path = self.c.storage_dir / f"job-{j}.jpg"
        digest = hashlib.sha256(data).hexdigest()
        price = f"{self.c.price_usd:.2f}"
        prompt = (
            custom
            or self.prompts.get(preset, {}).get("prompt")
            or self.prompts.get("preset_1", {}).get("prompt", "")
        )
        await storage.save(path, data)
        if not await self.db.add(
            j,
            u,
            path,
            digest,
            preset,
            custom,
            prompt,
            price,
            free,
            self.c.preview_timeout if free else min(2400, self.c.file_ttl),
            self.limits.cap,
        ):
            await asyncio.to_thread(path.unlink, missing_ok=True)
            await self.notify(u, t.BUSY, kb.menu(False))
            return
        if free:
            n = await self.limits.position(j)
            try:
                await admin.card(self.bot, self.db, self.c.admin_id, u, j, data, n)
            except Exception:
                await self.reject(j, u)
                return
            await self.notify(u, f"ثبت شد، نفر {n} در صف")
        else:
            await self.notify(u, "پرداخت برای ادیت کامل", kb.pay(j, price))

    async def click(self, q: CallbackQuery, state: FSMContext) -> None:
        u = q.from_user.id
        ok = await self.allowed(u)
        if u != self.c.admin_id and not ok and not (q.data or "").startswith("retry:"):
            return
        await q.answer()
        action, _, value = (q.data or "").partition(":")
        if action in ("reject", "block", "send"):
            if u != self.c.admin_id:
                return
            row = await self.db.one(
                "SELECT user_id FROM jobs JOIN admin_cards USING(job_id) WHERE job_id=? AND chat_id=? AND message_id=? AND status='pending_admin'",
                value,
                u,
                q.message.message_id,
            )
            if not row:
                return
            target = row["user_id"]
            if action == "send":
                await self.bot.send_message(
                    u,
                    "عکس ادیت‌شده رو روی همین کارت ریپلای کن.",
                    reply_to_message_id=q.message.message_id,
                )
            elif action == "reject":
                await self.reject(value, target)
            elif target != u:
                await self.db.run("UPDATE users SET banned=1 WHERE user_id=?", target)
                await self.db.run(
                    "UPDATE jobs SET status='blocked' WHERE user_id=? AND status IN ('pending_admin','draft')",
                    target,
                )
                await self.notify(u, "بلاک شد")
            return
        if action == "samples":
            await self.album(u)
        elif action == "buy":
            if not self.prompts:
                await self.notify(u, "فروش هنوز فعال نیست")
                return
            await state.clear()
            await self.notify(u, t.MENU, kb.presets(self.prompts))
        elif action in ("free", "pick", "default"):
            free = action == "free"
            preset = value if action == "pick" else "preset_1"
            if not free and preset not in self.prompts:
                return
            if free and not await self.limits.available(u):
                await self.notify(u, t.REJECT, kb.menu(False))
                return
            if (
                not free
                and preset != "custom"
                and not (
                    self.prompts.get(preset, {}).get("prompt")
                    or self.prompts.get("preset_1", {}).get("prompt", "")
                )
            ):
                await self.notify(
                    u, "این گزینه هنوز آماده نیست.", kb.presets(self.prompts)
                )
                return
            await state.set_data({"free": free, "preset": preset})
            await state.set_state(
                Flow.waiting_custom if preset == "custom" else Flow.waiting_photo
            )
            await self.notify(u, t.CUSTOM if preset == "custom" else t.PHOTO)
        elif action == "pay":
            await self.invoice(u, value)
        elif action == "retry":
            row = await self.db.one(
                "SELECT file_path FROM jobs WHERE job_id=? AND user_id=? AND status='failed' AND paid_at IS NOT NULL",
                value,
                u,
            )
            if not row:
                return
            path = Path(row["file_path"])
            if await asyncio.to_thread(path.with_suffix(".out").exists):
                status = "ready"
            elif await asyncio.to_thread(path.exists):
                status = "queued"
            else:
                await self.notify(u, "مهلت فایل تموم شده. با پشتیبانی تماس بگیر.")
                return
            if await self.db.one(
                "UPDATE jobs SET status=?,queued=? WHERE user_id=? AND job_id=? AND status='failed' RETURNING job_id",
                status,
                time.time(),
                u,
                value,
            ):
                await self.notify(u, "در صف قرار گرفت.")

    async def reject(self, j: str, u: int) -> None:
        if await self.db.transition(j, "pending_admin", "rejected"):
            await self.notify(u, t.REJECT, kb.menu(False))

    async def deliver_preview(self, msg: Message, j: str, u: int) -> None:
        raw = await self.download(msg)
        try:
            data = await asyncio.to_thread(
                preview.render, raw, self.c.blur_radius, self.c.watermark
            )
        except Exception as exc:
            logging.warning("Preview render failed: %s", type(exc).__name__)
            await msg.answer(t.ERROR)
            return
        if not await self.db.one(
            "UPDATE jobs SET status='previewing' WHERE job_id=? AND status='pending_admin' AND expires_at>datetime('now','localtime') RETURNING job_id",
            j,
        ):
            return
        try:
            sent = await self.bot.send_document(
                u, BufferedInputFile(data, filename="preview.jpg"), protect_content=True
            )
        except Exception:
            await self.db.transition(j, "previewing", "pending_admin")
            raise
        await self.db.transition(j, "previewing", "previewed")
        await self.expire(sent, j)
        await self.notify(u, t.MENU, kb.presets(self.prompts))
        await msg.answer("ارسال شد")

    async def album(self, u: int) -> None:
        if not self.files:
            await self.notify(u, "فعلاً نمونه نداریم")
            return
        if self.cool.get(u, 0) > time.monotonic():
            await self.notify(u, "۳۰ ثانیه صبر کن.")
            return
        files = []
        for path in random.sample(self.files, min(4, len(self.files))):
            try:
                if (await asyncio.to_thread(path.stat)).st_size <= sanitize.LIMIT:
                    files.append(await sanitize.run(await storage.read(path)))
            except (OSError, sanitize.BadImage):
                continue
        if not files:
            await self.notify(u, "فعلاً نمونه نداریم")
            return
        try:
            if len(files) == 1:
                messages = [
                    await self.bot.send_document(
                        u,
                        BufferedInputFile(files[0], filename="sample.jpg"),
                        protect_content=True,
                    )
                ]
            else:
                messages = await self.bot.send_media_group(
                    u,
                    [
                        InputMediaDocument(
                            media=BufferedInputFile(p, filename="sample.jpg")
                        )
                        for p in files
                    ],
                    protect_content=True,
                )
        except TelegramAPIError as exc:
            logging.warning("Sample delivery failed: %s", type(exc).__name__)
            await self.notify(u, t.ERROR)
            return
        self.cool[u] = time.monotonic() + 30
        for msg in messages:
            await self.expire(msg)
        await self.notify(u, t.MENU, kb.presets(self.prompts))

    async def expire(self, msg: Message, job_id: str | None = None) -> None:
        await self.db.run(
            "INSERT OR REPLACE INTO deletions(uid,mid,due,job_id) VALUES(?,?,unixepoch()+?,?)",
            msg.chat.id,
            msg.message_id,
            self.c.preview_ttl,
            job_id,
        )
        self.spawn(self.delete(msg.chat.id, msg.message_id, self.c.preview_ttl))

    async def delete(self, u: int, mid: int, delay: int) -> None:
        await asyncio.sleep(max(0, delay))
        wait = 1
        for attempt in range(6):
            try:
                await self.bot.delete_message(u, mid)
            except (TelegramBadRequest, TelegramForbiddenError):
                break
            except TelegramAPIError:
                if attempt == 5:
                    logging.warning("Telegram deletion failed after six attempts")
                    break
                await asyncio.sleep(wait)
                wait = min(wait * 5, 120)
                continue
            break
        await self.db.run("DELETE FROM deletions WHERE uid=? AND mid=?", u, mid)

    async def invoice(self, u: int, j: str) -> None:
        row = await self.db.one(
            "UPDATE jobs SET status='creating' WHERE user_id=? AND job_id=? AND status='draft' AND expires_at>datetime('now','localtime') AND (SELECT enabled FROM settings) RETURNING amount",
            u,
            j,
        )
        if not row:
            await self.notify(u, "این سفارش در دسترس نیست. /menu")
            return
        issued_at = int(time.time())
        try:
            invoice, url = await self.pay.create(j, row["amount"])
        except PaymentError:
            await self.db.transition(j, "creating", "draft")
            await self.notify(u, t.ERROR, kb.pay(j, row["amount"]))
            return
        try:
            saved = await self.db.one(
                "UPDATE jobs SET invoice_id=?,url=?,status='waiting',expires_at=datetime('now','localtime','+35 minutes') WHERE job_id=? AND status='creating' RETURNING job_id",
                invoice,
                url,
                j,
            )
            if not saved:
                raise RuntimeError("Order is no longer awaiting an invoice")
        except Exception:
            logging.warning("Invoice persistence failed")
            try:
                stored = await self.db.one(
                    "INSERT OR REPLACE INTO invoice_recovery(job_id,invoice_id,url,created_at) SELECT ?,?,?,? WHERE NOT EXISTS (SELECT 1 FROM invoice_recovery WHERE invoice_id=? AND job_id<>?) RETURNING job_id",
                    j,
                    invoice,
                    url,
                    issued_at,
                    invoice,
                    j,
                )
                if not stored:
                    raise RuntimeError("Invoice belongs to another order")
            except Exception:
                logging.error("Invoice recovery write failed")
                try:
                    await self.db.transition(j, "creating", "draft")
                except Exception:
                    logging.error("Unable to restore invoice draft")
                await self.notify(u, t.ERROR, kb.pay(j, row["amount"]))
                return
            await self.notify(
                u,
                "لینک ساخته شد ولی ثبت نشد؛ اگر پرداخت کردی به پشتیبانی بگو",
                kb.link(url),
            )
            return
        await self.notify(u, "لینک پرداخت", kb.link(url))

    async def poll(self) -> None:
        while True:
            start = time.monotonic()
            try:
                if await self.db.one("SELECT 1 FROM invoice_recovery LIMIT 1"):
                    await self.db.recover_invoices()
                for row in await self.db.run(
                    "SELECT * FROM jobs WHERE status='waiting' ORDER BY expires_at"
                ):
                    j = row["job_id"]
                    paid = None
                    attempt = 0
                    for attempt in range(2):
                        try:
                            async with asyncio.timeout(10):
                                paid = await self.pay.paid(
                                    row["invoice_id"], j, row["amount"]
                                )
                            break
                        except (TimeoutError, PaymentError):
                            logging.warning("Invoice check failed")
                            if attempt == 0 and not await self.db.one(
                                "SELECT 1 FROM jobs WHERE job_id=? AND expires_at<=datetime('now','localtime')",
                                j,
                            ):
                                break
                    if paid:
                        await self.db.confirm(j, row["invoice_id"])
                    elif paid is False or attempt == 1:
                        await self.db.run(
                            "UPDATE jobs SET status='expired' WHERE job_id=? AND status='waiting' AND expires_at<=datetime('now','localtime')",
                            j,
                        )
            except Exception as e:
                logging.error("Poll %s", type(e).__name__)
            await asyncio.sleep(max(0.1, 5 - time.monotonic() + start))

    async def work(self) -> None:
        while True:
            try:
                row = await self.limits.pop()
                if not row:
                    await asyncio.sleep(0.5)
                    continue
                await self.process(row)
            except Exception as e:
                logging.error("Worker %s", type(e).__name__)
                await asyncio.sleep(2)

    async def process(self, row: Any) -> None:
        j, u, status = row["job_id"], row["user_id"], row["status"]
        path = Path(row["file_path"])
        out = path.with_suffix(".out")
        try:
            if status == "editing":
                previous = await self.db.one(
                    "SELECT file_path FROM jobs WHERE file_hash=? AND user_id=? AND prompt=? AND status='done' AND job_id<>? ORDER BY rowid DESC LIMIT 1",
                    row["file_hash"],
                    u,
                    row["prompt"],
                    j,
                )
                data = None
                if previous:
                    try:
                        data = await storage.read(
                            Path(previous["file_path"]).with_suffix(".out")
                        )
                    except FileNotFoundError:
                        pass
                if data is None:
                    raw = await storage.read(path)
                    data = await venice.edit(
                        self.client,
                        self.limits.gate,
                        self.c.venice_api_key.get_secret_value(),
                        raw,
                        row["prompt"],
                    )
                    await self.db.run("UPDATE settings SET credits=credits+1")
                await storage.save(out, data)
                if not await self.db.transition(j, status, "sending"):
                    return
                status = "sending"
            else:
                data = await storage.read(out)
            if not row["paid_at"] and not await self.allowed(u):
                await self.db.transition(j, status, "failed")
                return
            await self.bot.send_document(
                u, BufferedInputFile(data, filename="result.jpg"), protect_content=False
            )
        except Exception as e:
            logging.warning("Delivery %s", type(e).__name__)
            if await self.db.transition(j, status, "failed") and (
                row["paid_at"] or await self.allowed(u)
            ):
                await self.notify(u, t.RETRY, kb.retry(j))
            return
        await self.db.transition(j, status, "done")
        await self.notify(u, t.MENU, kb.menu(await self.limits.available(u)))

    async def purge(self) -> None:
        candidates = []
        for row in await self.db.run(
            "SELECT job_id,status,file_path FROM jobs WHERE status IN ('done','rejected','expired','failed') AND (paid_at IS NULL OR status IN ('done','failed')) AND created_at<datetime('now','localtime',?)",
            f"-{self.c.file_ttl} seconds",
        ):
            path = Path(row["file_path"])
            if row["status"] == "done" and await asyncio.to_thread(
                lambda path=path: path.exists() or path.with_suffix(".out").exists()
            ):
                continue
            candidates.append(row)
        if not candidates:
            return
        async with self.db.transaction() as conn:
            for row in candidates:
                deleted = await conn.execute_fetchall(
                    "DELETE FROM jobs WHERE job_id=? AND status=? AND (paid_at IS NULL OR status IN ('done','failed')) RETURNING job_id",
                    (row["job_id"], row["status"]),
                )
                if deleted:
                    await conn.execute(
                        "DELETE FROM invoice_recovery WHERE job_id=?", (row["job_id"],)
                    )
                    await conn.execute(
                        "DELETE FROM admin_cards WHERE job_id=?", (row["job_id"],)
                    )
                    await conn.execute(
                        "DELETE FROM deletions WHERE job_id=?", (row["job_id"],)
                    )

    async def maintain(self) -> None:
        last = -float("inf")
        while True:
            try:
                await self.db.run(
                    "UPDATE jobs SET status='expired' WHERE status='draft' AND expires_at<=datetime('now','localtime')"
                )
                for row in await self.db.run(
                    "SELECT * FROM jobs WHERE status='pending_admin' AND expires_at<=datetime('now','localtime')"
                ):
                    await self.reject(row["job_id"], row["user_id"])
                if time.monotonic() - last >= 60:
                    await storage.sweep(self.c.storage_dir, self.c.file_ttl)
                    await self.db.prune_history()
                    await self.purge()
                    last = time.monotonic()
            except Exception as e:
                logging.warning("Maintenance %s", type(e).__name__)
            await asyncio.sleep(2)

    async def run(self) -> None:
        for folder in (self.c.storage_dir, self.c.db_path.parent):
            await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        self.files = await storage.samples()
        try:
            self.prompts = json.loads(await storage.read("config/prompts.json"))
            if not isinstance(self.prompts, dict) or not all(
                isinstance(v, dict)
                and isinstance(v.get("label"), str)
                and (
                    isinstance(v.get("prompt"), str)
                    or (key == "custom" and v.get("prompt") is None)
                )
                and 0 < len(key.encode()) <= 59
                for key, v in self.prompts.items()
            ):
                self.prompts = {}
        except (OSError, json.JSONDecodeError, UnicodeError):
            logging.error("Cannot load config/prompts.json")
            self.prompts = {}
        try:
            await self.db.open(self.c.db_path, self.c.admin_id)
            for row in await self.db.run(
                "SELECT *,due-unixepoch() delay FROM deletions"
            ):
                self.spawn(self.delete(row["uid"], row["mid"], row["delay"]))
            self.spawn(self.poll())
            self.spawn(self.maintain())
            for _ in range(self.c.api_concurrency):
                self.spawn(self.work())
            await self.bot.delete_webhook(drop_pending_updates=False)
            await self.dp.start_polling(
                self.bot,
                close_bot_session=False,
                allowed_updates=["message", "callback_query"],
            )
        finally:
            tasks = list(self.tasks)
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)
            if getattr(self.db, "conn", None) is not None:
                await self.db.conn.close()


async def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    logging.getLogger("aiogram").setLevel(logging.CRITICAL)
    c = Settings()
    sanitize.configure(max(1, min(2, c.api_concurrency)))
    os.environ["TZ"] = c.tz
    time.tzset()
    async with Bot(c.bot_token.get_secret_value()) as bot, httpx.AsyncClient(
        timeout=120, trust_env=False
    ) as client:
        await App(c, bot, client).run()


if __name__ == "__main__":
    asyncio.run(main())
