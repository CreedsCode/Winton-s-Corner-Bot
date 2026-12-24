"""Persistence for feature configuration."""

from stores import db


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
