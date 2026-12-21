from __future__ import annotations

import base64
import hashlib
import hmac
import re
import secrets
import sqlite3
import time
from datetime import datetime
from urllib.parse import parse_qs, quote

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from app.config import APP_ENV, AUTH_ENABLED, AUTH_PASSWORD, AUTH_USERNAME, BACKUP_ROOT, DB_PATH, SESSION_HOURS, SESSION_SECRET

COOKIE_NAME = "persy_routes_session"
PUBLIC_PATHS = {"/health", "/login"}
USERNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{3,40}$")
SENSITIVE_PATHS = (
    re.compile(r"^/statistics(?:/|$)"),
    re.compile(r"^/transport(?:/|$)"),
    re.compile(r"^/planner/export(?:/|$)"),
    re.compile(r"^/routes?/[^/]+/contabilidad(?:/|$)"),
    re.compile(r"^/processed(?:/|$)"),
)
UNIVERS_PATHS = (
    re.compile(r"^/univers(?:/|$)"),
    re.compile(r"^/logout$"),
)


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(DB_PATH, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def _password_hash(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), salt, 210_000)
    return f"pbkdf2_sha256$210000${salt.hex()}${digest.hex()}"


def _password_valid(password: str, stored: str) -> bool:
    try:
        algorithm, rounds, salt, expected = stored.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), int(rounds))
        return hmac.compare_digest(digest.hex(), expected)
    except (ValueError, TypeError):
        return False


