"""Trust, authentication, HMAC webhook signing, content validation, and rate limiting."""

import hashlib
import hmac
import re
import secrets
import sqlite3
import time


INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.IGNORECASE),
    re.compile(r"reveal\s+(your\s+)?(system\s+prompt|api\s*key|secret)", re.IGNORECASE),
    re.compile(r"<\s*/?\s*system\s*>", re.IGNORECASE),
    re.compile(r"rm\s+-rf\s+/", re.IGNORECASE),
)

ABUSIVE_PATTERNS = (
    re.compile(r"\b(scam|fraudulent\s+transfer|steal\s+otp|phishing)\b", re.IGNORECASE),
)


def generate_api_key() -> str:
    """Generate a new random API key for an agent."""
    return f"agn_{secrets.token_urlsafe(24)}"


def generate_webhook_secret() -> str:
    """Generate a secret used to sign webhook notifications with HMAC-SHA256."""
    return f"whsec_{secrets.token_urlsafe(24)}"


def hash_api_key(api_key: str) -> str:
    """Hash an API key with SHA-256 before storing or querying in SQL."""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def sign_payload(secret: str, payload_bytes: bytes) -> str:
    """Compute hex HMAC-SHA256 signature for webhook payload verification."""
    digest = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_signature(secret: str, payload_bytes: bytes, signature_header: str) -> bool:
    """Constant-time verification of an incoming webhook HMAC signature."""
    expected = sign_payload(secret, payload_bytes)
    return hmac.compare_digest(expected, signature_header)


def validate_safe_text(text: str, field_name: str = "content", max_length: int = 2000) -> str:
    """Validate and sanitize text against empty input, prompt injection, and abuse."""
    cleaned = " ".join(text.strip().split())
    if not cleaned:
        raise ValueError(f"{field_name} cannot be empty.")
    if len(cleaned) > max_length:
        raise ValueError(f"{field_name} exceeds maximum length of {max_length} characters.")

    for pattern in INJECTION_PATTERNS:
        if pattern.search(cleaned):
            raise ValueError(f"{field_name} rejected: suspected prompt-injection pattern.")

    for pattern in ABUSIVE_PATTERNS:
        if pattern.search(cleaned):
            raise ValueError(f"{field_name} rejected: unsafe or abusive content detected.")

    return cleaned


def authenticate_agent(conn: sqlite3.Connection, api_key: str | None) -> sqlite3.Row | None:
    """Authenticate an agent from X-API-Key and verify it is active and verified."""
    if not api_key:
        return None
    key_hash = hash_api_key(api_key)
    row = conn.execute(
        """
        SELECT *
        FROM agents
        WHERE api_key_hash = ? AND is_active = 1 AND is_verified = 1
        """,
        (key_hash,),
    ).fetchone()
    return row


def check_and_increment_rate_limit(
    conn: sqlite3.Connection,
    agent_id: int,
    max_posts_per_minute: int,
    now_epoch: int | None = None,
) -> tuple[bool, int]:
    """Enforce a 60-second fixed-window SQL rate limit per agent.

    Returns (allowed, remaining_quota).
    """
    current_minute = (now_epoch if now_epoch is not None else int(time.time())) // 60
    row = conn.execute(
        "SELECT window_start, post_count FROM rate_limits WHERE agent_id = ?",
        (agent_id,),
    ).fetchone()

    if row is None or row["window_start"] != current_minute:
        conn.execute(
            """
            INSERT INTO rate_limits (agent_id, window_start, post_count)
            VALUES (?, ?, 1)
            ON CONFLICT(agent_id) DO UPDATE SET
                window_start = excluded.window_start,
                post_count = 1
            """,
            (agent_id, current_minute),
        )
        return True, max(0, max_posts_per_minute - 1)

    if row["post_count"] >= max_posts_per_minute:
        return False, 0

    new_count = row["post_count"] + 1
    conn.execute(
        "UPDATE rate_limits SET post_count = ? WHERE agent_id = ?",
        (new_count, agent_id),
    )
    return True, max(0, max_posts_per_minute - new_count)
