"""The per-user keys that open the MCP server (mcp_server.py). Apart from it
because the dashboard's key routes need these too, and the server imports
those routers."""
import hashlib
import secrets
import sqlite3
from typing import Optional

from .db import get_conn, now_iso

KEY_PREFIX = "arturo_"


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def key_info(conn: sqlite3.Connection, user_id: int) -> Optional[dict]:
    """What the dashboard may show about a user's key, or None without one."""
    row = conn.execute("SELECT hint, created_at FROM mcp_keys WHERE user_id = ?", (user_id,)).fetchone()
    return dict(row) if row else None


def generate_key(conn: sqlite3.Connection, user_id: int) -> str:
    """Create the user's key, replacing any earlier one, which stops working
    at once. This return value is the only copy: the table holds its hash
    and last four characters."""
    # 128 bits: far beyond guessing, and half the length of a session token.
    key = KEY_PREFIX + secrets.token_urlsafe(16)
    conn.execute(
        """INSERT INTO mcp_keys (user_id, key_hash, hint, created_at) VALUES (?, ?, ?, ?)
           ON CONFLICT(user_id) DO UPDATE SET
             key_hash = excluded.key_hash, hint = excluded.hint, created_at = excluded.created_at""",
        (user_id, _hash(key), key[-4:], now_iso()),
    )
    conn.commit()
    return key


def user_for_key(key: str) -> Optional[int]:
    conn = get_conn()
    try:
        row = conn.execute("SELECT user_id FROM mcp_keys WHERE key_hash = ?", (_hash(key),)).fetchone()
        return row["user_id"] if row else None
    finally:
        conn.close()
