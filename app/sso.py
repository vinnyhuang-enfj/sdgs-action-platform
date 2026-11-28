"""Single-use PKCE tickets for the course module; access tokens never enter URLs."""
import hashlib
import base64
import secrets
import time
import os
from threading import Lock
from pathlib import Path
from typing import Literal, Optional
from fastapi import Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from app.accounts import get_accounts_db
from app.auth import create_access_token, get_account_type

CALLBACK = "https://sdgs-attendance-record-demo.vercel.app/auth/sso/callback"
_SCHEMA_READY = set()
_SCHEMA_LOCK = Lock()


def schema_key(name):
    from app import database
    return (name, str(database.DB_PATH), *(os.getenv(key) for key in
            ("ROLE_DATABASE_PATH", "ROLE_DATABASE_URL", "TURSO_DATABASE_URL")))


class TicketRequest(BaseModel):
    client_id: str
    redirect_uri: str
    code_challenge: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    account_type: Optional[Literal["student", "staff"]] = None


class ExchangeRequest(BaseModel):
    code: str = Field(min_length=40, max_length=128)
    code_verifier: str = Field(pattern=r"^[A-Za-z0-9._~-]{43,128}$")
    client_id: str
    redirect_uri: str


def validate_client(request):
    if request.client_id != "attendance" or request.redirect_uri != CALLBACK:
        raise HTTPException(400, "不支援的登入目的地")


def profile(user_id, account_type):
    table = "admin" if account_type == "staff" else "student"
    with get_accounts_db() as connection:
        cursor = connection.cursor()
        cursor.execute(f"SELECT id,name,email,email_backup,phone,unit_code,unit_name,role FROM {table} WHERE id=?", (user_id,))
        row = cursor.fetchone()
    if not row:
        raise HTTPException(401, "帳號不存在或已被移除")
    return dict(row)