def _initialize() -> None:
    with _connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS app_users (
                username TEXT PRIMARY KEY COLLATE NOCASE,
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT NOT NULL,
                username TEXT NOT NULL,
                action TEXT NOT NULL,
                method TEXT NOT NULL,
                path TEXT NOT NULL,
                status INTEGER NOT NULL,
                ip TEXT,
                user_agent TEXT,
                details TEXT NOT NULL DEFAULT ''
            );
            CREATE INDEX IF NOT EXISTS ix_audit_logs_created_at ON audit_logs(created_at DESC);
            CREATE INDEX IF NOT EXISTS ix_audit_logs_username ON audit_logs(username, created_at DESC);
            """
        )
        columns = {row[1] for row in db.execute("PRAGMA table_info(audit_logs)")}
        if "details" not in columns:
            db.execute("ALTER TABLE audit_logs ADD COLUMN details TEXT NOT NULL DEFAULT ''")
        user_columns = {row[1] for row in db.execute("PRAGMA table_info(app_users)")}
        if "sensitive_data" not in user_columns:
            db.execute("ALTER TABLE app_users ADD COLUMN sensitive_data INTEGER NOT NULL DEFAULT 0")
            db.execute("UPDATE app_users SET sensitive_data = 1 WHERE role = 'admin'")
        db.execute("UPDATE app_users SET sensitive_data = 0 WHERE role = 'univers'")
        if db.execute("SELECT COUNT(*) FROM app_users").fetchone()[0] == 0:
            db.execute(
                "INSERT INTO app_users(username, display_name, password_hash, role, active, created_at, sensitive_data) VALUES (?, ?, ?, 'admin', 1, ?, 1)",
                (AUTH_USERNAME, "Administrador", _password_hash(AUTH_PASSWORD), datetime.now().isoformat(timespec="seconds")),
            )


def _user(username: str) -> sqlite3.Row | None:
    with _connect() as db:
        return db.execute(
            "SELECT username, display_name, password_hash, role, active, sensitive_data FROM app_users WHERE username = ?", (username,)
        ).fetchone()


def _can_view_sensitive_data(user: sqlite3.Row | None) -> bool:
    return bool(user and user["sensitive_data"])


def _univers_access_day(current: datetime | None = None) -> bool:
    return (current or datetime.now()).weekday() < 5


def _audit(username: str, action: str, method: str, path: str, status: int, request: Request, details: str = "") -> None:
    try:
        forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
        ip = forwarded or (request.client.host if request.client else "")
        with _connect() as db:
            db.execute(
                "INSERT INTO audit_logs(created_at, username, action, method, path, status, ip, user_agent, details) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (datetime.now().isoformat(timespec="seconds"), username or "anónimo", action, method, path[:500], status, ip[:80], request.headers.get("user-agent", "")[:300], details[:3000]),
            )
    except sqlite3.Error:
        pass


def _safe_next(value: str | None) -> str:
    return value if value and value.startswith("/") and not value.startswith("//") else "/"


def _form_values(body: bytes, content_type: str) -> dict[str, list[str]]:
    if "application/x-www-form-urlencoded" not in content_type or not body or len(body) > 65_536:
        return {}
    try:
        return parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True)
    except ValueError:
        return {}


_ORDER_RULES = (
        (r"^/order/new$", "Creó un pedido"),
        (r"^/order/([^/]+)/edit$", "Modificó el pedido {}"),
        (r"^/order/([^/]+)/delete$", "Eliminó el pedido {}"),
        (r"^/order/([^/]+)/attachment$", "Adjuntó un archivo al pedido {}"),
        (r"^/order/([^/]+)/attachments$", "Adjuntó archivos al pedido {}"),
        (r"^/order/([^/]+)/attachments/[^/]+/delete$", "Eliminó un adjunto del pedido {}"),
        (r"^/order/([^/]+)/use-client-address$", "Aplicó la dirección habitual al pedido {}"),
        (r"^/order/([^/]+)/packages?/add$", "Añadió un paquete al pedido {}"),
        (r"^/packages?/([^/]+)/(?:edit|update)$", "Modificó un bulto del pedido"),
        (r"^/packages?/([^/]+)/delete$", "Eliminó el paquete {}"),
        (r"^/routes/([^/]+)/order-async$", "Guardó la planificación de pedidos de la ruta {}"),
        (r"^/routes/([^/]+)/deliver-bulk$", "Marcó pedidos como entregados en la ruta {}"),
        (r"^/routes/([^/]+)/undeliver-bulk$", "Quitó la entrega de pedidos de la ruta {}"),
        (r"^/routes/([^/]+)/(?:move-bulk|move-selected|move-selected-route)$", "Movió pedidos de la ruta {}"),
        (r"^/route/([^/]+)/(?:order|deliver-bulk|undeliver-bulk|move-bulk)$", "Modificó pedidos de la ruta {}"),
        (r"^/queue/", "Modificó pedidos pendientes"),
        (r"^/orders/", "Modificó varios pedidos"),
        (r"^/clients/([^/]+)/orders/", "Modificó pedidos del cliente {}"),
        (r"^/import$", "Importó pedidos"),
        (r"^/processed/run$", "Sincronizó pedidos con Univers"),
    )


def _order_action(method: str, path: str, status: int) -> str | None:
    if method in {"GET", "HEAD"}:
        return None
    for pattern, label in _ORDER_RULES:
        match = re.match(pattern, path)
        if match:
            action = label.format(*match.groups())
            return action if status < 400 else f"Falló: {action}"
    return None


def _display_date(value: str) -> str:
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%d/%m/%Y")
    except ValueError:
        return value


def _first(values: dict[str, list[str]], key: str) -> str:
    items = values.get(key) or []
    return items[0].strip() if items else ""


def _friendly_order_details(path: str, values: dict[str, list[str]]) -> str:
    selected = [value.strip() for value in values.get("order_no", []) if value.strip()]
    if "deliver-bulk" in path:
        return f"Pedidos: {', '.join(selected) or '—'}\nFecha de entrega: {_display_date(_first(values, 'delivery_date')) or '—'}"
    if "undeliver-bulk" in path:
        return f"Pedidos: {', '.join(selected) or '—'}\nEntrega eliminada"
    if "move-bulk" in path or "move-selected" in path or "move-selected-route" in path or "/orders/ship-date-bulk" in path or "/queue/" in path:
        target = _first(values, "ship_date") or _first(values, "move_day") or _first(values, "target_day")
        return f"Pedidos: {', '.join(selected) or '—'}\nNueva fecha de ruta: {_display_date(target) or '—'}"
    if path.endswith("/order-async") or re.match(r"^/route/[^/]+/order$", path):
        order_ids = [key[4:] for key in values if key.startswith("pos_")]
        day_names = {"L": "lunes", "M": "martes", "X": "miércoles", "J": "jueves", "V": "viernes"}
        lines = [f"{len(order_ids)} pedidos planificados"]
        for order_no in order_ids:
            parts = []
            position = _first(values, f"pos_{order_no}")
            if position:
                parts.append(f"posición {position}")
            if _first(values, f"alb_{order_no}"):
                parts.append("albarán preparado")
            km = _first(values, f"route_km_{order_no}")
            if km:
                parts.append(f"{km} km")
            segment = _first(values, f"route_segment_time_{order_no}")
            if segment:
                parts.append(f"trayecto {segment}")
            day = _first(values, f"route_day_{order_no}")
            if day:
                parts.append(day_names.get(day.upper(), day))
            visit = _first(values, f"route_time_{order_no}")
            if visit:
                parts.append(f"visita {visit}")
            lines.append(f"{order_no}: {' · '.join(parts) or 'sin datos adicionales'}")
        return "\n".join(lines)

    labels = (
        ("order_no", "Pedido"), ("order_no_new", "Nuevo número"), ("client_name", "Cliente"),
        ("reference", "Referencia"), ("ship_date", "Fecha de ruta"), ("delivery_date", "Fecha de entrega"),
        ("qty", "Cantidad"), ("package_type", "Tipo de bulto"), ("package_info", "Información del bulto"),
    )
    lines = []
    for key, label in labels:
        value = _first(values, key)
        if value:
            lines.append(f"{label}: {_display_date(value) if 'date' in key else value}")
    return "\n".join(lines) or "Cambio guardado correctamente"


def _stored_details_values(details: str) -> dict[str, list[str]]:
    values: dict[str, list[str]] = {}
    for part in (details or "").split("; "):
        key, separator, value = part.partition("=")
        if separator and key and key != "destino":
            values.setdefault(key, []).append(value)
    return values


def _sign(username: str, expires: int) -> str:
    payload = f"{username}\n{expires}".encode()
    signature = hmac.new(SESSION_SECRET.encode(), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload + signature).decode().rstrip("=")


def _session_user(token: str | None) -> sqlite3.Row | None:
    if not token:
        return None
    try:
        raw = base64.urlsafe_b64decode(token + "=" * (-len(token) % 4))
        payload, signature = raw[:-32], raw[-32:]
        expected = hmac.new(SESSION_SECRET.encode(), payload, hashlib.sha256).digest()
        username, expires = payload.decode().split("\n", 1)
        if not hmac.compare_digest(signature, expected) or int(expires) < int(time.time()):
            return None
        user = _user(username)
        return user if user and user["active"] else None
    except (ValueError, UnicodeDecodeError, sqlite3.Error):
        return None


def configure_auth(app: FastAPI, templates: Jinja2Templates) -> None:
    if not AUTH_ENABLED:
        return
    if not AUTH_USERNAME or not AUTH_PASSWORD or len(SESSION_SECRET) < 32:
        raise RuntimeError("Configura las credenciales y una clave de sesión de al menos 32 caracteres.")
    _initialize()

    @app.middleware("http")
    async def require_login(request: Request, call_next):
        path = request.url.path
        user = _session_user(request.cookies.get(COOKIE_NAME))
        request.state.user = user
        if path in PUBLIC_PATHS or path.startswith("/static/"):
            return await call_next(request)
        if not user:
            if request.method in {"GET", "HEAD"}:
                destination = quote(path + (f"?{request.url.query}" if request.url.query else ""), safe="")
                return RedirectResponse(f"/login?next={destination}", status_code=303)
            return JSONResponse({"detail": "La sesión ha caducado. Vuelve a iniciar sesión."}, status_code=401)
        if user["role"] == "univers":
            if not _univers_access_day():
                response = templates.TemplateResponse(
                    request=request,
                    name="login.html",
                    context={"error": "El acceso de Univers está disponible de lunes a viernes.", "next": "/univers"},
                    status_code=403,
                )
                response.delete_cookie(COOKIE_NAME, path="/")
                return response
            if not any(pattern.match(path) for pattern in UNIVERS_PATHS):
                return RedirectResponse("/univers", status_code=303)
        if path.startswith("/admin/") and user["role"] != "admin":
            return HTMLResponse("Acceso reservado a administradores.", status_code=403)
        if not _can_view_sensitive_data(user) and any(pattern.match(path) for pattern in SENSITIVE_PATHS):
            return HTMLResponse("No tienes permiso para ver datos sensibles.", status_code=403)
        request_body = await request.body() if request.method not in {"GET", "HEAD"} else b""
        try:
            response = await call_next(request)
        except Exception:
            action = _order_action(request.method, path, 500)
            if action:
                values = _form_values(request_body, request.headers.get("content-type", ""))
                _audit(user["username"], action, request.method, path, 500, request, _friendly_order_details(path, values))
            raise
        if request.method not in {"GET", "HEAD"}:
            location = response.headers.get("location", "")
            audit_status = 400 if "notice_type=error" in location else response.status_code
            action = _order_action(request.method, path, audit_status)
            if action:
                values = _form_values(request_body, request.headers.get("content-type", ""))
                _audit(user["username"], action, request.method, path, audit_status, request, _friendly_order_details(path, values))
        return response

    @app.get("/health", include_in_schema=False)
    async def health():
        return {"status": "ok"}

    @app.get("/login", response_class=HTMLResponse, include_in_schema=False)
    async def login_page(request: Request, next: str = "/"):
        session_user = _session_user(request.cookies.get(COOKIE_NAME))
        if session_user:
            return RedirectResponse("/univers" if session_user["role"] == "univers" else _safe_next(next), status_code=303)
        return templates.TemplateResponse(request=request, name="login.html", context={"error": None, "next": _safe_next(next)})

    @app.post("/login", response_class=HTMLResponse, include_in_schema=False)
    async def login(request: Request, username: str = Form(...), password: str = Form(...), next: str = Form("/")):
        user = _user(username.strip())
        if not user or not user["active"] or not _password_valid(password, user["password_hash"]):
            return templates.TemplateResponse(request=request, name="login.html", context={"error": "Usuario o contraseña incorrectos.", "next": _safe_next(next)}, status_code=401)
        if user["role"] == "univers" and not _univers_access_day():
            return templates.TemplateResponse(
                request=request,
                name="login.html",
                context={"error": "El acceso de Univers está disponible de lunes a viernes.", "next": "/univers"},
                status_code=403,
            )
        max_age = max(1, SESSION_HOURS) * 3600
        response = RedirectResponse("/univers" if user["role"] == "univers" else _safe_next(next), status_code=303)
        response.set_cookie(COOKIE_NAME, _sign(user["username"], int(time.time()) + max_age), max_age=max_age, httponly=True, secure=APP_ENV.lower() == "production", samesite="strict", path="/")
        return response

    @app.post("/logout", include_in_schema=False)
    async def logout(request: Request):
        response = RedirectResponse("/login", status_code=303)
        response.delete_cookie(COOKIE_NAME, path="/")
        return response

    @app.get("/admin/users", response_class=HTMLResponse, include_in_schema=False)
    async def users_page(request: Request):
        with _connect() as db:
            users = db.execute("SELECT username, display_name, role, active, created_at, sensitive_data FROM app_users ORDER BY display_name").fetchall()
        return templates.TemplateResponse(request=request, name="users.html", context={"users": users})

    @app.post("/admin/users", include_in_schema=False)
    async def create_user(username: str = Form(...), display_name: str = Form(...), password: str = Form(...), role: str = Form('user')):
        username, display_name = username.strip(), display_name.strip()
        role = role if role in {'user', 'univers'} else 'user'
        if not USERNAME_RE.fullmatch(username) or len(password) < 8 or not display_name:
            return RedirectResponse("/admin/users?notice=Revisa+los+datos+del+nuevo+usuario&notice_type=error", status_code=303)
        try:
            with _connect() as db:
                db.execute(
                    "INSERT INTO app_users(username, display_name, password_hash, role, active, created_at, sensitive_data) VALUES (?, ?, ?, ?, 1, ?, 0)",
                    (username, display_name, _password_hash(password), role, datetime.now().isoformat(timespec="seconds")),
                )
        except sqlite3.IntegrityError:
            return RedirectResponse("/admin/users?notice=Ese+usuario+ya+existe&notice_type=error", status_code=303)
        return RedirectResponse("/admin/users?notice=Usuario+creado", status_code=303)

    @app.post("/admin/users/{username}/toggle", include_in_schema=False)
    async def toggle_user(request: Request, username: str):
        if username.casefold() == request.state.user["username"].casefold():
            return RedirectResponse("/admin/users?notice=No+puedes+desactivar+tu+propia+cuenta&notice_type=error", status_code=303)
        with _connect() as db:
            target = db.execute("SELECT role FROM app_users WHERE username = ?", (username,)).fetchone()
            if target and target["role"] == "univers" and not _can_view_sensitive_data(request.state.user):
                return RedirectResponse("/admin/users?notice=Necesitas+permiso+de+datos+sensibles&notice_type=error", status_code=303)
            db.execute("UPDATE app_users SET active = CASE active WHEN 1 THEN 0 ELSE 1 END WHERE username = ?", (username,))
        return RedirectResponse("/admin/users?notice=Estado+actualizado", status_code=303)

    @app.post("/admin/users/{username}/sensitive-data", include_in_schema=False)
    async def toggle_sensitive_data(username: str):
        with _connect() as db:
            target = db.execute("SELECT role FROM app_users WHERE username = ?", (username,)).fetchone()
            if target and target["role"] == "univers":
                return RedirectResponse("/admin/users?notice=Univers+no+puede+tener+datos+sensibles&notice_type=error", status_code=303)
            db.execute(
                "UPDATE app_users SET sensitive_data = CASE sensitive_data WHEN 1 THEN 0 ELSE 1 END WHERE username = ?",
                (username,),
            )
        return RedirectResponse("/admin/users?notice=Permiso+de+datos+sensibles+actualizado", status_code=303)

    @app.post("/admin/users/{username}/password", include_in_schema=False)
    async def change_password(username: str, password: str = Form(...)):
        if len(password) < 8:
            return RedirectResponse("/admin/users?notice=La+contraseña+debe+tener+8+caracteres&notice_type=error", status_code=303)
        with _connect() as db:
            db.execute("UPDATE app_users SET password_hash = ? WHERE username = ?", (_password_hash(password), username))
        return RedirectResponse("/admin/users?notice=Contraseña+actualizada", status_code=303)

    @app.post("/admin/backup", include_in_schema=False)
    async def request_backup():
        if not (BACKUP_ROOT / ".backup-ready").is_file():
            return RedirectResponse(
                "/admin/users?notice=La+copia+en+Google+Drive+aun+no+esta+vinculada&notice_type=error",
                status_code=303,
            )
        try:
            BACKUP_ROOT.mkdir(parents=True, exist_ok=True)
            (BACKUP_ROOT / ".backup-request").touch(exist_ok=True)
        except OSError:
            return RedirectResponse("/admin/users?notice=No+se+pudo+solicitar+la+copia&notice_type=error", status_code=303)
        return RedirectResponse(
            "/admin/users?notice=Copia+solicitada.+Se+subira+a+Google+Drive+en+unos+segundos",
            status_code=303,
        )

    @app.get("/admin/activity", response_class=HTMLResponse, include_in_schema=False)
    async def activity_page(request: Request, username: str = ""):
        with _connect() as db:
            stored = db.execute("SELECT * FROM audit_logs WHERE username = ? ORDER BY id DESC LIMIT 5000", (username,)).fetchall() if username else db.execute("SELECT * FROM audit_logs ORDER BY id DESC LIMIT 5000").fetchall()
            names = db.execute("SELECT username, display_name FROM app_users ORDER BY display_name").fetchall()
        rows = []
        for stored_row in stored:
            if not _order_action(stored_row["method"], stored_row["path"], stored_row["status"]):
                continue
            row = dict(stored_row)
            row["friendly_details"] = row["details"] if row["details"] and "=" not in row["details"] else _friendly_order_details(row["path"], _stored_details_values(row["details"]))
            rows.append(row)
            if len(rows) == 500:
                break
        return templates.TemplateResponse(request=request, name="activity.html", context={"rows": rows, "users": names, "selected": username})
