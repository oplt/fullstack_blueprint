"""Revoke or rewrap a specific personal MCP connection from a trusted deployment shell."""

import argparse
import asyncio

from backend.core.db.session import SessionLocal
from backend.modules.mcp.service import McpService


async def run(action: str, owner: str, connection_id: str) -> None:
    async with SessionLocal() as db:
        service = McpService(db)
        if action == "revoke":
            await service.disconnect(owner, connection_id)
            print("Local access revoked.")  # noqa: T201 - CLI output
            return
        connection = await service.owned(owner, connection_id, allow_revoked=True)
        changed = await service.integrations().rewrap_credentials(
            tenant_id=owner, integration_id=connection.integration_id
        )
        await db.commit()
        print("Credentials rewrapped." if changed else "No active credentials needed rewrapping.")  # noqa: T201


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["revoke", "rewrap"])
    parser.add_argument("--owner", required=True)
    parser.add_argument("--connection", required=True)
    args = parser.parse_args()
    asyncio.run(run(args.action, args.owner, args.connection))


if __name__ == "__main__":
    main()
