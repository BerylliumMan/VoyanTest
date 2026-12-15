"""认证模块 — 密码哈希、Session 管理、FastAPI 依赖注入."""
from contextvars import ContextVar
from typing import Optional, Any
import base64
import hashlib
import hmac
import uuid
import json
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession
from passlib.hash import bcrypt

from app.tz import now as tz_now
from app.config import get_settings

settings = get_settings()

_SESSION_SIG_SEP = "."


def _session_signing_key() -> bytes:
    raw = settings.session_secret_key
    if raw:
        return raw.encode()
    return b"voyantest-dev-fallback-secret-key!!"


def _sign_session(session_id: str, user_id: int) -> str:
    msg = f"{user_id}{_SESSION_SIG_SEP}{session_id}".encode()
    digest = hmac.new(_session_signing_key(), msg, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")[:22]


def _verify_session(session_id: str, user_id: int, signature: str) -> bool:
    expected = _sign_session(session_id, user_id)
    return hmac.compare_digest(expected, signature)


# ==================== 密码工具 ====================

def hash_password(password: str) -> str:
    return bcrypt.hash(password)


def verify_password(password: str, hash_value: str) -> bool:
    return bcrypt.verify(password, hash_value)


def validate_password_strength(password: str) -> tuple[bool, str]:
    if len(password) < 8:
        return False, "密码至少 8 位"
    has_letter = any(c.isalpha() for c in password)
    has_digit = any(c.isdigit() for c in password)
    special_chars = set("!@#$%^&*()_+-=[]{}|;':\",./<>?~")
    has_special = any(c in special_chars for c in password)
    if not has_letter or not has_digit or not has_special:
        return False, "密码需包含字母、数字和特殊字符"
    return True, ""


# ==================== Session 管理 (async) ====================

def _parse_session_cookie(raw: str) -> tuple[str, str | None]:
    if _SESSION_SIG_SEP in raw:
        sid, sig = raw.rsplit(_SESSION_SIG_SEP, 1)
        return sid, sig
    return raw, None


async def create_session(db: AsyncSession, user_id: int, ip_address: str = None) -> str:
    from app import db_models
    session_id = uuid.uuid4().hex
    now = tz_now()
    session = db_models.Session(
        id=session_id,
        user_id=user_id,
        created_at=now,
        expires_at=now + timedelta(minutes=settings.session_expire_minutes),
        last_activity=now,
    )
    db.add(session)
    await db.commit()
    sig = _sign_session(session_id, user_id)
    return f"{session_id}{_SESSION_SIG_SEP}{sig}"


async def get_session(db: AsyncSession, session_id: str):
    from app import db_models
    raw_sid, _sig = _parse_session_cookie(session_id)
    now = tz_now()
    result = await db.execute(
        select(db_models.Session).where(
            db_models.Session.id == raw_sid,
            db_models.Session.expires_at > now,
        )
    )
    session = result.scalar_one_or_none()
    if session:
        session.last_activity = now
        session.expires_at = now + timedelta(minutes=settings.session_expire_minutes)
        await db.commit()
    return session


async def delete_session(db: AsyncSession, session_id: str):
    from app import db_models
    raw_sid, _sig = _parse_session_cookie(session_id)
    await db.execute(delete(db_models.Session).where(db_models.Session.id == raw_sid))
    await db.commit()


async def cleanup_expired_sessions(db: AsyncSession):
    from app import db_models
    await db.execute(delete(db_models.Session).where(db_models.Session.expires_at <= tz_now()))
    await db.commit()


async def log_audit(db: AsyncSession, user_id: int | None, action: str, details: dict = None, ip_address: str = None):
    from app import db_models
    log = db_models.AuditLog(
        user_id=user_id,
        action=action,
        details=json.dumps(details) if details else None,
        ip_address=ip_address,
    )
    db.add(log)
    await db.commit()


# ==================== FastAPI 依赖注入 ====================

from fastapi import Request, HTTPException, Depends
from app.database import get_async_db


def get_session_id_from_cookie(request: Request) -> str | None:
    raw = request.cookies.get("session_id")
    if raw is None:
        return None
    sid, _sig = _parse_session_cookie(raw)
    return sid


async def _get_validated_session(db: AsyncSession, request: Request) -> object | None:
    raw_sid = request.cookies.get("session_id")
    if not raw_sid:
        return None
    sid, sig = _parse_session_cookie(raw_sid)

    sess = await get_session(db, sid)
    if sess is None:
        return None
    # 安全：session cookie 必须带有效签名，缺失签名一律视为无效（防伪造/旧格式绕过）
    if sig is None or not _verify_session(sid, sess.user_id, sig):
        return None
    return sess


# 031（US8）：CI 令牌的项目范围（get_current_user 命中令牌时写入；端点可据此限权）
_TOKEN_SCOPE: "ContextVar[Optional[int] | None]" = ContextVar("vt_token_project_scope", default=None)
# 035（US4）：令牌范围等级（read|write）与令牌 id（MCP 接入用；session 请求保持 None=全权）
_TOKEN_LEVEL: "ContextVar[Optional[str]]" = ContextVar("vt_token_scope_level", default=None)
_TOKEN_ID: "ContextVar[Optional[int]]" = ContextVar("vt_token_id", default=None)


def token_scope_allows_mutation(scope: "Optional[str]") -> bool:
    """令牌范围判定：read=只读；write/NULL（历史令牌/会话）=允许写。"""
    return str(scope or "write").strip().lower() != "read"


def set_token_context(*, project_scope: Optional[int], level: Optional[str], token_id: Optional[int]) -> None:
    """MCP 等自建认证路径手动写入令牌上下文（HTTP 端点由 get_current_user 自动写入）。"""
    _TOKEN_SCOPE.set(project_scope)
    _TOKEN_LEVEL.set(level)
    _TOKEN_ID.set(token_id)


def current_token_level() -> "Optional[str]":
    return _TOKEN_LEVEL.get()


async def authenticate_api_token_full(db: AsyncSession, authorization: Optional[str]):
    """按 ``Authorization: Bearer vt_…`` 解析令牌（完整版）。

    返回 ``(user, token_row)``；无效返回 ``(None, None)``。
    """
    header = str(authorization or "").strip()
    if not header.lower().startswith("bearer "):
        return None, None
    plaintext = header[7:].strip()
    from app import db_models
    from app.crud import api_token as crud_token

    token = await crud_token.resolve_token(db, plaintext)
    if token is None:
        return None, None
    user = (
        await db.execute(select(db_models.User).where(db_models.User.id == token.created_by))
    ).scalar_one_or_none()
    if user is None or user.status == "disabled":
        return None, None
    return user, token


async def authenticate_api_token(db: AsyncSession, authorization: Optional[str]):
    """兼容版：返回 ``(user, project_scope)``（既有调用方语义不变）。"""
    user, token = await authenticate_api_token_full(db, authorization)
    if user is None:
        return None, None
    return user, token.project_id


def enforce_token_project_scope(scope: Optional[int], project_id: Optional[int]) -> None:
    """令牌项目范围限权：范围为空（session 或全局令牌）放行；否则必须命中。"""
    if scope is None or project_id is None:
        return
    if int(scope) != int(project_id):
        raise HTTPException(status_code=403, detail="该令牌仅限指定项目使用")


def enforce_current_token_project(project_id: Optional[int]) -> None:
    """端点便捷入口：用当前请求上下文里的令牌范围做限权（session 请求天然放行）。"""
    enforce_token_project_scope(_TOKEN_SCOPE.get(), project_id)


async def get_current_user(request: Request, db: AsyncSession = Depends(get_async_db)):
    sess = await _get_validated_session(db, request)
    if sess is None:
        # 031（US8）：无会话时回退 CI 令牌（与 session 认证并存）
        token_user, token = await authenticate_api_token_full(db, request.headers.get("authorization"))
        if token_user is not None:
            _TOKEN_SCOPE.set(token.project_id)
            _TOKEN_LEVEL.set(token.scope or "write")
            _TOKEN_ID.set(token.id)
            # 031：read 令牌只读，禁止任何非安全方法的写操作（session/写令牌保持全权）
            if (
                request.method.upper() not in ("GET", "HEAD", "OPTIONS")
                and not token_scope_allows_mutation(token.scope)
            ):
                raise HTTPException(status_code=403, detail="只读令牌不允许执行写操作")
            return token_user
        raise HTTPException(status_code=401, detail="未登录或会话已过期")
    from app import db_models
    result = await db.execute(
        select(db_models.User).where(db_models.User.id == sess.user_id)
    )
    user = result.scalar_one_or_none()
    if not user or user.status == "disabled":
        raise HTTPException(status_code=401, detail="账号已被禁用")
    return user


def require_admin(user=Depends(get_current_user)):
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="需要管理员权限")
    return user


def require_project_access(project_id: int = None):
    def dependency(user=Depends(get_current_user)):
        if user.role == "admin":
            return user
        if project_id is not None:
            allowed = user.project_ids or []
            if project_id not in allowed:
                raise HTTPException(status_code=403, detail="无权访问该项目")
        return user
    return dependency


def get_user_project_filter(user) -> list[int] | None:
    if user.role == "admin":
        return None
    return user.project_ids or []
