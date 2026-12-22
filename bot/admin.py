import asyncio
from aiogram import Bot
from aiogram.types import Message, BufferedInputFile
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from .db import DB
from . import keyboards as kb


async def card(
    bot: Bot, db: DB, admin: int, uid: int, j: str, data: bytes, n: int
) -> None:
    msg = await bot.send_document(
        admin,
        BufferedInputFile(data, filename="input.jpg"),
        caption=f"کاربر {uid} | نوبت {n}",
        reply_markup=kb.card(j),
        protect_content=False,
    )
    await db.run("INSERT INTO admin_cards VALUES(?,?,?)", admin, msg.message_id, j)


async def stats(db: DB) -> str:
    row = await db.one("""SELECT (SELECT count(*) FROM users) u,count(*) n,
    coalesce(sum(CASE WHEN paid_at IS NOT NULL THEN round(amount*100) ELSE 0 END),0) cents,
    (SELECT credits FROM settings) c FROM jobs""")
    return f"کاربر {row['u']} | سفارش {row['n']} | درآمد {row['cents']/100:.2f} USD | درخواست ادیت {row['c']}\nهزینه‌ی تقریبی: {row['c'] * 0.04:.2f} دلار"


async def broadcast(msg: Message, db: DB, text: str) -> None:
    count = 0
    for row in await db.run("SELECT user_id FROM users WHERE banned=0"):
        try:
            try:
                await msg.bot.send_message(row["user_id"], text)
            except TelegramRetryAfter as e:
                await asyncio.sleep(e.retry_after)
                await msg.bot.send_message(row["user_id"], text)
            count += 1
        except TelegramAPIError:
            pass
        await asyncio.sleep(0.06)
    await msg.answer(f"ارسال شد به {count} نفر")
