import sqlite3
from pathlib import Path
import os


DATA_DIR = Path(os.getenv('DATA_DIR', Path(__file__).resolve().parent.parent))
DB_PATH = DATA_DIR / "bot.db"


def get_connection() -> sqlite3.Connection:
    """Get a connection to the shared bot database."""
    return sqlite3.connect(DB_PATH)


def init_db():
    """Initialize all database tables."""
    with get_connection() as connection:
        connection.execute("BEGIN")
        legacy_channels = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
            ("temporary_voice_channels",)
        ).fetchone()
        if legacy_channels:
            connection.execute("ALTER TABLE temporary_voice_channels RENAME TO quick_channels")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS quick_channels (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (guild_id, channel_id)
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS temporary_invites (
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                had_view_channel BOOLEAN NOT NULL,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                expires_at TEXT NOT NULL,
                PRIMARY KEY (guild_id, channel_id, user_id)
            )
            """
        )
        columns = {
            row[1] for row in connection.execute("PRAGMA table_info(temporary_invites)")
        }
        if "expires_at" not in columns:
            connection.execute("ALTER TABLE temporary_invites ADD COLUMN expires_at TEXT")
            connection.execute(
                """
                UPDATE temporary_invites
                SET expires_at = strftime('%Y-%m-%dT%H:%M:%f+00:00', created_at, '+10 minutes')
                """
            )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS quick_channel_config (
                guild_id INTEGER PRIMARY KEY,
                create_channel_id INTEGER NOT NULL,
                category_id INTEGER NOT NULL,
                updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
            )
            """
        )
        privacy_columns = {
            row[1] for row in connection.execute("PRAGMA table_info(quickchannel_privacy)")
        }
        if "private" in privacy_columns:
            connection.execute("ALTER TABLE quickchannel_privacy RENAME TO quickchannel_privacy_old")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS quickchannel_privacy (
                guild_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                visibility TEXT NOT NULL CHECK (visibility IN ('public', 'private', 'regulars')),
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )
        if "private" in privacy_columns:
            connection.execute(
                """
                INSERT INTO quickchannel_privacy (guild_id, user_id, visibility)
                SELECT guild_id, user_id, CASE private WHEN 0 THEN 'public' WHEN 1 THEN 'private' END
                FROM quickchannel_privacy_old
                """
            )
            connection.execute("DROP TABLE quickchannel_privacy_old")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS regulars_config (
                guild_id INTEGER PRIMARY KEY,
                role_id INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS announcement_config (
                guild_id INTEGER PRIMARY KEY,
                channel_id INTEGER NOT NULL
            )
            """
        )
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS announcement_templates (
                guild_id INTEGER NOT NULL,
                name TEXT NOT NULL COLLATE NOCASE,
                role_ids TEXT NOT NULL,
                buttons TEXT NOT NULL,
                PRIMARY KEY (guild_id, name)
            )
            """
        )
        connection.commit()
