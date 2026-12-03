"""Identity use cases (BR-1..BR-15). Each public method runs in its own transaction."""

import uuid
from datetime import date, datetime, timedelta
from typing import Any, Literal

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.core import errors
from app.core.config import Settings
from app.models.user import User
from app.schemas.auth import CreateUserRequest, LoginRequest, SignupRequest
from app.services.tokens import Clock, Passwords, Principal, Tokens, constant_time_equal

log = structlog.get_logger()


def age_on(dob: date, on: date) -> int:
    """Full years between dob and `on`."""
    return on.year - dob.year - ((on.month, on.day) < (dob.month, dob.day))


def user_view(u: User) -> dict[str, Any]:
    """Public `User` schema — never exposes hashes or lockout counters."""
    return {
        "id": str(u.id),
        "email": u.email,
        "fullName": u.full_name,
        "phone": u.phone,
        "dateOfBirth": u.date_of_birth.isoformat() if u.date_of_birth else None,
        "address": (
            {
                "line1": u.address_line1,
                "line2": u.address_line2,
                "city": u.city,
                "state": u.state,
                "pincode": u.pincode,
            }
            if u.address_line1
            else None
        ),
        "role": u.role,
        "assignedAgentId": str(u.assigned_agent_id) if u.assigned_agent_id else None,
        "status": u.status,
        "createdAt": u.created_at.isoformat().replace("+00:00", "Z"),
    }


def _apply_address(user: User, a: Any) -> None:
    user.address_line1 = a.line1.strip()
    user.address_line2 = (a.line2 or "").strip() or None
    user.city = a.city.strip()
    user.state = a.state.strip()
    user.pincode = a.pincode


