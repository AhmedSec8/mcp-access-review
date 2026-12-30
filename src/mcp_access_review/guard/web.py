"""Approval pages: sign in, see the stored facts of a request, approve or reject.

Server-rendered HTML, Arabic and English. Protections: password sign-in with
lockout, a random session id stored hashed, cookies HttpOnly and SameSite=Strict
(Secure when GUARD_COOKIE_SECURE=1), a CSRF token on every form, an Origin check
on every POST, and a strict Content-Security-Policy.
"""

from __future__ import annotations

import argparse
import hmac
import html
import json
import os
import secrets
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response
from starlette.routing import Route

from mcp_access_review.guard.core import Refused
from mcp_access_review.guard.server import build_guard
from mcp_access_review.guard.store import WRONG_PASSWORDS

COOKIE = "mar_session"
LOGIN_COOKIE = "mar_login"
PER_PAGE = 25
SECURE = os.environ.get("GUARD_COOKIE_SECURE") == "1"

TEXT = {
    "en": {
        "title": "Approvals", "signin": "Sign in", "email": "Work email", "password": "Password",
        "pending": "Waiting for approval", "none": "Nothing is waiting.", "recent": "Recent requests",
        "request": "Request", "operation": "Operation", "requester": "Requested by", "status": "Status",
        "facts": "What will happen, exactly", "approve": "Approve", "reject": "Reject", "signout": "Sign out",
        "bad_login": "Sign-in failed.",
        "login_note": "After {n} wrong passwords the sign-in of that address stays closed for 15 minutes, also for the right password.",
        "older": "Older first. Page {p} of {n}, {all} waiting.", "next": "Next page", "previous": "Previous page", "done": "Saved.", "back": "Back", "lang": "العربية",
        "note": "These facts were read by guard from the systems, not taken from the assistant. "
                "Only this exact action can run, once, before the approval expires.",
        "empty": "(none)",
    },
    "ar": {
        "title": "الموافقات", "signin": "تسجيل الدخول", "email": "بريد العمل", "password": "كلمة المرور",
        "pending": "بانتظار الموافقة", "none": "لا يوجد شيء بانتظارك.", "recent": "آخر الطلبات",
        "request": "الطلب", "operation": "العملية", "requester": "طلبه", "status": "الحالة",
        "facts": "ما الذي سيحدث بالضبط", "approve": "موافقة", "reject": "رفض", "signout": "خروج",
        "bad_login": "فشل تسجيل الدخول.",
        "login_note": "بعد {n} كلمات مرور خاطئة يُغلق دخول ذلك البريد 15 دقيقة، حتى بكلمة المرور الصحيحة.",
        "older": "الأقدم أولًا. صفحة {p} من {n}، وعدد المنتظر {all}.", "next": "الصفحة التالية", "previous": "الصفحة السابقة", "done": "تم الحفظ.", "back": "رجوع", "lang": "English",
        "note": "هذه الحقائق قرأها guard من الأنظمة نفسها، وليست من كلام المساعد. "
                "تُنفّذ هذه العملية كما هي فقط، مرة واحدة، قبل انتهاء مدة الموافقة.",
        "empty": "(لا شيء)",
    },
}

FIELD_LABELS = {
    "en": {"to": "To", "cc": "Cc", "bcc": "Bcc", "reply_to": "Reply-To", "from": "From", "subject": "Subject",
           "body": "Body", "attachment": "Attachment", "customer": "Customer", "invoice_id": "Invoice",
           "current_email": "Current email", "new_email": "New email", "invoice_ids": "Records to delete",
           "condition": "Condition", "tenant_id": "Company", "also_triggers": "This change also starts"},
    "ar": {"to": "إلى", "cc": "نسخة", "bcc": "نسخة مخفية", "reply_to": "الرد إلى", "from": "من", "subject": "الموضوع",
           "body": "النص", "attachment": "المرفق", "customer": "العميل", "invoice_id": "الفاتورة",
           "current_email": "البريد الحالي", "new_email": "البريد الجديد", "invoice_ids": "السجلات التي ستُحذف",
           "condition": "الشرط", "tenant_id": "الشركة", "also_triggers": "هذا التعديل يشغّل أيضًا"},
}
# Every field that changes the result is shown. Internal ids are left out of the table only.
SHOWN = {
    "send_invoice": ["from", "to", "cc", "bcc", "reply_to", "subject", "body", "attachment", "customer", "invoice_id"],
    "update_customer_email": ["customer", "current_email", "new_email", "also_triggers"],
    "delete_void_invoices": ["customer", "condition", "invoice_ids"],
}

