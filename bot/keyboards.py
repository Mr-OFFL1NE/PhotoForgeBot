from aiogram.types import InlineKeyboardButton as Button, InlineKeyboardMarkup as Board


def keyboard(*pairs: tuple[str, str]) -> Board:
    return Board(inline_keyboard=[[Button(text=t, callback_data=k)] for t, k in pairs])


def menu(free: bool, buy: bool = True) -> Board:
    items = [("نمونه کارها", "samples"), ("خرید", "buy")]
    if not buy:
        items.pop()
    if free:
        items.insert(0, ("پیش‌نمایش رایگان", "free"))
    return keyboard(*items)


def presets(data: dict[str, dict[str, str | None]]) -> Board:
    if not data:
        return menu(False, False)
    return keyboard(
        *[(v["label"] or k, "pick:" + k) for k, v in data.items()], ("خرید", "default")
    )


def card(j: str) -> Board:
    return keyboard(
        ("بفرست", "send:" + j), ("رد", "reject:" + j), ("بلاک", "block:" + j)
    )


def pay(j: str, price: str) -> Board:
    return keyboard((f"پرداخت {price} USD", "pay:" + j))


def link(url: str) -> Board:
    return Board(inline_keyboard=[[Button(text="پرداخت", url=url)]])


def retry(j: str) -> Board:
    return keyboard(("تلاش مجدد", "retry:" + j))
