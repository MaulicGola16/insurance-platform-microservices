"""Password hashing, JWT signing/verification and refresh-token storage (BR-3, BR-5, BR-7, BR-8, BR-14)."""

import asyncio
import hashlib
import hmac
import secrets
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal

import bcrypt
import jwt
from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import errors
from app.core.config import Settings
from app.core.keys import KeyMaterial
from app.models.user import RefreshToken, User
from app.schemas.auth import PASSWORD_POLICY

Clock = Callable[[], datetime]


def sha256(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Passwords:
    def __init__(self, cost: int) -> None:
        self.cost = cost
        # compared against for unknown users so login timing stays constant (BR-5)
        self._dummy = bcrypt.hashpw(secrets.token_hex(16).encode(), bcrypt.gensalt(cost))

    @staticmethod
    def meets_policy(password: str) -> bool:
        return bool(PASSWORD_POLICY.match(password))

    async def hash(self, password: str) -> str:
        hashed = await asyncio.to_thread(bcrypt.hashpw, password.encode(), bcrypt.gensalt(self.cost))
        return hashed.decode()

    async def verify(self, password: str, hashed: str) -> bool:
        return await asyncio.to_thread(bcrypt.checkpw, password.encode(), hashed.encode())

    async def dummy_verify(self, password: str) -> None:
        await asyncio.to_thread(bcrypt.checkpw, password.encode(), self._dummy)


@dataclass(frozen=True)
class Principal:
    sub: str
    role: str
    email: str | None
    agent_id: str | None


RefreshCheck = tuple[Literal["ok", "unknown", "expired", "reused"], RefreshToken | None]


class Tokens:
    def __init__(self, settings: Settings, keys: KeyMaterial, clock: Clock) -> None:
        self.settings = settings
        self.keys = keys
        self.clock = clock

    # ---------------- access / service tokens
    def _sign(self, claims: dict[str, Any], subject: str, ttl: int) -> str:
        iat = int(self.clock().timestamp())
        payload = {
            **claims,
            "sub": subject,
            "iss": self.settings.jwt_issuer,
            "aud": self.settings.jwt_audience,
            "iat": iat,
            "exp": iat + ttl,
            "jti": str(uuid.uuid4()),
        }
        return jwt.encode(payload, self.keys.private_key, algorithm="RS256", headers={"kid": self.keys.kid})

    def sign_access(self, user: User) -> str:
        """BR-7: RS256 access token with kid header and platform claims."""
        claims: dict[str, Any] = {"role": user.role, "email": user.email}
        if user.role == "CUSTOMER" and user.assigned_agent_id:
            claims["agentId"] = str(user.assigned_agent_id)
        return self._sign(claims, str(user.id), self.settings.access_token_ttl_seconds)

    def sign_service(self, client_id: str) -> str:
        """BR-14: short-lived SERVICE token."""
        return self._sign({"role": "SERVICE"}, client_id, self.settings.service_token_ttl_seconds)

    def verify(self, token: str) -> Principal:
        """Verifies signature, alg, iss, aud and exp against the injected clock (30 s leeway)."""
        try:
            claims = jwt.decode(
                token,
                self.keys.public_key,
                algorithms=["RS256"],
                issuer=self.settings.jwt_issuer,
                audience=self.settings.jwt_audience,
                options={
                    "verify_exp": False,
                    "verify_iat": False,
                    "verify_nbf": False,
                    "require": ["exp", "sub"],
                },
            )
        except jwt.PyJWTError as e:
            raise errors.unauthenticated() from e
        if int(claims["exp"]) + 30 < self.clock().timestamp():
            raise errors.unauthenticated()
        if not isinstance(claims.get("sub"), str) or not isinstance(claims.get("role"), str):
            raise errors.unauthenticated()
        return Principal(
            sub=claims["sub"], role=claims["role"], email=claims.get("email"), agent_id=claims.get("agentId")
        )

    # ---------------- refresh tokens (BR-8)
    def _refresh_expiry(self) -> datetime:
        return self.clock() + timedelta(days=self.settings.refresh_token_ttl_days)

    async def issue_refresh(self, s: AsyncSession, user_id: uuid.UUID) -> str:
        raw = secrets.token_urlsafe(32)
        s.add(
            RefreshToken(
                id=uuid.uuid4(),
                user_id=user_id,
                token_hash=sha256(raw),
                expires_at=self._refresh_expiry(),
                created_at=self.clock(),
            )
        )
        return raw

    async def check_refresh(self, s: AsyncSession, raw: str) -> RefreshCheck:
        rec = (await s.scalars(select(RefreshToken).where(RefreshToken.token_hash == sha256(raw)))).first()
        if rec is None:
            return "unknown", None
        if rec.revoked_at is not None:
            return "reused", rec
        if rec.expires_at <= self.clock():
            return "expired", rec
        return "ok", rec

    async def rotate(self, s: AsyncSession, rec: RefreshToken) -> str | None:
        """Revokes `rec` (if still live) and issues its replacement; None if revoked concurrently."""
        now = self.clock()
        result = await s.execute(
            update(RefreshToken)
            .where(RefreshToken.id == rec.id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        if result.rowcount == 0:  # type: ignore[attr-defined]
            return None
        raw = secrets.token_urlsafe(32)
        new_id = uuid.uuid4()
        s.add(
            RefreshToken(
                id=new_id,
                user_id=rec.user_id,
                token_hash=sha256(raw),
                expires_at=self._refresh_expiry(),
                created_at=now,
            )
        )
        await s.flush()
        await s.execute(update(RefreshToken).where(RefreshToken.id == rec.id).values(replaced_by_id=new_id))
        return raw

    async def revoke(self, s: AsyncSession, token_id: uuid.UUID) -> None:
        await s.execute(
            update(RefreshToken)
            .where(RefreshToken.id == token_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=self.clock())
        )

    async def revoke_all(self, s: AsyncSession, user_id: uuid.UUID) -> None:
        await s.execute(
            update(RefreshToken)
            .where(RefreshToken.user_id == user_id, RefreshToken.revoked_at.is_(None))
            .values(revoked_at=self.clock())
        )

    async def purge_expired(self, s: AsyncSession) -> int:
        """T-07: delete tokens that expired more than 30 days ago."""
        result = await s.execute(
            delete(RefreshToken).where(RefreshToken.expires_at < self.clock() - timedelta(days=30))
        )
        return int(result.rowcount)  # type: ignore[attr-defined]


def constant_time_equal(a: str, b: str) -> bool:
    """Compare digests so length differences don't short-circuit (BR-14)."""
    return hmac.compare_digest(sha256(a), sha256(b))
