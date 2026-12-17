from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

router = APIRouter()

_templates = None
_recent_logs = None
_univers_status = None
_run_univers_cycle = None
_redirect_notice = None


def configure(**kwargs):
    bindings = {}
    for k, v in kwargs.items():
        name = k[:-1] if k.endswith("_") else k
        bindings[f"_{name}"] = v
    globals().update(bindings)


@router.get("/processed", response_class=HTMLResponse)
def processed_page(request: Request):
    logs = list(_recent_logs() or [])
    status = dict(_univers_status() or {})
    return _templates.TemplateResponse(
        request,
        "processed.html",
        {
            "request": request,
            "title": "Procesados",
            "logs": logs,
            "univers_status": status,
            "now": datetime.now().strftime("%d/%m/%Y %H:%M"),
        },
    )


@router.post("/processed/run")
def processed_run_now():
    result = _run_univers_cycle(manual=True)
    return _redirect_notice("/processed", result.get("message") or "Ejecucion lanzada", result.get("notice_type") or "info")
