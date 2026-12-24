import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from stores import db, temporary_channel_store


class QuickChannelStoreTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = patch.object(db, "DB_PATH", Path(self.directory.name) / "bot.db")
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_new_database_tracks_quick_channels(self):
        db.init_db()
        temporary_channel_store.add_temporary_channel(1, 2)
        temporary_channel_store.add_temporary_channel(1, 2)
        temporary_channel_store.add_temporary_channel(3, 2)
        self.assertEqual(set(temporary_channel_store.get_all_temporary_channels()), {(1, 2), (3, 2)})
        temporary_channel_store.remove_temporary_channel(1, 2)
        self.assertFalse(temporary_channel_store.is_temporary_channel(1, 2))
        self.assertTrue(temporary_channel_store.is_temporary_channel(3, 2))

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
        self.assertTrue(temporary_channel_store.is_temporary_channel(1, 2))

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


if __name__ == "__main__":
    unittest.main()
