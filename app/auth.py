from __future__ import annotations

import base64
import hashlib
import hmac
import time
from urllib.parse import quote

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.config import (
    APP_ENV,
    AUTH_ENABLED,
    AUTH_PASSWORD,
    AUTH_USERNAME,
    SESSION_HOURS,
    SESSION_SECRET,
)

COOKIE_NAME = "persy_routes_session"
PUBLIC_PATHS = {"/health", "/login"}


def _safe_next(value: str | None) -> str:
    return value if value and value.startswith("/") and not value.startswith("//") else "/"


def _sign(username: str, expires: int) -> str:
    payload = f"{username}\n{expires}".encode()
    signature = hmac.new(SESSION_SECRET.encode(), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload + signature).decode().rstrip("=")


def _valid(token: str | None) -> bool:
    if not token:
        return False
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        payload, signature = raw[:-32], raw[-32:]
        expected = hmac.new(SESSION_SECRET.encode(), payload, hashlib.sha256).digest()
        username, expires = payload.decode().split("\n", 1)
        return hmac.compare_digest(signature, expected) and hmac.compare_digest(username, AUTH_USERNAME) and int(expires) >= int(time.time())
    except (ValueError, UnicodeDecodeError):
        return False


def configure_auth(app: FastAPI, templates: Jinja2Templates) -> None:
    if not AUTH_ENABLED:
        return
    if not AUTH_USERNAME or not AUTH_PASSWORD or len(SESSION_SECRET) < 32:
        raise RuntimeError("Configura PERSY_AUTH_USERNAME, PERSY_AUTH_PASSWORD y una PERSY_SESSION_SECRET de al menos 32 caracteres.")

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        path = request.url.path
        if path in PUBLIC_PATHS or path.startswith("/static/") or _valid(request.cookies.get(COOKIE_NAME)):
            return await call_next(request)
        if request.method in {"GET", "HEAD"}:
            destination = quote(path + (f"?{request.url.query}" if request.url.query else ""), safe="")
            return RedirectResponse(f"/login?next={destination}", status_code=303)
        return JSONResponse({"detail": "La sesión ha caducado. Vuelve a iniciar sesión."}, status_code=401)

    @app.get("/health", include_in_schema=False)
    async def health():
        return {"status": "ok"}

    @app.get("/login", response_class=HTMLResponse, include_in_schema=False)
    async def login_page(request: Request, next: str = "/"):
        if _valid(request.cookies.get(COOKIE_NAME)):
            return RedirectResponse(_safe_next(next), status_code=303)
        return templates.TemplateResponse(request=request, name="login.html", context={"error": None, "next": _safe_next(next)})

    @app.post("/login", response_class=HTMLResponse, include_in_schema=False)
    async def login(request: Request, username: str = Form(...), password: str = Form(...), next: str = Form("/")):
        valid_user = hmac.compare_digest(username.strip(), AUTH_USERNAME)
        valid_password = hmac.compare_digest(password, AUTH_PASSWORD)
        if not (valid_user and valid_password):
            return templates.TemplateResponse(
                request=request,
                name="login.html",
                context={"error": "Usuario o contraseña incorrectos.", "next": _safe_next(next)},
                status_code=401,
            )
        max_age = max(1, SESSION_HOURS) * 3600
        response = RedirectResponse(_safe_next(next), status_code=303)
        response.set_cookie(
            COOKIE_NAME,
            _sign(AUTH_USERNAME, int(time.time()) + max_age),
            max_age=max_age,
            httponly=True,
            secure=APP_ENV.lower() == "production",
            samesite="strict",
            path="/",
        )
        return response

    @app.post("/logout", include_in_schema=False)
    async def logout():
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(COOKIE_NAME, path="/")
        return response
