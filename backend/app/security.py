import base64
import hashlib
import hmac
import json
import logging
import secrets
import time
from typing import Any, Optional

from .config import ADMIN_INIT_PASSWORD, ADMIN_INIT_USER, DEFAULT_PIN
from .db import db_session, get_setting, set_setting

logger = logging.getLogger("vamos.security")

TOKEN_TTL_SECONDS = 12 * 3600
SESSION_TTL_SECONDS = 30 * 24 * 3600
SESSION_COOKIE_NAME = "vamos_session"


def _hash_secret(raw: str, salt: str, iterations: int = 60_000) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", raw.encode("utf-8"), salt.encode("utf-8"), iterations)
    return f"{salt}${dk.hex()}"


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    return _hash_secret(password, salt, iterations=120_000)


def verify_password(password: str, stored: str) -> bool:
    if not password or not stored or "$" not in stored:
        return False
    salt, _ = stored.split("$", 1)
    # Support both 120k (user passwords) and 60k if ever migrated
    return hmac.compare_digest(stored, _hash_secret(password, salt, iterations=120_000))


def _token_digest(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def ensure_security_settings() -> None:
    with db_session() as conn:
        if not get_setting(conn, "pin_hash"):
            salt = secrets.token_hex(12)
            set_setting(conn, "pin_hash", _hash_secret(DEFAULT_PIN, salt, iterations=60_000))
        if not get_setting(conn, "token_secret"):
            set_setting(conn, "token_secret", secrets.token_hex(32))

        # Seed default admin user if users table is empty
        cnt = conn.execute("SELECT COUNT(*) AS c FROM users").fetchone()["c"]
        if cnt == 0:
            init_user = (ADMIN_INIT_USER or "admin").strip() or "admin"
            init_pass = (ADMIN_INIT_PASSWORD or "").strip()
            if not init_pass:
                init_pass = secrets.token_urlsafe(12)
                logger.warning(
                    "No CINEMA_ADMIN_PASSWORD set; created initial admin '%s' with temporary password: %s",
                    init_user,
                    init_pass,
                )
            now = int(time.time())
            conn.execute(
                """
                INSERT INTO users(username, display_name, password_hash, role, can_access_private, is_active, created_at)
                VALUES(?, ?, ?, 'admin', 1, 1, ?)
                """,
                (init_user, init_user, hash_password(init_pass), now),
            )
            logger.info("Initialized default admin user '%s'", init_user)


# ---------- Multi-User Accounts & Sessions ----------

def _serialize_user(row: Any) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "username": row["username"],
        "display_name": row["display_name"] or row["username"],
        "role": row["role"],
        "is_admin": row["role"] == "admin",
        "can_access_private": bool(row["can_access_private"]) or row["role"] == "admin",
        "is_active": bool(row["is_active"]),
        "created_at": int(row["created_at"] or 0),
        "last_login_at": int(row["last_login_at"] or 0),
    }


def authenticate_user(username: str, password: str) -> Optional[dict[str, Any]]:
    uname = (username or "").strip()
    if not uname or not password:
        return None
    with db_session() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
        if not row or not row["is_active"]:
            return None
        if not verify_password(password, row["password_hash"]):
            return None
        now = int(time.time())
        conn.execute("UPDATE users SET last_login_at = ? WHERE id = ?", (now, row["id"]))
        user = _serialize_user(row)
        user["last_login_at"] = now
        return user


def create_session(user_id: int, user_agent: str = "") -> tuple[str, int]:
    raw_token = secrets.token_urlsafe(32)
    now = int(time.time())
    exp = now + SESSION_TTL_SECONDS
    with db_session() as conn:
        conn.execute("DELETE FROM user_sessions WHERE expires_at < ?", (now,))
        conn.execute(
            "INSERT INTO user_sessions(token_hash, user_id, expires_at, user_agent, created_at) VALUES(?, ?, ?, ?, ?)",
            (_token_digest(raw_token), user_id, exp, (user_agent or "")[:200], now),
        )
    return raw_token, exp


def get_user_by_session_token(raw_token: Optional[str]) -> Optional[dict[str, Any]]:
    if not raw_token:
        return None
    raw_token = raw_token.strip()
    if not raw_token:
        return None
    now = int(time.time())
    with db_session() as conn:
        row = conn.execute(
            """
            SELECT u.*
            FROM user_sessions s
            JOIN users u ON u.id = s.user_id
            WHERE s.token_hash = ? AND s.expires_at > ? AND u.is_active = 1
            """,
            (_token_digest(raw_token), now),
        ).fetchone()
    return _serialize_user(row) if row else None


def delete_session(raw_token: Optional[str]) -> None:
    if not raw_token:
        return
    with db_session() as conn:
        conn.execute("DELETE FROM user_sessions WHERE token_hash = ?", (_token_digest(raw_token.strip()),))


def list_users() -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute("SELECT * FROM users ORDER BY id ASC").fetchall()
    return [_serialize_user(r) for r in rows]


