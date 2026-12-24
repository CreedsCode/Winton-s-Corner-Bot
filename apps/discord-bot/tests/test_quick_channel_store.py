import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from cogs.quick_channels import QuickChannels
from stores import config_store, db, quick_channel_store


class QuickChannelStoreTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = patch.object(db, "DB_PATH", Path(self.directory.name) / "bot.db")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_new_database_tracks_quick_channels(self):
        db.init_db()
        quick_channel_store.add_quick_channel(1, 2)
        quick_channel_store.add_quick_channel(1, 2)
        quick_channel_store.add_quick_channel(3, 2)
        self.assertEqual(set(quick_channel_store.get_all_quick_channels()), {(1, 2), (3, 2)})
        quick_channel_store.remove_quick_channel(1, 2)
        self.assertFalse(quick_channel_store.is_quick_channel(1, 2))
        self.assertTrue(quick_channel_store.is_quick_channel(3, 2))

    def test_existing_channels_are_migrated_once(self):
        with db.get_connection() as connection:
            connection.execute(
                """
                CREATE TABLE temporary_voice_channels (
                    guild_id INTEGER NOT NULL,
                    channel_id INTEGER NOT NULL,
                    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (guild_id, channel_id)
                )
                """
            )
            connection.execute(
                "INSERT INTO temporary_voice_channels VALUES (1, 2, '2026-01-01 12:00:00')"
            )
        db.init_db()
        db.init_db()
        with db.get_connection() as connection:
            rows = connection.execute(
                "SELECT guild_id, channel_id, created_at FROM quick_channels"
            ).fetchall()
            old_table = connection.execute(
                "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'temporary_voice_channels'"
            ).fetchone()
        self.assertEqual(rows, [(1, 2, "2026-01-01 12:00:00")])
        self.assertIsNone(old_table)
        self.assertTrue(quick_channel_store.is_quick_channel(1, 2))

    def test_conflicting_tables_fail_without_losing_data(self):
        with db.get_connection() as connection:
            connection.execute("CREATE TABLE temporary_voice_channels (id INTEGER)")
            connection.execute("CREATE TABLE quick_channels (id INTEGER)")
            connection.execute("INSERT INTO temporary_voice_channels VALUES (1)")
            connection.execute("INSERT INTO quick_channels VALUES (2)")
        with self.assertRaises(sqlite3.OperationalError):
            db.init_db()
        with db.get_connection() as connection:
            self.assertEqual(connection.execute("SELECT id FROM temporary_voice_channels").fetchall(), [(1,)])
            self.assertEqual(connection.execute("SELECT id FROM quick_channels").fetchall(), [(2,)])


class QuickChannelEventTest(unittest.IsolatedAsyncioTestCase):
    async def test_joining_configured_channel_creates_and_stores_channel(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                config_store.set_quick_channel_config(1, 2, 3)
                category = MagicMock(spec=discord.CategoryChannel)
                created_channel = SimpleNamespace(id=4)
                guild = MagicMock()
                guild.id = 1
                guild.bitrate_limit = 64000
                guild.get_channel.return_value = category
                guild.create_voice_channel = AsyncMock(return_value=created_channel)
                member = MagicMock()
                member.guild = guild
                member.display_name = "Member"
                member.move_to = AsyncMock()
                cog = QuickChannels(MagicMock())

                await cog.on_voice_state_update(
                    member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                )

                self.assertEqual(guild.create_voice_channel.await_args.kwargs["category"], category)
                self.assertTrue(quick_channel_store.is_quick_channel(1, 4))
                member.move_to.assert_awaited_once_with(created_channel)

    async def test_empty_tracked_channel_is_deleted_but_untracked_channel_is_not(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                quick_channel_store.add_quick_channel(1, 2)
                guild = SimpleNamespace(id=1)
                member = SimpleNamespace(guild=guild)
                cog = QuickChannels(MagicMock())
                tracked = SimpleNamespace(id=2, voice_states={}, delete=AsyncMock())
                untracked = SimpleNamespace(id=3, voice_states={}, delete=AsyncMock())

                for channel in (tracked, untracked):
                    await cog.on_voice_state_update(
                        member, SimpleNamespace(channel=channel), SimpleNamespace(channel=None)
                    )

                tracked.delete.assert_awaited_once()
                untracked.delete.assert_not_awaited()
                self.assertFalse(quick_channel_store.is_quick_channel(1, 2))


if __name__ == "__main__":
    unittest.main()
