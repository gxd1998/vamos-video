import hashlib
import hmac
import secrets
import time
from typing import Optional

from .config import DEFAULT_PIN
from .db import db_session, get_setting, set_setting

TOKEN_TTL_SECONDS = 12 * 3600


def _hash_pin(pin: str, salt: str) -> str:
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode("utf-8"), salt.encode("utf-8"), 60_000)
    return f"{salt}${dk.hex()}"


def ensure_security_settings() -> None:
    with db_session() as conn:
        if not get_setting(conn, "pin_hash"):
            salt = secrets.token_hex(12)
            set_setting(conn, "pin_hash", _hash_pin(DEFAULT_PIN, salt))
        if not get_setting(conn, "token_secret"):
            set_setting(conn, "token_secret", secrets.token_hex(32))


def verify_pin(pin: str) -> bool:
    pin = (pin or "").strip()
    if not pin:
        return False
    with db_session() as conn:
        stored = get_setting(conn, "pin_hash")
    if "$" not in stored:
        return False
    salt, _ = stored.split("$", 1)
    return hmac.compare_digest(stored, _hash_pin(pin, salt))


def change_pin(old_pin: str, new_pin: str) -> bool:
    if not verify_pin(old_pin):
        return False
    new_pin = (new_pin or "").strip()
    if len(new_pin) < 4 or len(new_pin) > 16:
        raise ValueError("PIN 码长度需在 4~16 位之间")
    with db_session() as conn:
        salt = secrets.token_hex(12)
        set_setting(conn, "pin_hash", _hash_pin(new_pin, salt))
        # Rotate secret to invalidate all old private tokens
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
