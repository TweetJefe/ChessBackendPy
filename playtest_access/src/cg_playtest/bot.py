import asyncio
from urllib.parse import urlencode

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    MenuButtonWebApp,
    Message,
    WebAppInfo,
)
from sqlalchemy.exc import SQLAlchemyError

from .service import AccessService


def app_url(public_url, slug=""):
    return public_url.rstrip("/") + "/" + ("?" + urlencode({"wave": slug}) if slug else "")


def create_router(service: AccessService, public_url: str = "", default_wave: str = "") -> Router:
    router = Router()
    router.message.filter(F.chat.type == "private")
    router.callback_query.filter(F.message.chat.type == "private")

    async def invitation(message, slug=""):
        if not public_url:
            await message.answer("Открытие приглашений скоро. Мы сообщим, когда всё будет готово.")
            return
        url = app_url(public_url, slug or default_wave)
        await message.answer(
            "Ваш ход — раньше остальных.\n\n"
            "Откройте персональный пропуск CursedGrid: выберите игровой ник, "
            "получите ключ и займите место в закрытом плейтесте.\n\n"
            "Если вы уже участвовали, ваш пропуск и код повторного входа будут там же.",
            reply_markup=InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Открыть приглашение", web_app=WebAppInfo(url=url)
                        ),
                    ]
                ]
            ),
        )

    @router.message(CommandStart())
    async def start(message: Message, command: CommandObject):
        await invitation(message, command.args.strip() if command.args else "")

    @router.message(Command("playtests"))
    async def catalog(message: Message):
        try:
            waves = await asyncio.to_thread(service.list_playtests)
        except SQLAlchemyError:
            await message.answer("Сервис временно занят. Повторите команду чуть позже.")
            return
        if not waves or not public_url:
            await invitation(message)
            return
        await message.answer(
            "Выберите волну закрытого плейтеста:",
            reply_markup=(
                InlineKeyboardMarkup(
                    inline_keyboard=[
                        [
                            InlineKeyboardButton(
                                text=wave.title,
                                web_app=WebAppInfo(url=app_url(public_url, wave.slug)),
                            ),
                        ]
                        for wave in waves
                    ]
                )
            ),
        )

    @router.message(Command("key", "login"))
    async def key(message: Message, command: CommandObject):
        await invitation(message, command.args.strip() if command.args else "")

    @router.callback_query(F.data.startswith("key:"))
    async def legacy_button(query: CallbackQuery):
        await query.answer()
        if isinstance(query.message, Message):
            await invitation(query.message, query.data[4:])

    return router


async def run_bot(service: AccessService, token: str, public_url: str = "", default_wave=""):
    if not token or not public_url:
        raise ValueError("TELEGRAM_BOT_TOKEN and PLAYTEST_PUBLIC_URL are required for the bot")
    dispatcher = Dispatcher()
    dispatcher.include_router(create_router(service, public_url, default_wave))
    async with Bot(token) as bot:
        await bot.set_chat_menu_button(
            menu_button=MenuButtonWebApp(
                text="Мой пропуск",
                web_app=WebAppInfo(url=app_url(public_url, default_wave)),
            )
        )
        await dispatcher.start_polling(bot)
