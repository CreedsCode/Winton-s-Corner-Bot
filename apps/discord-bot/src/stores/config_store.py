"""Persistence for feature configuration."""

import json
from collections.abc import Callable
from typing import Literal

from stores import db

QuickChannelVisibility = Literal["public", "private", "regulars"]


def set_quick_channel_config(guild_id: int, create_channel_id: int, category_id: int):
    with db.get_connection() as connection:
        connection.execute(
            """
            INSERT INTO quick_channel_config (guild_id, create_channel_id, category_id)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET
                create_channel_id = excluded.create_channel_id,
                category_id = excluded.category_id,
                updated_at = CURRENT_TIMESTAMP
            """,
            (guild_id, create_channel_id, category_id)
        )
        connection.commit()


def get_quick_channel_config(guild_id: int) -> tuple[int, int] | None:
    with db.get_connection() as connection:
        row = connection.execute(
            """
            SELECT create_channel_id, category_id
            FROM quick_channel_config
            WHERE guild_id = ?
            LIMIT 1
            """,
            (guild_id,)
        ).fetchone()
        return row if row is not None else None


def set_quick_channel_visibility(guild_id: int, user_id: int, visibility: QuickChannelVisibility):
    with db.get_connection() as connection:
        connection.execute(
            """
            INSERT INTO quickchannel_privacy (guild_id, user_id, visibility)
            VALUES (?, ?, ?)
            ON CONFLICT(guild_id, user_id) DO UPDATE SET visibility = excluded.visibility
            """,
            (guild_id, user_id, visibility),
        )


def get_quick_channel_visibility(guild_id: int, user_id: int) -> QuickChannelVisibility:
    with db.get_connection() as connection:
        row = connection.execute(
            "SELECT visibility FROM quickchannel_privacy WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()
        if row is None:
            return "public"
        visibility = row[0]
        if visibility not in ("public", "private", "regulars"):
            raise ValueError(f"Invalid quick-channel visibility: {visibility!r}")
        return visibility


def set_regulars_role(guild_id: int, role_id: int | None):
    with db.get_connection() as connection:
        if role_id is None:
            connection.execute("DELETE FROM regulars_config WHERE guild_id = ?", (guild_id,))
        else:
            connection.execute(
                """
                INSERT INTO regulars_config (guild_id, role_id) VALUES (?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET role_id = excluded.role_id
                """,
                (guild_id, role_id),
            )


def get_regulars_role(guild_id: int) -> int | None:
    with db.get_connection() as connection:
        row = connection.execute(
            "SELECT role_id FROM regulars_config WHERE guild_id = ?", (guild_id,)
        ).fetchone()
        return row[0] if row is not None else None


def set_announcements_channel(guild_id: int, channel_id: int):
    with db.get_connection() as connection:
        connection.execute(
            """
            INSERT INTO announcement_config (guild_id, channel_id) VALUES (?, ?)
            ON CONFLICT(guild_id) DO UPDATE SET channel_id = excluded.channel_id
            """,
            (guild_id, channel_id)
        )


def get_announcements_channel(guild_id: int) -> int | None:
    with db.get_connection() as connection:
        row = connection.execute(
            "SELECT channel_id FROM announcement_config WHERE guild_id = ?", (guild_id,)
        ).fetchone()
        return row[0] if row is not None else None


def set_announcement_template(
    guild_id: int, name: str, role_ids: list[int], buttons: list[tuple[str, str]]
):
    with db.get_connection() as connection:
        connection.execute(
            """
            INSERT INTO announcement_templates (guild_id, name, role_ids, buttons)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(guild_id, name) DO UPDATE SET
                role_ids = excluded.role_ids, buttons = excluded.buttons
            """,
            (guild_id, name, json.dumps(role_ids), json.dumps(buttons))
        )


def get_announcement_template(guild_id: int, name: str) -> tuple[list[int], list[list[str]]] | None:
    with db.get_connection() as connection:
        row = connection.execute(
            "SELECT role_ids, buttons FROM announcement_templates WHERE guild_id = ? AND name = ?",
            (guild_id, name)
        ).fetchone()
        return (json.loads(row[0]), json.loads(row[1])) if row is not None else None


def create_announcement_template(guild_id: int, name: str) -> bool:
    with db.get_connection() as connection:
        cursor = connection.execute(
            """
            INSERT INTO announcement_templates (guild_id, name, role_ids, buttons)
            VALUES (?, ?, '[]', '[]')
            ON CONFLICT(guild_id, name) DO NOTHING
            """,
            (guild_id, name),
        )
        return cursor.rowcount > 0


def update_announcement_template(
    guild_id: int, name: str, update: Callable[[list[int], list[list[str]]], None]
) -> bool:
    with db.get_connection() as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT role_ids, buttons FROM announcement_templates WHERE guild_id = ? AND name = ?",
            (guild_id, name),
        ).fetchone()
        if row is None:
            return False
        role_ids, buttons = json.loads(row[0]), json.loads(row[1])
        update(role_ids, buttons)
        connection.execute(
            "UPDATE announcement_templates SET role_ids = ?, buttons = ? WHERE guild_id = ? AND name = ?",
            (json.dumps(role_ids), json.dumps(buttons), guild_id, name),
        )
        return True


def list_announcement_templates(guild_id: int) -> list[str]:
    with db.get_connection() as connection:
        return [
            row[0] for row in connection.execute(
                "SELECT name FROM announcement_templates WHERE guild_id = ? ORDER BY name",
                (guild_id,)
            )
        ]


def delete_announcement_template(guild_id: int, name: str) -> bool:
    with db.get_connection() as connection:
        cursor = connection.execute(
            "DELETE FROM announcement_templates WHERE guild_id = ? AND name = ?", (guild_id, name)
        )
        return cursor.rowcount > 0
