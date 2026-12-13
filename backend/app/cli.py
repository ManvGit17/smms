"""Command-line tools:  uv run smms --help"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable

import click
from sqlalchemy import select

from backend.app.core import db
from backend.app.core.errors import AppError
from backend.app.models import ROLES, Workspace
from backend.app.services import workspace_service


def run[T](work: Callable[[], Awaitable[T]]) -> T:
    """Run an async job with its own engine, and always release it."""

    async def main() -> T:
        try:
            return await work()
        finally:
            await db.dispose_engine()

    return asyncio.run(main())


@click.group()
def cli() -> None:
    """SMMS administration."""


@cli.command("list-workspaces")
def list_workspaces() -> None:
    """List workspaces with their ids and members."""

    async def work() -> list[str]:
        lines: list[str] = []
        async with db.get_session_factory()() as session:
            workspaces = (
                await session.scalars(select(Workspace).order_by(Workspace.created_at))
            ).all()
            for ws in workspaces:
                lines.append(f"{ws.id}  {ws.name}")
                page = await workspace_service.members_page(session, ws.id, None, 100)
                lines += [f"    {m.role:<8} {m.user.email}" for m in page.items]
        return lines

    for line in run(work):
        click.echo(line)


@cli.command("add-member")
@click.option("--workspace-id", required=True, help="Workspace id (see list-workspaces).")
@click.option("--email", required=True, help="Email of an existing user.")
@click.option("--role", type=click.Choice(list(ROLES)), required=True, help="Role there.")
def add_member(workspace_id: str, email: str, role: str) -> None:
    """Add an existing user to a workspace, or change their role there."""
    try:
        ws_id = uuid.UUID(workspace_id)
    except ValueError as e:
        raise click.ClickException("workspace-id must be a UUID.") from e

    async def work() -> str:
        async with db.get_session_factory()() as session:
            try:
                member = await workspace_service.add_member(session, ws_id, email, role, None)
            except AppError as e:
                raise click.ClickException(e.detail) from e
            await session.commit()
            return f"{member.user.email} is now {member.role} in workspace {ws_id}."

    click.echo(run(work))


@cli.command("create-topics")
def create_topics_command() -> None:
    """Create the Kafka topics with explicit partition counts (safe to run again)."""
    from backend.app.core.kafka import create_topics
    from backend.app.events.messages import Topics

    result = run(lambda: create_topics(Topics.from_settings().with_partitions()))
    partitions = Topics.from_settings().with_partitions()
    for topic, state in result.items():
        click.echo(f"{topic}: {state} ({partitions[topic]} partitions)")


@cli.command("rotate-token-keys")
def rotate_token_keys_command() -> None:
    """Re-wrap stored OAuth token DEKs under the active SMMS_TOKEN_KEY_ID."""
    from backend.app.services.oauth_service import rotate_token_keys

    async def work() -> int:
        async with db.get_session_factory()() as session:
            count = await rotate_token_keys(session)
            await session.commit()
            return count

    rotated = run(work)
    click.echo(f"Rotated encryption key for {rotated} token record(s).")


def main() -> None:
    cli()


if __name__ == "__main__":
    main()