# What the tables of requests say. The code stays in the cell's data-value.
WORDS = {
    "en": {"send_invoice": "Send an invoice", "update_customer_email": "Change a customer's email",
           "delete_void_invoices": "Delete void invoices", "pending": "waiting for approval", "approved": "approved, not run yet",
           "rejected": "rejected", "executing": "running", "executed": "done", "not_executed": "not run", "partial": "partly done",
           "refused": "refused", "expired": "expired", "unknown": "unknown, needs a person to look"},
    "ar": {"send_invoice": "إرسال فاتورة", "update_customer_email": "تغيير بريد عميل",
           "delete_void_invoices": "حذف الفواتير الملغاة", "pending": "بانتظار الموافقة", "approved": "موافق عليه ولم يُنفّذ بعد",
           "rejected": "مرفوض", "executing": "قيد التنفيذ", "executed": "تم التنفيذ", "not_executed": "لم يُنفّذ", "partial": "نُفّذ جزئيًا",
           "refused": "مُنع", "expired": "انتهت مدته", "unknown": "غير معروف، ويحتاج شخصًا يراجعه"},
}

CSS = """
body{font-family:Arimo,"Noto Naskh Arabic",Arial,sans-serif;margin:0;color:#1d1d1f;background:#fafafa;line-height:1.5}
main{max-width:860px;margin:2rem auto;padding:0 1rem}
h1{font-size:1.4rem;margin:0 0 1rem}h2{font-size:1.1rem;margin:1.5rem 0 .5rem}
table{border-collapse:collapse;width:100%;background:#fff}
th,td{border:1px solid #d9d9d9;padding:.45rem .6rem;text-align:start;vertical-align:top}
th{background:#f1f1f1;font-weight:600;width:28%}
pre{white-space:pre-wrap;margin:0;font-family:inherit}
form.inline{display:inline}button{font:inherit;padding:.4rem 1rem;margin-inline-end:.5rem;cursor:pointer}
input{font:inherit;padding:.35rem;width:100%;max-width:22rem}label{display:block;margin:.6rem 0 .2rem}
.note{background:#fff8e1;border:1px solid #f0d98a;padding:.6rem .8rem}
.msg{background:#e8f5e9;border:1px solid #a5d6a7;padding:.5rem .8rem}
.err{background:#fdecea;border:1px solid #f5b7b1;padding:.5rem .8rem}
header{display:flex;justify-content:space-between;align-items:center}
a{color:#0b57d0}
"""


def _word(code: str, lang: str, field: str = "") -> str:
    """A table cell with the word for an operation or status, and the code itself for tests and scripts."""
    name = f' data-field="{field}"' if field else ""
    return f'<td{name} data-value="{html.escape(code)}">{html.escape(WORDS[lang].get(code, code))}</td>'


def _status(row: dict[str, Any]) -> str:
    """An approval nobody used in time is over, although nobody has tried to use it since."""
    late = row["status"] == "approved" and row["approval_expires_at"] and row["approval_expires_at"] < datetime.now(UTC)
    return "expired" if late else row["status"]


def _lang(request: Request) -> str:
    lang = request.query_params.get("lang") or request.cookies.get("mar_lang") or "en"
    return lang if lang in TEXT else "en"


def _page(request: Request, body: str, status: int = 200, cookies: list[tuple[str, str, int]] | None = None) -> HTMLResponse:
    lang = _lang(request)
    t = TEXT[lang]
    other = "ar" if lang == "en" else "en"
    doc = (
        f'<!doctype html><html lang="{lang}" dir="{"rtl" if lang == "ar" else "ltr"}"><head><meta charset="utf-8">'
        f'<meta name="viewport" content="width=device-width, initial-scale=1"><title>{t["title"]}</title>'
        f'<link rel="stylesheet" href="/static/app.css"></head><body><main>'
        f'<header><h1>{t["title"]}</h1><a href="?lang={other}">{t["lang"]}</a></header>{body}</main></body></html>'
    )
    resp = HTMLResponse(doc, status_code=status)
    resp.set_cookie("mar_lang", lang, httponly=True, samesite="strict", secure=SECURE)
    for name, value, age in cookies or []:
        resp.set_cookie(name, value, max_age=age, httponly=True, samesite="strict", secure=SECURE, path="/")
    return resp


def _headers(resp: Response) -> Response:
    resp.headers["Content-Security-Policy"] = (
        "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'"
    )
    resp.headers["X-Content-Type-Options"] = "nosniff"
    # Not "no-referrer": with it a browser sends "Origin: null" with every form, and _same_origin refuses them all.
    resp.headers["Referrer-Policy"] = "same-origin"
    resp.headers["Cache-Control"] = "no-store"
    resp.headers["X-Frame-Options"] = "DENY"
    return resp