def install_sso(app, require_user):
    @app.get("/sso/authorize", response_class=HTMLResponse)
    def authorize_page():
        page = (Path(__file__).parent / "templates/index.html").read_text(encoding="utf-8")
        page = page.replace('<html lang="zh-TW">', '<html lang="zh-TW" class="course-authorizing">')
        page = page.replace('</head>', '''<style>
          .course-authorizing .platform-header,.course-authorizing #main-content,
          .course-authorizing .platform-footer,.course-authorizing .skip-link {display:none!important}
        </style></head>''')
        return HTMLResponse(page,
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})

    @app.post("/api/auth/logout")
    def revoke_session(user=Depends(require_user)):
        with get_accounts_db() as connection:
            cursor = connection.cursor()
            cursor.execute("DELETE FROM sso_revoked_sessions WHERE expires_at<=?", (int(time.time()),))
            cursor.execute("INSERT OR REPLACE INTO sso_revoked_sessions VALUES (?,?)", (user["session_id"], user["exp"]))
        return {"success": True}

    @app.get("/api/auth/sso/roster")
    def roster(include_profile: bool = False, user=Depends(require_user)):
        if user["role"] not in ("admin", "teacher"):
            raise HTTPException(403, "需要管理權限")
        with get_accounts_db() as connection:
            cursor = connection.cursor()
            from app.academic_years import enrollment_filter, get_year, annual_profiles
            cursor.execute("SELECT id,name,email,email_backup,phone,unit_code,unit_name,role,'student' AS account_type FROM student WHERE " + enrollment_filter() + " ORDER BY id")
            students = annual_profiles([dict(row) for row in cursor.fetchall()],user.get("academic_year_id",1))
        if include_profile:
            return {"user": {**user["profile"], "account_type": get_account_type(user), "academic_year": get_year(user.get("academic_year_id", 1))}, "students": students}
        return students

    @app.post("/api/auth/sso/ticket")
    def issue_ticket(request: TicketRequest, user=Depends(require_user)):
        validate_client(request)
        if request.account_type and request.account_type != get_account_type(user):
            raise HTTPException(403, "請登入此功能所需的學員或管理帳號")
        code = secrets.token_urlsafe(32)
        now = int(time.time())
        with get_accounts_db() as connection:
            cursor = connection.cursor()
            ensure_ticket_table(cursor)
            cursor.execute("DELETE FROM sso_tickets WHERE expires_at <= ?", (now,))
            cursor.execute("INSERT INTO sso_tickets (code_hash,challenge,user_id,account_type,email,expires_at,session_id,session_expires,academic_year_id) VALUES (?,?,?,?,?,?,?,?,?)", (
                hashlib.sha256(code.encode()).hexdigest(), request.code_challenge, user["user_id"],
                get_account_type(user), user["email"], now + 60, user["session_id"], user["exp"], user.get("academic_year_id", 1)))
        return {"code": code}

    @app.post("/api/auth/sso/exchange")
    def exchange_ticket(request: ExchangeRequest):
        validate_client(request)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(request.code_verifier.encode()).digest()).decode().rstrip("=")
        with get_accounts_db() as connection:
            cursor = connection.cursor()
            ensure_ticket_table(cursor)
            cursor.execute("""DELETE FROM sso_tickets WHERE code_hash=? AND challenge=? AND expires_at>?
                RETURNING user_id, account_type, email, session_id, session_expires, academic_year_id""", (
                hashlib.sha256(request.code.encode()).hexdigest(), challenge, int(time.time())))
            ticket = cursor.fetchone()
        if not ticket:
            raise HTTPException(401, "登入授權已失效，請重新開始登入")
        account = profile(ticket["user_id"], ticket["account_type"])
        if account["email"] != ticket["email"]:
            raise HTTPException(401, "帳號已變更，請重新登入")
        if ticket["session_expires"] <= int(time.time()) or session_revoked(ticket["session_id"]):
            raise HTTPException(401, "系統已登出，請重新登入")
        from app.academic_years import get_year, enrollment_profiles
        year = get_year(ticket["academic_year_id"])
        if ticket['account_type']=='student':
            snapshots = enrollment_profiles(year["id"], [account["id"]])
            if account["id"] not in snapshots:
                raise HTTPException(403, "您尚未報名此學年度")
            account = {**account, **snapshots[account["id"]]}
        return {"access_token": create_access_token({**account, "session_id": ticket["session_id"], "academic_year_id": year["id"]}, expires_in=ticket["session_expires"] - int(time.time())), "user": {**account, "account_type": ticket["account_type"], "academic_year": year}}


def session_revoked(session_id):
    with get_accounts_db() as connection:
        cursor = connection.cursor()
        key = schema_key("revocations")
        with _SCHEMA_LOCK:
            if key not in _SCHEMA_READY and not (os.getenv("VERCEL") and os.getenv("SDGS_RUN_MIGRATIONS") != "1"):
                cursor.execute("CREATE TABLE IF NOT EXISTS sso_revoked_sessions (session_id TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)")
                connection.commit()
                _SCHEMA_READY.add(key)
        cursor.execute("SELECT 1 FROM sso_revoked_sessions WHERE session_id=? AND expires_at>?", (session_id, int(time.time())))
        return cursor.fetchone() is not None


def ensure_ticket_table(cursor):
    if os.getenv("VERCEL") and os.getenv("SDGS_RUN_MIGRATIONS") != "1":
        return
    key = schema_key("tickets")
    with _SCHEMA_LOCK:
        if key in _SCHEMA_READY:
            return
        cursor.execute("""CREATE TABLE IF NOT EXISTS sso_tickets (
            code_hash TEXT PRIMARY KEY, challenge TEXT NOT NULL, user_id INTEGER NOT NULL,
            account_type TEXT NOT NULL, email TEXT NOT NULL, expires_at INTEGER NOT NULL, session_id TEXT NOT NULL, session_expires INTEGER NOT NULL)""")
        cursor.execute("PRAGMA table_info(sso_tickets)")
        if "academic_year_id" not in {row["name"] for row in cursor.fetchall()}:
            cursor.execute("ALTER TABLE sso_tickets ADD COLUMN academic_year_id INTEGER NOT NULL DEFAULT 1")
        _SCHEMA_READY.add(key)
