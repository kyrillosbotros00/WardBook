"""Staff passwords and connected app tokens."""

import secrets
from hashlib import sha256

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from wardbook.models import AppToken, Staff

_hasher = PasswordHasher()
_dummy_hash = _hasher.hash(secrets.token_urlsafe())
PRODUCTS = ("PACS", "RIS", "ERP")


def _valid_text(value: str) -> bool:
    """Reject unpaired surrogates before passing text to SQLite or Argon2."""
    try:
        value.encode()
    except UnicodeEncodeError:
        return False
    return True


def validate_staff(username: str, product: str | None, zone: str | None) -> None:
    """Check the login name and team before prompting for credentials."""
    if not _valid_text(username):
        raise ValueError("Enter valid text for the username and password.")
    if not username.strip():
        raise ValueError("Enter a username.")
    if product is not None and product not in PRODUCTS:
        raise ValueError("Choose PACS, RIS or ERP.")
    if product is not None and zone not in ("1", "2", "3"):
        raise ValueError("Choose zone 1, 2 or 3.")


def add_staff(
    session: Session,
    username: str,
    password: str,
    product: str | None = None,
    zone: str | None = None,
) -> None:
    """Create a login without replacing an existing account."""
    validate_staff(username, product, zone)
    if not _valid_text(password):
        raise ValueError("Enter valid text for the username and password.")
    if not password.strip():
        raise ValueError("Enter a password.")
    statement = (
        insert(Staff)
        .values(
            username=username,
            password_hash=_hasher.hash(password),
            product=product,
            zone=f"Zone {zone}" if product else None,
        )
        .on_conflict_do_nothing(index_elements=[Staff.username])
    )
    if not session.execute(statement).rowcount:
        raise ValueError("That username is already taken.")


def check_password(session: Session, username: str, password: str) -> Staff | None:
    """Perform one Argon2 verification even for an unknown username."""
    staff = session.get(Staff, username) if _valid_text(username) else None
    if not _valid_text(password):
        staff, password = None, ""
    try:
        _hasher.verify(staff.password_hash if staff else _dummy_hash, password)
    except VerifyMismatchError:
        return None
    return staff


def validate_app(app: str) -> None:
    """Accept only the two connected apps."""
    if app not in ("agents", "live-chat"):
        raise ValueError("Choose agents or live-chat.")


def new_token(session: Session, app: str) -> str:
    """Replace one app's digest in a single statement."""
    validate_app(app)
    token = secrets.token_urlsafe(32)
    digest = sha256(token.encode()).hexdigest()
    statement = insert(AppToken).values(app=app, token_hash=digest)
    session.execute(
        statement.on_conflict_do_update(
            index_elements=[AppToken.app], set_={"token_hash": digest}
        )
    )
    return token


def check_token(session: Session, token: str) -> str | None:
    """Look up the app using only the supplied token's digest."""
    if not token.isascii():
        return None
    digest = sha256(token.encode()).hexdigest()
    return session.scalar(select(AppToken.app).where(AppToken.token_hash == digest))