def _same_origin(request: Request) -> bool:
    origin = request.headers.get("origin")
    if not origin:
        return False
    host = request.headers.get("host", "")
    return urlparse(origin).netloc == host


def _same(given: object, expected: str) -> bool:
    return hmac.compare_digest(str(given or "").encode(), expected.encode())


def _value(v: Any, lang: str) -> str:
    if v is None or v == [] or v == "":
        return html.escape(TEXT[lang]["empty"])
    if isinstance(v, list):
        return "<br>".join(html.escape(str(x)) for x in v)
    if isinstance(v, dict):
        if "file_name" in v:
            return html.escape(f'{v["file_name"]}  (SHA-256 {v["sha256"]})')
        return html.escape(json.dumps(v, ensure_ascii=False))
    return f"<pre>{html.escape(str(v))}</pre>"


def build_app() -> Starlette:
    guard = build_guard()
    store = guard.store

    def current(request: Request) -> dict[str, Any] | None:
        sid = request.cookies.get(COOKIE)
        return store.session(sid) if sid else None

    async def css(request: Request) -> Response:
        return _headers(Response(CSS, media_type="text/css"))

    async def login_form(request: Request, error: str = "") -> Response:
        t = TEXT[_lang(request)]
        token = secrets.token_urlsafe(24)
        err = f'<p class="err">{t["bad_login"]}</p>' if error else ""
        body = (
            f'{err}<form method="post" action="/login"><input type="hidden" name="csrf" value="{token}">'
            f'<label for="email">{t["email"]}</label><input id="email" name="email" type="email" autocomplete="username" required>'
            f'<label for="password">{t["password"]}</label><input id="password" name="password" type="password" autocomplete="current-password" required>'
            f'<p><button type="submit">{t["signin"]}</button></p></form><p><small>{t["login_note"].format(n=WRONG_PASSWORDS)}</small></p>'
        )
        return _headers(_page(request, body, 401 if error else 200, cookies=[(LOGIN_COOKIE, token, 600)]))

    async def login(request: Request) -> Response:
        if request.method == "GET":
            return await login_form(request)
        form = await request.form()
        if not _same_origin(request) or not _same(form.get("csrf"), request.cookies.get(LOGIN_COOKIE, "-")):
            return _headers(Response("forbidden", status_code=403))
        email = str(form.get("email", "")).strip().lower()
        ok = store.check_login(email, str(form.get("password", "")))
        emp = guard.employee(email) if ok else None
        if not ok or not emp or not emp.active:
            store.event(None, email or "-", "login_failed")
            return await login_form(request, error="1")
        sid, _ = store.new_session(email)
        store.event(None, email, "login")
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(COOKIE, sid, max_age=1800, httponly=True, samesite="strict", secure=SECURE, path="/")
        resp.delete_cookie(LOGIN_COOKIE, path="/")
        return _headers(resp)

    async def logout(request: Request) -> Response:
        s = current(request)
        form = await request.form()
        if s and _same_origin(request) and _same(form.get("csrf"), s["csrf"]):
            store.end_session(request.cookies[COOKIE])
        resp = RedirectResponse("/login", status_code=303)
        resp.delete_cookie(COOKIE, path="/")
        return _headers(resp)

    async def index(request: Request) -> Response:
        s = current(request)
        if not s:
            return _headers(RedirectResponse("/login", status_code=303))
        lang = _lang(request)
        t = TEXT[lang]
        emp = guard.employee(s["employee"])
        if not emp or not emp.active:
            return _headers(RedirectResponse("/login", status_code=303))
        guard.expire_waiting()
        asked = request.query_params.get("page", "1")
        page = max(1, int(asked)) if asked.isascii() and asked.isdigit() and len(asked) < 6 else 1
        rows, waiting = store.pending_for_tenant(emp.tenant_id, PER_PAGE, (page - 1) * PER_PAGE)
        pages = max(1, -(-waiting // PER_PAGE))
        if page > pages:
            page = pages
            rows, waiting = store.pending_for_tenant(emp.tenant_id, PER_PAGE, (page - 1) * PER_PAGE)
        items = "".join(
            f'<tr><td><a href="/requests/{html.escape(r["id"])}">{html.escape(r["id"])}</a></td>'
            f'{_word(r["operation"], lang)}<td>{html.escape(r["requester"])}</td></tr>'
            for r in rows
        )
        pending = (f'<table><tr><th>{t["request"]}</th><th>{t["operation"]}</th><th>{t["requester"]}</th></tr>{items}</table>'
                   if rows else f'<p>{t["none"]}</p>')
        if pages > 1:
            links = "".join(f' <a href="/?page={n}">{t[word]}</a>' for n, word in ((page - 1, "previous"), (page + 1, "next")) if 1 <= n <= pages)
            pending += f'<p>{t["older"].format(p=page, n=pages, all=waiting)}{links}</p>'
        recent = "".join(
            f'<tr><td><a href="/requests/{html.escape(r["id"])}">{html.escape(r["id"])}</a></td>'
            f'{_word(r["operation"], lang)}{_word(_status(r), lang)}</tr>'
            for r in store.recent_for_tenant(emp.tenant_id)
        )
        body = (
            f'<p>{html.escape(emp.email)} ({html.escape(emp.role)}, {html.escape(emp.tenant_id)})</p>'
            f'<h2>{t["pending"]}</h2>{pending}<h2>{t["recent"]}</h2>'
            f'<table><tr><th>{t["request"]}</th><th>{t["operation"]}</th><th>{t["status"]}</th></tr>{recent}</table>'
            f'<form method="post" action="/logout"><input type="hidden" name="csrf" value="{s["csrf"]}">'
            f'<p><button type="submit">{t["signout"]}</button></p></form>'
        )
        return _headers(_page(request, body))

    async def detail(request: Request, refused: str = "") -> Response:
        s = current(request)
        if not s:
            return _headers(RedirectResponse("/login", status_code=303))
        lang = _lang(request)
        t = TEXT[lang]
        emp = guard.employee(s["employee"])
        guard.expire_waiting()
        row = store.get(request.path_params["rid"])
        if not emp or not emp.active or not row or row["tenant_id"] != emp.tenant_id:
            return _headers(_page(request, "<p>404</p>", 404))
        labels = FIELD_LABELS[lang]
        facts = row["facts"]
        rows_html = "".join(
            f'<tr><th>{html.escape(labels.get(k, k))}</th><td data-field="{k}">{_value(facts.get(k), lang)}</td></tr>'
            for k in SHOWN.get(row["operation"], sorted(facts))
        )
        actions = ""
        if row["status"] == "pending":
            actions = "".join(
                f'<form class="inline" method="post" action="/requests/{html.escape(row["id"])}/{act}">'
                f'<input type="hidden" name="csrf" value="{s["csrf"]}"><button type="submit">{t[act]}</button></form>'
                for act in ("approve", "reject")
            )
        msg = f'<p class="msg">{t["done"]}</p>' if request.query_params.get("done") else ""
        err = f'<p class="err">{html.escape(refused)}</p>' if refused else ""
        body = (
            f'{msg}{err}<h2>{t["request"]} {html.escape(row["id"])}</h2>'
            f'<table><tr><th>{t["operation"]}</th>{_word(row["operation"], lang, "operation")}</tr>'
            f'<tr><th>{t["requester"]}</th><td>{html.escape(row["requester"])}</td></tr>'
            f'<tr><th>{t["status"]}</th>{_word(_status(row), lang, "status")}</tr></table>'
            f'<h2>{t["facts"]}</h2><p class="note">{t["note"]}</p><table>{rows_html}</table><p>{actions}</p>'
            f'<p><a href="/">{t["back"]}</a></p>'
        )
        return _headers(_page(request, body, 409 if refused else 200))

    async def decide(request: Request) -> Response:
        s = current(request)
        rid = request.path_params["rid"]
        act = request.path_params["act"]
        form = await request.form()
        if not s or not _same_origin(request) or not _same(form.get("csrf"), s["csrf"]):
            return _headers(Response("forbidden", status_code=403))
        try:
            if act == "approve":
                guard.approve(s["employee"], rid)
            elif act == "reject":
                guard.reject(s["employee"], rid)
            else:
                return _headers(Response("not found", status_code=404))
        except Refused as e:
            store.event(rid if store.get(rid) else None, s["employee"], "refused_decision", {"decision": act, "reason": str(e)})
            return await detail(request, refused=str(e))
        return _headers(RedirectResponse(f"/requests/{rid}?done=1", status_code=303))

    return Starlette(routes=[
        Route("/", index),
        Route("/static/app.css", css),
        Route("/login", login, methods=["GET", "POST"]),
        Route("/logout", logout, methods=["POST"]),
        Route("/requests/{rid}", detail),
        Route("/requests/{rid}/{act}", decide, methods=["POST"]),
    ])


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8300)
    parser.add_argument("--host", default="0.0.0.0")
    args = parser.parse_args()
    uvicorn.run(build_app(), host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