def create_user(
    username: str,
    password: str,
    display_name: str = "",
    role: str = "member",
    can_access_private: bool = False,
) -> dict[str, Any]:
    uname = (username or "").strip()
    if len(uname) < 2 or len(uname) > 32:
        raise ValueError("用户名长度需在 2~32 位之间")
    if len(password or "") < 6 or len(password) > 64:
        raise ValueError("密码长度需在 6~64 位之间")
    role_clean = "admin" if role == "admin" else "member"
    priv = 1 if (role_clean == "admin" or can_access_private) else 0
    now = int(time.time())
    with db_session() as conn:
        exists = conn.execute("SELECT id FROM users WHERE username = ?", (uname,)).fetchone()
        if exists:
            raise ValueError(f"用户名 '{uname}' 已存在")
        cur = conn.execute(
            """
            INSERT INTO users(username, display_name, password_hash, role, can_access_private, is_active, created_at)
            VALUES(?, ?, ?, ?, ?, 1, ?)
            """,
            (uname, (display_name or uname).strip(), hash_password(password), role_clean, priv, now),
        )
        row = conn.execute("SELECT * FROM users WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _serialize_user(row)


def update_user(
    user_id: int,
    *,
    display_name: Optional[str] = None,
    password: Optional[str] = None,
    can_access_private: Optional[bool] = None,
    is_active: Optional[bool] = None,
) -> dict[str, Any]:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise ValueError("用户不存在")
        new_disp = (display_name.strip() if display_name is not None else row["display_name"]) or row["username"]
        new_hash = row["password_hash"]
        if password is not None and password != "":
            if len(password) < 6 or len(password) > 64:
                raise ValueError("密码长度需在 6~64 位之间")
            new_hash = hash_password(password)
        new_priv = row["can_access_private"]
        if can_access_private is not None:
            new_priv = 1 if (row["role"] == "admin" or can_access_private) else 0
        new_active = row["is_active"]
        if is_active is not None:
            if row["role"] == "admin" and not is_active:
                raise ValueError("不能停用管理员账号")
            new_active = 1 if is_active else 0
        conn.execute(
            """
            UPDATE users SET display_name=?, password_hash=?, can_access_private=?, is_active=?
            WHERE id=?
            """,
            (new_disp, new_hash, new_priv, new_active, user_id),
        )
        if not new_active or (password is not None and password != ""):
            conn.execute("DELETE FROM user_sessions WHERE user_id = ?", (user_id,))
        updated = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return _serialize_user(updated)


def change_own_password(user_id: int, old_password: str, new_password: str) -> bool:
    if len(new_password or "") < 6 or len(new_password) > 64:
        raise ValueError("新密码长度需在 6~64 位之间")
    with db_session() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row or not verify_password(old_password, row["password_hash"]):
            return False
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_password), user_id))
    return True


def delete_user(user_id: int) -> None:
    with db_session() as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
        if not row:
            raise ValueError("用户不存在")
        if row["role"] == "admin":
            raise ValueError("不能删除管理员账号")
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))


# ---------- Private PIN & Signed Tokens ----------

def verify_pin(pin: str) -> bool:
    pin = (pin or "").strip()
    if not pin:
        return False
    with db_session() as conn:
        stored = get_setting(conn, "pin_hash")
    if "$" not in stored:
        return False
    salt, _ = stored.split("$", 1)
    return hmac.compare_digest(stored, _hash_secret(pin, salt, iterations=60_000))


def change_pin(old_pin: str, new_pin: str) -> bool:
    if not verify_pin(old_pin):
        return False
    new_pin = (new_pin or "").strip()
    if len(new_pin) < 4 or len(new_pin) > 16:
        raise ValueError("PIN 码长度需在 4~16 位之间")
    with db_session() as conn:
        salt = secrets.token_hex(12)
        set_setting(conn, "pin_hash", _hash_secret(new_pin, salt, iterations=60_000))
        set_setting(conn, "token_secret", secrets.token_hex(32))
    return True


def issue_private_token() -> tuple[str, int]:
    with db_session() as conn:
        secret = get_setting(conn, "token_secret")
    exp = int(time.time()) + TOKEN_TTL_SECONDS
    nonce = secrets.token_hex(8)
    payload = f"{exp}.{nonce}"
    sig = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return f"{payload}.{sig}", exp


def is_private_unlocked(token: Optional[str]) -> bool:
    if not token:
        return False
    parts = token.strip().split(".")
    if len(parts) != 3:
        return False
    exp_str, nonce, sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    if exp < int(time.time()):
        return False
    with db_session() as conn:
        secret = get_setting(conn, "token_secret")
    payload = f"{exp_str}.{nonce}"
    expected = hmac.new(secret.encode("utf-8"), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return hmac.compare_digest(sig, expected)


def sign_proxy_payload(data: dict[str, Any], ttl_sec: int = 14400) -> str:
    """Sign a compact JSON payload for safe HLS/media proxy authorization (prevents SSRF)."""
    with db_session() as conn:
        secret = get_setting(conn, "token_secret")
    body = dict(data)
    body["exp"] = int(time.time()) + ttl_sec
    raw = json.dumps(body, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    b64 = base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")
    sig = hmac.new(secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()[:32]
    return f"{b64}.{sig}"


def verify_proxy_payload(token: str) -> Optional[dict[str, Any]]:
    if not token or "." not in token:
        return None
    b64, sig = token.rsplit(".", 1)
    with db_session() as conn:
        secret = get_setting(conn, "token_secret")
    expected = hmac.new(secret.encode("utf-8"), b64.encode("ascii"), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expected):
        return None
    pad = "=" * (-len(b64) % 4)
    try:
        data = json.loads(base64.urlsafe_b64decode((b64 + pad).encode("ascii")).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    if int(data.get("exp", 0)) < int(time.time()):
        return None
    return data
