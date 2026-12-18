"""Account lifecycle and authentication.

Security properties implemented here (see docs/SECURITY.md §3):
- Argon2id password hashing with transparent rehash.
- Identical responses for existing and unknown emails (no account enumeration) and equalised timing.
- Progressive lockout after repeated failures.
- Short-lived JWT access tokens bound to a server-side session (instant revocation).
- Rotating opaque refresh tokens with reuse detection that revokes the whole token family.
- Single-use, hashed, expiring email tokens for verification and password reset.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

from sqlalchemy import insert, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import Conflict, Unauthorized, ValidationFailed
from app.core.logging import get_logger
from app.core.security import (
    create_access_token,
    decode_access_token,
    dummy_password_hash,
    hash_password,
    hash_token,
    new_opaque_token,
    password_needs_rehash,
    password_problems,
    verify_password,
)
from app.domain.audit import service as audit
from app.domain.audit.service import ClientInfo
from app.domain.email.sender import EmailDeliveryError, EmailSender, OutgoingEmail
from app.models import (
    AuthenticationSession,
    EmailToken,
    Role,
    User,
    UserProfile,
    Workspace,
    WorkspaceMember,
    user_roles,
)

log = get_logger(__name__)

GENERIC_LOGIN_ERROR = "Invalid email or password. After repeated failures, sign-in is paused for a few minutes."


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass(frozen=True)
class IssuedTokens:
    access_token: str
    access_expires_at: datetime
    refresh_token: str
    refresh_expires_at: datetime
    session_id: uuid.UUID


@dataclass(frozen=True)
class CurrentUser:
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    session_id: uuid.UUID
    roles: frozenset[str]
    email: str
    email_verified: bool

    def has_role(self, role: str) -> bool:
        return role in self.roles


class RefreshSuperseded(Unauthorized):
    code = "refresh_superseded"


class AccountService:
    def __init__(self, session: AsyncSession, email_sender: EmailSender, client: ClientInfo | None = None):
        self.db = session
        self.email = email_sender
        self.client = client
        self.settings = get_settings()

    # ------------------------------------------------------------------ registration
    async def register(self, email: str, password: str, display_name: str) -> None:
        email = email.strip().lower()
        problems = password_problems(password, email)
        if problems:
            raise ValidationFailed(
                problems[0], extra={"errors": [{"field": "password", "message": p} for p in problems]}
            )

        existing = await self.db.scalar(select(User).where(User.email == email))
        if existing is not None:
            # Same response as success; equalise the cost of hashing.
            hash_password(password)
            await audit.record(
                self.db, "auth.register_existing_email", actor_user_id=None, workspace_id=None, client=self.client
            )
            return

        user = User(email=email, password_hash=hash_password(password), password_changed_at=_now())
        self.db.add(user)
        await self.db.flush()
        self.db.add(UserProfile(user_id=user.id, display_name=display_name))
        workspace = Workspace(name=f"{display_name}'s workspace", kind="personal", owner_user_id=user.id)
        self.db.add(workspace)
        await self.db.flush()
        self.db.add(WorkspaceMember(workspace_id=workspace.id, user_id=user.id, role="owner"))
        role = await self.db.scalar(select(Role).where(Role.name == "user"))
        if role is None:
            raise RuntimeError("Role 'user' is missing; run migrations")
        await self.db.execute(insert(user_roles).values(user_id=user.id, role_id=role.id))
        await audit.record(
            self.db, "auth.register", actor_user_id=user.id, workspace_id=workspace.id, client=self.client
        )
        await self._send_verification(user)

    async def resend_verification(self, email: str) -> None:
        user = await self.db.scalar(select(User).where(User.email == email.strip().lower()))
        if user is None or user.email_verified_at is not None or user.status != "active":
            return
        await self._send_verification(user)

    async def verify_email(self, token: str) -> None:
        record = await self._consume_email_token(token, "verify_email")
        user = await self.db.get(User, record.user_id)
        if user is None:
            raise ValidationFailed("This link is invalid or has expired.", code="invalid_token")
        if user.email_verified_at is None:
            user.email_verified_at = _now()
        await audit.record(self.db, "auth.email_verified", actor_user_id=user.id, workspace_id=None, client=self.client)

    # ------------------------------------------------------------------ login / sessions
    async def login(self, email: str, password: str) -> IssuedTokens:
        email = email.strip().lower()
        user = await self.db.scalar(select(User).where(User.email == email))
        if user is None:
            verify_password(dummy_password_hash(), password)
            await audit.record(self.db, "auth.login_failed", actor_user_id=None, workspace_id=None, client=self.client)
            raise Unauthorized(GENERIC_LOGIN_ERROR, code="invalid_credentials")

        now = _now()
        if user.status != "active" or (user.locked_until is not None and user.locked_until > now):
            verify_password(dummy_password_hash(), password)
            await audit.record(
                self.db,
                "auth.login_blocked",
                actor_user_id=user.id,
                workspace_id=None,
                client=self.client,
                metadata={"status": user.status},
            )
            raise Unauthorized(GENERIC_LOGIN_ERROR, code="invalid_credentials")

        if not verify_password(user.password_hash, password):
            user.failed_login_count += 1
            over = user.failed_login_count - self.settings.login_max_failures_before_lock
            if over >= 0:
                lock_seconds = min(self.settings.login_lock_base_seconds * (2**over), 24 * 3600)
                user.locked_until = now + timedelta(seconds=lock_seconds)
            await audit.record(
                self.db,
                "auth.login_failed",
                actor_user_id=user.id,
                workspace_id=None,
                client=self.client,
                metadata={"failed_count": user.failed_login_count},
            )
            raise Unauthorized(GENERIC_LOGIN_ERROR, code="invalid_credentials")

        if password_needs_rehash(user.password_hash):
            user.password_hash = hash_password(password)
        user.failed_login_count = 0
        user.locked_until = None
        user.last_login_at = now
        workspace_id = await self._primary_workspace_id(user.id)
        tokens = await self._issue(user, workspace_id, family_id=uuid.uuid4(), absolute_expires_at=None)
        await audit.record(self.db, "auth.login", actor_user_id=user.id, workspace_id=workspace_id, client=self.client)
        return tokens

    async def refresh(self, refresh_token: str) -> IssuedTokens:
        now = _now()
        record = await self.db.scalar(
            select(AuthenticationSession)
            .where(AuthenticationSession.refresh_token_hash == hash_token(refresh_token))
            .with_for_update()
        )
        if record is None:
            raise Unauthorized("Session expired. Sign in again.", code="session_expired")

        if record.revoked_at is not None:
            grace = timedelta(seconds=self.settings.refresh_reuse_grace_seconds)
            if record.revoked_reason == "rotated" and now - record.revoked_at <= grace:
                # A concurrent refresh (e.g. two tabs) already rotated this token.
                raise RefreshSuperseded("Session was refreshed by another request.")
            if record.revoked_reason == "rotated":
                await self._revoke_family(record.family_id, "reuse_detected")
                await audit.record(
                    self.db,
                    "auth.refresh_reuse_detected",
                    actor_user_id=record.user_id,
                    workspace_id=record.workspace_id,
                    client=self.client,
                )
                log.warning("refresh_token_reuse_detected", family_id=str(record.family_id))
            raise Unauthorized("Session expired. Sign in again.", code="session_expired")

        if record.expires_at <= now or record.absolute_expires_at <= now:
            record.revoked_at = now
            record.revoked_reason = "expired"
            raise Unauthorized("Session expired. Sign in again.", code="session_expired")

        user = await self.db.get(User, record.user_id)
        if user is None or user.status != "active":
            await self._revoke_family(record.family_id, "user_inactive")
            raise Unauthorized("Session expired. Sign in again.", code="session_expired")

        record.revoked_at = now
        record.revoked_reason = "rotated"
        return await self._issue(
            user, record.workspace_id, family_id=record.family_id, absolute_expires_at=record.absolute_expires_at
        )

    async def logout(self, session_id: uuid.UUID, user_id: uuid.UUID) -> None:
        record = await self.db.get(AuthenticationSession, session_id)
        if record is not None and record.user_id == user_id:
            await self._revoke_family(record.family_id, "logout")
            await audit.record(
                self.db, "auth.logout", actor_user_id=user_id, workspace_id=record.workspace_id, client=self.client
            )

    async def authenticate(self, access_token: str) -> CurrentUser:
        claims = decode_access_token(access_token)
        if claims is None:
            raise Unauthorized("Authentication required.", code="unauthorized")
        record = await self.db.get(AuthenticationSession, claims.session_id)
        now = _now()
        # The access token belongs to the session that issued it; rotation creates a new session row, so a
        # rotated row may still back a valid access token until that token expires (max 10 minutes).
        if (
            record is None
            or record.user_id != claims.user_id
            or (record.revoked_at is not None and record.revoked_reason != "rotated")
            or record.absolute_expires_at <= now
        ):
            raise Unauthorized("Authentication required.", code="unauthorized")
        user = await self.db.get(User, claims.user_id)
        if user is None or user.status != "active":
            raise Unauthorized("Authentication required.", code="unauthorized")
        return CurrentUser(
            user_id=user.id,
            workspace_id=claims.workspace_id,
            session_id=claims.session_id,
            roles=frozenset(claims.roles),
            email=user.email,
            email_verified=user.email_verified_at is not None,
        )

    async def list_sessions(self, user_id: uuid.UUID) -> list[AuthenticationSession]:
        now = _now()
        rows = await self.db.scalars(
            select(AuthenticationSession)
            .where(
                AuthenticationSession.user_id == user_id,
                AuthenticationSession.revoked_at.is_(None),
                AuthenticationSession.expires_at > now,
            )
            .order_by(AuthenticationSession.created_at.desc())
        )
        return list(rows)

    async def revoke_session(self, user_id: uuid.UUID, session_id: uuid.UUID) -> bool:
        record = await self.db.get(AuthenticationSession, session_id)
        if record is None or record.user_id != user_id:
            return False
        await self._revoke_family(record.family_id, "user_revoked")
        await audit.record(
            self.db,
            "auth.session_revoked",
            actor_user_id=user_id,
            workspace_id=record.workspace_id,
            client=self.client,
            target_type="session",
            target_id=str(session_id),
        )
        return True

    # ------------------------------------------------------------------ passwords
    async def forgot_password(self, email: str) -> None:
        user = await self.db.scalar(select(User).where(User.email == email.strip().lower()))
        if user is None or user.status != "active":
            return
        token = await self._new_email_token(user.id, "reset_password", self.settings.email_token_reset_ttl_seconds)
        link = f"{self.settings.frontend_url}/reset-password?token={quote(token)}"
        await self._deliver(
            OutgoingEmail(
                to=user.email,
                subject=f"Reset your {self.settings.app_name} password",
                text_body=(
                    "We received a request to reset your password.\n\n"
                    f"Reset it here (valid for 30 minutes): {link}\n\n"
                    "If you did not request this, you can ignore this email."
                ),
            )
        )
        await audit.record(
            self.db, "auth.password_reset_requested", actor_user_id=user.id, workspace_id=None, client=self.client
        )

    async def reset_password(self, token: str, new_password: str) -> None:
        record = await self._consume_email_token(token, "reset_password")
        user = await self.db.get(User, record.user_id)
        if user is None:
            raise ValidationFailed("This link is invalid or has expired.", code="invalid_token")
        self._check_password(new_password, user.email)
        await self._set_password(user, new_password)
        user.failed_login_count = 0
        user.locked_until = None
        await self._revoke_all_sessions(user.id, "password_reset")
        await audit.record(self.db, "auth.password_reset", actor_user_id=user.id, workspace_id=None, client=self.client)

    async def change_password(self, current: CurrentUser, current_password: str, new_password: str) -> None:
        user = await self.db.get(User, current.user_id)
        if user is None or not verify_password(user.password_hash, current_password):
            raise ValidationFailed("Current password is incorrect.", code="invalid_current_password")
        self._check_password(new_password, user.email)
        await self._set_password(user, new_password)
        # Revoke every other session family, including rotated rows whose access tokens are still live, but
        # keep the caller's own family (its current row may already have been rotated by a refresh).
        current_family = await self.db.scalar(
            select(AuthenticationSession.family_id).where(AuthenticationSession.id == current.session_id)
        )
        await self.db.execute(
            update(AuthenticationSession)
            .where(
                AuthenticationSession.user_id == user.id,
                AuthenticationSession.family_id != current_family,
                or_(
                    AuthenticationSession.revoked_at.is_(None),
                    AuthenticationSession.revoked_reason == "rotated",
                ),
            )
            .values(revoked_at=_now(), revoked_reason="password_changed")
        )
        await audit.record(
            self.db,
            "auth.password_changed",
            actor_user_id=user.id,
            workspace_id=current.workspace_id,
            client=self.client,
        )

    # ------------------------------------------------------------------ helpers
    def _check_password(self, password: str, email: str) -> None:
        problems = password_problems(password, email)
        if problems:
            raise ValidationFailed(
                problems[0], extra={"errors": [{"field": "new_password", "message": p} for p in problems]}
            )

    async def _set_password(self, user: User, password: str) -> None:
        user.password_hash = hash_password(password)
        user.password_changed_at = _now()

    async def _primary_workspace_id(self, user_id: uuid.UUID) -> uuid.UUID:
        workspace_id = await self.db.scalar(
            select(WorkspaceMember.workspace_id)
            .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
            .where(WorkspaceMember.user_id == user_id)
            .order_by(Workspace.kind.desc(), Workspace.created_at)  # 'personal' sorts after 'team' desc
            .limit(1)
        )
        if workspace_id is None:
            raise Conflict("Account has no workspace.", code="no_workspace")
        return workspace_id

    async def _issue(
        self, user: User, workspace_id: uuid.UUID, *, family_id: uuid.UUID, absolute_expires_at: datetime | None
    ) -> IssuedTokens:
        now = _now()
        absolute = absolute_expires_at or now + timedelta(seconds=self.settings.refresh_token_absolute_ttl_seconds)
        expires = min(now + timedelta(seconds=self.settings.refresh_token_ttl_seconds), absolute)
        refresh_token = new_opaque_token()
        record = AuthenticationSession(
            user_id=user.id,
            workspace_id=workspace_id,
            family_id=family_id,
            refresh_token_hash=hash_token(refresh_token),
            expires_at=expires,
            absolute_expires_at=absolute,
            last_used_at=now,
            ip=self.client.ip if self.client else None,
            user_agent=(self.client.user_agent or "")[:400] if self.client else None,
        )
        self.db.add(record)
        await self.db.flush()
        roles = sorted(r.name for r in user.roles)
        access, access_exp = create_access_token(
            user_id=user.id, workspace_id=workspace_id, session_id=record.id, roles=roles
        )
        return IssuedTokens(access, access_exp, refresh_token, expires, record.id)

    async def _revoke_family(self, family_id: uuid.UUID, reason: str) -> None:
        await self.db.execute(
            update(AuthenticationSession)
            .where(AuthenticationSession.family_id == family_id)
            .values(revoked_at=_now(), revoked_reason=reason)
        )

    async def _revoke_all_sessions(self, user_id: uuid.UUID, reason: str) -> None:
        await self.db.execute(
            update(AuthenticationSession)
            .where(AuthenticationSession.user_id == user_id)
            .values(revoked_at=_now(), revoked_reason=reason)
        )

    async def _new_email_token(self, user_id: uuid.UUID, purpose: str, ttl: int) -> str:
        await self.db.execute(
            update(EmailToken)
            .where(EmailToken.user_id == user_id, EmailToken.purpose == purpose, EmailToken.used_at.is_(None))
            .values(used_at=_now())
        )
        token = new_opaque_token()
        self.db.add(
            EmailToken(
                user_id=user_id,
                purpose=purpose,
                token_hash=hash_token(token),
                expires_at=_now() + timedelta(seconds=ttl),
            )
        )
        await self.db.flush()
        return token

    async def _consume_email_token(self, token: str, purpose: str) -> EmailToken:
        record = await self.db.scalar(
            select(EmailToken).where(EmailToken.token_hash == hash_token(token)).with_for_update()
        )
        if record is None or record.purpose != purpose or record.used_at is not None or record.expires_at <= _now():
            raise ValidationFailed("This link is invalid or has expired.", code="invalid_token")
        record.used_at = _now()
        return record

    async def _send_verification(self, user: User) -> None:
        token = await self._new_email_token(user.id, "verify_email", self.settings.email_token_verify_ttl_seconds)
        link = f"{self.settings.frontend_url}/verify-email?token={quote(token)}"
        await self._deliver(
            OutgoingEmail(
                to=user.email,
                subject=f"Confirm your email for {self.settings.app_name}",
                text_body=f"Welcome! Confirm your email address to finish setting up your account:\n\n{link}\n",
            )
        )

    async def _deliver(self, message: OutgoingEmail) -> None:
        try:
            await self.email.send(message)
        except EmailDeliveryError:
            # The response stays generic; the user can request the email again. Delivery failures are
            # logged by the sender and surfaced by monitoring.
            return
