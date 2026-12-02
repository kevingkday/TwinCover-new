from datetime import datetime, timedelta, timezone
import re
import secrets
from typing import Optional
import bcrypt
from jose import JWTError, jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.models.entities import User
from app.schemas.schemas import TokenData

oauth2_scheme = OAuth2PasswordBearer(tokenUrl=f"{settings.API_V1_STR}/auth/login")
_ALIAS_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
RESERVED_INTAKE_ALIASES = frozenset({
    "support",
    "privacy",
    "legal",
    "admin",
    "info",
    "hello",
    "noreply",
    "billing",
    "security",
    "postmaster",
    "broker",
    "kevin",
})


def generate_unique_intake_alias(email: str, db: Session) -> str:
    """Generate a URL-safe, collision-free intake_alias derived from email prefix + 4 random alnum chars."""
    prefix_raw = (email or "producer").split("@")[0].lower()
    prefix = re.sub(r"[^a-z0-9]+", "-", prefix_raw).strip("-")[:20] or "producer"
    if prefix in RESERVED_INTAKE_ALIASES:
        prefix = "producer"
    for _ in range(32):
        suffix = "".join(secrets.choice(_ALIAS_ALPHABET) for _ in range(4))
        candidate = f"{prefix}-{suffix}"
        if candidate in RESERVED_INTAKE_ALIASES:
            continue
        if not db.query(User).filter(User.intake_alias == candidate).first():
            return candidate
    return f"{prefix}-{secrets.token_hex(4)}"


def format_intake_email(intake_alias: Optional[str]) -> Optional[str]:
    if not intake_alias:
        return None
    return f"{intake_alias}@{settings.INTAKE_EMAIL_DOMAIN}"


def format_deal_intake_email(intake_alias: Optional[str], submission_id: int) -> Optional[str]:
    if not intake_alias:
        return None
    return f"{intake_alias}+deal-{submission_id}@{settings.INTAKE_EMAIL_DOMAIN}"


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Safely verify a plaintext password against a bcrypt hash."""
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))
    except Exception:
        return False


def get_password_hash(password: str) -> str:
    """Generate a bcrypt password hash."""
    salt = bcrypt.gensalt()
    return bcrypt.hashpw(password.encode("utf-8"), salt).decode("utf-8")


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """Create a signed JWT access token."""
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.ALGORITHM)
    return encoded_jwt


def get_current_user(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db)
) -> User:
    """Dependency to retrieve and validate the authenticated user from JWT."""
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = jwt.decode(token, settings.SECRET_KEY, algorithms=[settings.ALGORITHM])
        email: str = payload.get("sub")
        user_id: int = payload.get("user_id")
        if email is None:
            raise credentials_exception
        token_data = TokenData(email=email, user_id=user_id)
    except JWTError:
        raise credentials_exception

    user = db.query(User).filter(User.email == token_data.email).first()
    if user is None:
        # Auto-provision a local shadow user when authenticated via Cloudflare Edge Auth (D1)
        user = User(
            email=token_data.email,
            hashed_password=get_password_hash(secrets.token_urlsafe(32)),
            full_name=token_data.email.split("@")[0].title(),
            agency_name="TwinCover Commercial Advisors",
            intake_alias=generate_unique_intake_alias(token_data.email, db),
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    elif not user.intake_alias:
        user.intake_alias = generate_unique_intake_alias(user.email, db)
        db.commit()
        db.refresh(user)
    return user