class AuthService:
    def __init__(
        self, engine: AsyncEngine, settings: Settings, tokens: Tokens, passwords: Passwords, clock: Clock
    ):
        self.sessions = async_sessionmaker(engine, expire_on_commit=False)
        self.settings = settings
        self.tokens = tokens
        self.passwords = passwords
        self.clock = clock

    # ------------------------------------------------------------ helpers
    async def _tokens_for(self, s: AsyncSession, user: User) -> dict[str, Any]:
        return {
            "accessToken": self.tokens.sign_access(user),
            "refreshToken": await self.tokens.issue_refresh(s, user.id),
            "tokenType": "Bearer",
            "expiresIn": self.settings.access_token_ttl_seconds,
            "user": user_view(user),
        }

    async def _insert_user(self, s: AsyncSession, **fields: Any) -> User:
        now = self.clock()
        user = User(
            id=uuid.uuid4(), status="ACTIVE", failed_login_count=0, created_at=now, updated_at=now, **fields
        )
        s.add(user)
        try:
            await s.flush()
        except IntegrityError as e:
            if "users_email_key" in str(e.orig) or "unique" in str(e.orig).lower():
                raise errors.email_taken() from e
            raise
        return user

    # ------------------------------------------------------------ signup (BR-1..BR-4)
    async def signup(self, req: SignupRequest) -> dict[str, Any]:
        dob = date.fromisoformat(req.dateOfBirth)
        if age_on(dob, self.clock().date()) < 18:
            raise errors.validation(
                [{"field": "dateOfBirth", "issue": "customer must be at least 18 years old"}]
            )
        password_hash = await self.passwords.hash(req.password)
        async with self.sessions.begin() as s:
            user = await self._insert_user(
                s,
                email=req.email,
                password_hash=password_hash,
                full_name=req.fullName.strip(),
                phone=req.phone,
                date_of_birth=dob,
                role="CUSTOMER",  # BR-1: never taken from the request
            )
            if req.address:
                _apply_address(user, req.address)
            out = await self._tokens_for(s, user)
        log.info("signup.success", userId=str(user.id))
        return out

    # ------------------------------------------------------------ login (BR-5, BR-6)
    async def login(self, req: LoginRequest) -> dict[str, Any]:
        async with self.sessions.begin() as s:
            user = (await s.scalars(select(User).where(User.email == req.email))).first()
            if user is None:
                await self.passwords.dummy_verify(req.password)
                log.warning("login.failed")
                raise errors.invalid_credentials()
            now = self.clock()
            if user.status == "LOCKED" and user.locked_until is not None and user.locked_until > now:
                raise errors.account_locked()
            ok = await self.passwords.verify(req.password, user.password_hash)
            if user.status == "DISABLED":
                log.warning("login.failed", userId=str(user.id))
                raise errors.invalid_credentials()
            if not ok:
                outcome = await self._record_failure(s, user, now)
            else:
                user.status, user.failed_login_count, user.locked_until, user.updated_at = (
                    "ACTIVE",
                    0,
                    None,
                    now,
                )
                out = await self._tokens_for(s, user)
                log.info("login.success", userId=str(user.id))
                return out
        # failure counters are committed before the error is raised
        raise errors.account_locked() if outcome == "locked" else errors.invalid_credentials()

    async def _record_failure(
        self, s: AsyncSession, user: User, now: datetime
    ) -> Literal["locked", "invalid"]:
        if user.status == "LOCKED":  # previous lock expired: start a new streak
            user.status, user.failed_login_count, user.locked_until = "ACTIVE", 1, None
            count = 1
        else:
            result = await s.execute(
                update(User)
                .where(User.id == user.id)
                .values(failed_login_count=User.failed_login_count + 1)
                .returning(User.failed_login_count)
            )
            count = int(result.scalar_one())
            await s.refresh(user)
        log.warning("login.failed", userId=str(user.id), count=count)
        if count >= self.settings.lockout_threshold:
            user.status = "LOCKED"
            user.locked_until = now + timedelta(minutes=self.settings.lockout_minutes)
            user.updated_at = now
            log.warning("account.locked", userId=str(user.id))
            return "locked"
        return "invalid"

    # ------------------------------------------------------------ refresh / logout (BR-8..BR-10)
    async def refresh(self, raw: str) -> dict[str, Any]:
        reused_user: uuid.UUID | None = None
        async with self.sessions.begin() as s:
            status, rec = await self.tokens.check_refresh(s, raw)
            if status == "reused" and rec is not None:
                await self.tokens.revoke_all(s, rec.user_id)
                reused_user = rec.user_id
            elif status == "ok" and rec is not None:
                user = await s.get(User, rec.user_id)
                if user is None or user.status != "ACTIVE":
                    raise errors.invalid_refresh_token()
                new_raw = await self.tokens.rotate(s, rec)
                if new_raw is None:
                    await self.tokens.revoke_all(s, user.id)
                    reused_user = user.id
                else:
                    return {
                        "accessToken": self.tokens.sign_access(user),
                        "refreshToken": new_raw,
                        "tokenType": "Bearer",
                        "expiresIn": self.settings.access_token_ttl_seconds,
                        "user": user_view(user),
                    }
        if reused_user is not None:
            log.warning("refresh.reuse_detected", userId=str(reused_user))
        raise errors.invalid_refresh_token()

    async def logout(self, caller_id: str, raw: str) -> None:
        async with self.sessions.begin() as s:
            status, rec = await self.tokens.check_refresh(s, raw)
            if status == "ok" and rec is not None and str(rec.user_id) == caller_id:
                await self.tokens.revoke(s, rec.id)

    async def update_me(self, caller_id: str, req: Any) -> dict[str, Any]:
        """Editable profile: name, phone, address (email and DOB are identity data verified by KYC)."""
        async with self.sessions.begin() as s:
            user = await s.get(User, uuid.UUID(caller_id))
            if user is None:
                raise errors.not_found()
            if req.fullName is not None:
                user.full_name = req.fullName.strip()
            if req.phone is not None:
                user.phone = req.phone
            if req.address is not None:
                _apply_address(user, req.address)
            user.updated_at = self.clock()
            return user_view(user)

    async def me(self, caller_id: str) -> dict[str, Any]:
        async with self.sessions() as s:
            user = await s.get(User, uuid.UUID(caller_id))
            if user is None:
                raise errors.not_found()
            return user_view(user)

    # ------------------------------------------------------------ users (BR-11..BR-13)
    async def list_users(
        self, role: str | None, page: int, size: int, agent_id: str | None = None
    ) -> dict[str, Any]:
        stmt = select(User)
        count = select(func.count()).select_from(User)
        if role:
            stmt, count = stmt.where(User.role == role), count.where(User.role == role)
        if agent_id:
            aid = uuid.UUID(agent_id)
            stmt, count = (
                stmt.where(User.assigned_agent_id == aid),
                count.where(User.assigned_agent_id == aid),
            )
        stmt = stmt.order_by(User.created_at, User.id).offset(page * size).limit(size)
        async with self.sessions() as s:
            items = [user_view(u) for u in (await s.scalars(stmt)).all()]
            total = int((await s.execute(count)).scalar_one())
        return {"items": items, "page": page, "size": size, "total": total}

    async def get_user(self, caller: Principal, user_id: uuid.UUID) -> dict[str, Any]:
        """BR-12: ADMIN any; AGENT self + assigned customers; CUSTOMER self only."""
        is_self = caller.sub == str(user_id)
        if caller.role not in ("ADMIN", "AGENT") and not is_self:
            raise errors.forbidden()
        async with self.sessions() as s:
            user = await s.get(User, user_id)
        if (
            caller.role == "AGENT"
            and not is_self
            and (user is None or str(user.assigned_agent_id) != caller.sub)
        ):
            raise errors.forbidden()
        if user is None:
            raise errors.not_found()
        return user_view(user)

    async def create_user(self, req: CreateUserRequest) -> dict[str, Any]:
        password_hash = await self.passwords.hash(req.password)
        async with self.sessions.begin() as s:
            user = await self._insert_user(
                s,
                email=req.email,
                password_hash=password_hash,
                full_name=req.fullName.strip(),
                phone=req.phone,
                role=req.role,
            )
            return user_view(user)

    async def update_status(self, caller: Principal, user_id: uuid.UUID, status: str) -> dict[str, Any]:
        if status == "DISABLED" and caller.sub == str(user_id):
            raise errors.forbidden("An ADMIN cannot disable their own account")
        async with self.sessions.begin() as s:
            user = await s.get(User, user_id)
            if user is None:
                raise errors.not_found()
            user.updated_at = self.clock()
            if status == "ACTIVE":
                user.status, user.failed_login_count, user.locked_until = "ACTIVE", 0, None
            else:
                user.status = "DISABLED"
                await self.tokens.revoke_all(s, user.id)
            return user_view(user)

    async def assign_agent(self, customer_id: uuid.UUID, agent_id: uuid.UUID | None) -> dict[str, Any]:
        async with self.sessions.begin() as s:
            customer = await s.get(User, customer_id)
            if customer is None:
                raise errors.not_found()
            if customer.role != "CUSTOMER":
                raise errors.invalid_assignment("Target user is not a CUSTOMER")
            if agent_id is not None:
                agent = await s.get(User, agent_id)
                if agent is None or agent.role != "AGENT" or agent.status != "ACTIVE":
                    raise errors.invalid_assignment("agentId must reference an ACTIVE AGENT")
            customer.assigned_agent_id = agent_id
            customer.updated_at = self.clock()
            return user_view(customer)

    async def contact(self, user_id: uuid.UUID) -> dict[str, Any]:
        async with self.sessions() as s:
            u = await s.get(User, user_id)
        if u is None:
            raise errors.not_found()
        return {
            "id": str(u.id),
            "email": u.email,
            "phone": u.phone,
            "fullName": u.full_name,
            "role": u.role,
            "assignedAgentId": str(u.assigned_agent_id) if u.assigned_agent_id else None,
            "status": u.status,
        }

    # ------------------------------------------------------------ service tokens (BR-14)
    def service_token(self, client_id: str, secret: str) -> dict[str, Any]:
        expected = self.settings.service_clients.get(client_id)
        # always run the comparison so unknown clients take the same time
        ok = constant_time_equal(expected or secrets_placeholder(), secret) and expected is not None
        if not ok:
            log.warning("service_token.denied", clientId=client_id)
            raise errors.invalid_client()
        return {
            "accessToken": self.tokens.sign_service(client_id),
            "expiresIn": self.settings.service_token_ttl_seconds,
        }

    # ------------------------------------------------------------ housekeeping / bootstrap
    async def purge_expired_tokens(self) -> int:
        async with self.sessions.begin() as s:
            removed = await self.tokens.purge_expired(s)
        log.info("refresh_tokens.purged", removed=removed)
        return removed

    async def ensure_admin(self) -> Literal["created", "exists", "skipped"]:
        """BR-15 / FR-AUTH-6: create the first ADMIN from env if none exists."""
        async with self.sessions.begin() as s:
            exists = (
                await s.execute(select(func.count()).select_from(User).where(User.role == "ADMIN"))
            ).scalar_one()
            if exists:
                return "exists"
            email = (self.settings.bootstrap_admin_email or "").strip().lower()
            password = self.settings.bootstrap_admin_password or ""
            if not email or not password:
                log.warning("bootstrap.skipped", reason="BOOTSTRAP_ADMIN_EMAIL/PASSWORD not set")
                return "skipped"
            if not self.passwords.meets_policy(password):
                log.warning("bootstrap.skipped", reason="weak BOOTSTRAP_ADMIN_PASSWORD")
                return "skipped"
            if (await s.scalars(select(User).where(User.email == email))).first() is not None:
                log.warning("bootstrap.skipped", reason="email belongs to a non-admin user")
                return "skipped"
            await self._insert_user(
                s,
                email=email,
                password_hash=await self.passwords.hash(password),
                full_name="Platform Admin",
                role="ADMIN",
            )
        log.info("bootstrap.admin_created")
        return "created"


def secrets_placeholder() -> str:
    return "\x00" * 32
