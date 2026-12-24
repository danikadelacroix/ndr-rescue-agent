"""Who is signed in to the console.

Signing in makes a long random token. The browser keeps it in a cookie and
sends it back with every request. The database keeps a hash of the token, who
it belongs to and when it runs out, so a copy of the database opens no session.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from app import config, db

COOKIE = "session"
HOURS_SIGNED_IN = 12


def right_account(email: str, password: str) -> bool:
    """Are these the email and the password of the console's one account?

    With no password set there is no account, so even an empty password is
    wrong. compare_digest takes the same time whether the first character is
    wrong or the last, so how long the answer takes tells a guesser nothing.
    """
    if not config.CONSOLE_PASSWORD:
        return False
    same_email = hmac.compare_digest(email.strip().lower().encode(), config.CONSOLE_EMAIL.lower().encode())
    same_password = hmac.compare_digest(password.encode(), config.CONSOLE_PASSWORD.encode())
    return same_email and same_password


def begin(email: str) -> str:
    """Start a session for this person. Returns the token that goes into their cookie."""
    token = secrets.token_urlsafe(32)
    runs_out = datetime.fromisoformat(db.now()) + timedelta(hours=HOURS_SIGNED_IN)
    with db.transaction() as connection:
        connection.execute("DELETE FROM sessions WHERE expires_at <= ?", (db.now(),))  # the ones that have run out
        connection.execute(
            "INSERT INTO sessions (token_hash, email, expires_at) VALUES (?, ?, ?)",
            (_hash(token), email, runs_out.isoformat()),
        )
    return token


def who(token: str | None) -> str | None:
    """The email this token is signed in as. None if it is not a token of ours, or has run out."""
    if not token:
        return None
    with db.transaction() as connection:
        session = connection.execute(
            "SELECT email FROM sessions WHERE token_hash = ? AND expires_at > ?", (_hash(token), db.now())
        ).fetchone()
    return session["email"] if session else None


def end(token: str | None) -> None:
    """Sign out. The token stops working at once, in every browser that holds a copy of it."""
    with db.transaction() as connection:
        connection.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash(token or ""),))


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
