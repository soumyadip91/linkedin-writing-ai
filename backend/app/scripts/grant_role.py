"""Grant or revoke a platform role (for example `admin`) for an existing account. Audited.

Usage:
    uv run python -m app.scripts.grant_role --email owner@example.com --role admin
    uv run python -m app.scripts.grant_role --email owner@example.com --role admin --revoke

Run it from a trusted shell with database access. There is no HTTP endpoint for granting platform roles.
"""

from __future__ import annotations

import argparse
import asyncio
import sys

from sqlalchemy import delete, insert, select

from app.core.db import system_session
from app.domain.audit.service import record
from app.models import Role, User, user_roles


async def run(email: str, role_name: str, revoke: bool) -> int:
    async with system_session() as db:
        user = await db.scalar(select(User).where(User.email == email))
        if user is None:
            print("No account uses that email address.", file=sys.stderr)
            return 1
        role = await db.scalar(select(Role).where(Role.name == role_name))
        if role is None:
            known = ", ".join(sorted(await db.scalars(select(Role.name))))
            print(f"Unknown role {role_name!r}. Known roles: {known}.", file=sys.stderr)
            return 1
        held = await db.scalar(
            select(user_roles.c.user_id).where(user_roles.c.user_id == user.id, user_roles.c.role_id == role.id)
        )
        if revoke:
            if not held:
                print(f"The account does not hold the {role_name} role.")
                return 0
            await db.execute(delete(user_roles).where(user_roles.c.user_id == user.id, user_roles.c.role_id == role.id))
        else:
            if held:
                print(f"The account already holds the {role_name} role.")
                return 0
            await db.execute(insert(user_roles).values(user_id=user.id, role_id=role.id))
        await record(
            db,
            "role.revoked" if revoke else "role.granted",
            actor_user_id=None,
            workspace_id=None,
            target_type="user",
            target_id=str(user.id),
            metadata={"role": role_name, "via": "cli"},
        )
    print(f"{'Revoked' if revoke else 'Granted'} the {role_name} role.")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--email", required=True)
    parser.add_argument("--role", required=True)
    parser.add_argument("--revoke", action="store_true")
    args = parser.parse_args()
    sys.exit(asyncio.run(run(args.email.strip().lower(), args.role, args.revoke)))


if __name__ == "__main__":
    main()
