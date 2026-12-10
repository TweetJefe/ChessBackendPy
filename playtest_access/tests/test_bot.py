import asyncio
from datetime import UTC, datetime

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.methods import SendMessage
from aiogram.types import Chat, Message, Update, User

from cg_playtest.bot import create_router


class TelegramSession(BaseSession):
    def __init__(self):
        super().__init__()
        self.messages = []

    async def close(self):
        pass

    async def make_request(self, bot, method, timeout=None):
        if isinstance(method, SendMessage):
            self.messages.append(method)
            return Message(
                message_id=100,
                date=datetime.now(UTC),
                chat=Chat(id=123, type="private"),
                text=method.text,
            )
        return True

    async def stream_content(self, *args, **kwargs):
        yield b""


def test_real_dispatcher_opens_miniapp_without_consuming_places(service):
    async def run():
        session = TelegramSession()
        async with Bot("123456:ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789", session=session) as bot:
            dispatcher = Dispatcher()
            dispatcher.include_router(
                create_router(service, "https://playtest.example/playtest/", "alpha")
            )

            async def command(text, chat_type="private", user_id=123):
                await dispatcher.feed_update(
                    bot,
                    Update(
                        update_id=1,
                        message=Message(
                            message_id=1,
                            date=datetime.now(UTC),
                            text=text,
                            chat=Chat(id=123, type=chat_type),
                            from_user=User(id=user_id, is_bot=False, first_name="Tester"),
                            entities=[
                                {"type": "bot_command", "offset": 0, "length": len(text.split()[0])}
                            ],
                        ),
                    ),
                )

            await command("/key alpha", "group")
            assert session.messages == []
            await command("/start")
            assert "персональный пропуск" in session.messages[-1].text
            button = session.messages[-1].reply_markup.inline_keyboard[0][0]
            assert button.web_app.url == "https://playtest.example/playtest/?wave=alpha"
            await command("/key alpha")
            assert session.messages[-1].reply_markup.inline_keyboard[0][0].web_app
            await command("/login alpha")
            assert session.messages[-1].reply_markup.inline_keyboard[0][0].web_app
            await command("/start alpha")
            assert (
                session.messages[-1]
                .reply_markup.inline_keyboard[0][0]
                .web_app.url.endswith("?wave=alpha")
            )
            assert service.statistics("alpha")["issued"] == 0

    asyncio.run(run())
