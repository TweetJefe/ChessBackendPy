import time
from collections import OrderedDict
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from .service import AccessError
from .telegram_auth import TelegramAuthenticator

WEB = Path(__file__).with_name("web")


class Enrollment(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wave: str = Field(min_length=1, max_length=48, pattern=r"^[a-z0-9][a-z0-9_-]*$")
    username: str = Field(min_length=3, max_length=32, pattern=r"^[A-Za-z0-9_]+$")


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    wave: str = Field(min_length=1, max_length=48, pattern=r"^[a-z0-9][a-z0-9_-]*$")


def install_miniapp(
    app, service, *, bot_token="", participants=None, default_wave="", download_url=""
):
    router = APIRouter(prefix="/playtest")
    auth = TelegramAuthenticator(bot_token)
    windows = OrderedDict()

    def identity(request: Request):
        headers = request.headers.getlist("authorization")
        user = auth.authenticate(headers[0] if len(headers) == 1 else "")
        now = time.monotonic()
        started, count = windows.pop(user, (now, 0))
        if now - started >= 60:
            started, count = now, 0
        windows[user] = (started, count + 1)
        if len(windows) > 4096:
            windows.popitem(last=False)
        if count >= 60:
            raise AccessError("too_many_requests", 429)
        return user

    def state(wave, user):
        waves = service.list_playtests()
        slug = wave or default_wave or (waves[-1].slug if waves else "")
        result = (
            service.state(slug, user)
            if slug
            else {
                "wave": None,
                "username": None,
                "invitation": None,
            }
        )
        result["waves"] = [{"id": item.slug, "title": item.title} for item in waves]
        result["download_url"] = download_url or None
        return result

    @router.get("/")
    def index():
        return FileResponse(WEB / "index.html")

    @router.get("/api/state")
    def current(wave: str = "", user: int = Depends(identity)):
        return state(wave, user)

    @router.post("/api/enroll")
    def enroll(body: Enrollment, user: int = Depends(identity)):
        service.enroll(body.wave, user, body.username, participants)
        return state(body.wave, user)

    @router.post("/api/login")
    def login(body: LoginRequest, user: int = Depends(identity)):
        service.login_code(body.wave, user)
        return state(body.wave, user)

    @router.get("/app.js")
    def script():
        return FileResponse(WEB / "app.js", media_type="text/javascript")

    @router.get("/style.css")
    def styles():
        return FileResponse(WEB / "style.css", media_type="text/css")

    app.include_router(router)
    app.mount("/playtest/assets", StaticFiles(directory=WEB / "assets"), name="miniapp-assets")
