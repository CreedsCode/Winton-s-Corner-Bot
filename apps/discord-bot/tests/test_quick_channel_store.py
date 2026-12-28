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

    def test_user_visibility_defaults_public_and_is_scoped_by_guild_and_user(self):
        db.init_db()
        self.assertEqual(config_store.get_quick_channel_visibility(1, 10), "public")
        config_store.set_quick_channel_visibility(1, 10, "regulars")
        db.init_db()
        self.assertEqual(config_store.get_quick_channel_visibility(1, 10), "regulars")
        self.assertEqual(config_store.get_quick_channel_visibility(1, 11), "public")
        self.assertEqual(config_store.get_quick_channel_visibility(2, 10), "public")
        config_store.set_quick_channel_visibility(1, 10, "private")
        self.assertEqual(config_store.get_quick_channel_visibility(1, 10), "private")

    def test_existing_privacy_preferences_are_migrated_once(self):
        with db.get_connection() as connection:
            connection.execute(
                "CREATE TABLE quickchannel_privacy (guild_id INTEGER NOT NULL, user_id INTEGER NOT NULL, "
                "private INTEGER NOT NULL CHECK (private IN (0, 1)), PRIMARY KEY (guild_id, user_id))"
            )
            connection.executemany(
                "INSERT INTO quickchannel_privacy VALUES (?, ?, ?)", [(1, 10, 0), (1, 11, 1), (2, 10, 1)]
            )
        db.init_db()
        db.init_db()
        self.assertEqual(config_store.get_quick_channel_visibility(1, 10), "public")
        self.assertEqual(config_store.get_quick_channel_visibility(1, 11), "private")
        self.assertEqual(config_store.get_quick_channel_visibility(2, 10), "private")
        config_store.set_quick_channel_visibility(1, 10, "regulars")
        self.assertEqual(config_store.get_quick_channel_visibility(1, 10), "regulars")

    def test_invalid_legacy_privacy_rolls_back_migration(self):
        with db.get_connection() as connection:
            connection.execute("CREATE TABLE quickchannel_privacy (guild_id INTEGER, user_id INTEGER, private INTEGER)")
            connection.execute("INSERT INTO quickchannel_privacy VALUES (1, 10, 2)")
        with self.assertRaises(sqlite3.IntegrityError):
            db.init_db()
        with db.get_connection() as connection:
            self.assertEqual(connection.execute("SELECT * FROM quickchannel_privacy").fetchall(), [(1, 10, 2)])
            self.assertIsNone(connection.execute(
                "SELECT 1 FROM sqlite_master WHERE name = 'quickchannel_privacy_old'"
            ).fetchone())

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
                bot_role = MagicMock(spec=discord.Role)
                bot_role.is_default.return_value = False
                guild.me.top_role = bot_role
                guild.get_channel.return_value = category
                guild.create_voice_channel = AsyncMock(return_value=created_channel)
                member = MagicMock()
                member.id = 10
                member.guild = guild
                member.display_name = "Member"
                member.move_to = AsyncMock()
                cog = QuickChannels(MagicMock())

                await cog.on_voice_state_update(
                    member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                )

                self.assertEqual(guild.create_voice_channel.await_args.kwargs["category"], category)
                overwrites = guild.create_voice_channel.await_args.kwargs["overwrites"]
                self.assertEqual(set(overwrites), {member, bot_role, guild.default_role})
                self.assertTrue(overwrites[guild.default_role].view_channel)
                self.assertTrue(overwrites[member].move_members)
                self.assertTrue(overwrites[member].manage_channels)
                self.assertTrue(overwrites[bot_role].view_channel)
                self.assertTrue(overwrites[bot_role].connect)
                self.assertIsNone(overwrites[bot_role].move_members)
                self.assertTrue(overwrites[bot_role].manage_channels)
                self.assertIsNone(overwrites[bot_role].manage_roles)
                self.assertTrue(quick_channel_store.is_quick_channel(1, 4))
                member.move_to.assert_awaited_once_with(created_channel)

    async def test_default_bot_role_grants_permission_only_to_bot(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                config_store.set_quick_channel_config(1, 2, 3)
                guild = MagicMock()
                guild.id = 1
                guild.get_channel.return_value = MagicMock(spec=discord.CategoryChannel)
                guild.create_voice_channel = AsyncMock(return_value=SimpleNamespace(id=4))
                bot_member = guild.me
                bot_role = bot_member.top_role
                bot_role.is_default.return_value = True
                member = MagicMock()
                member.id = 10
                member.guild = guild
                member.display_name = "Member"
                member.move_to = AsyncMock()

                await QuickChannels(MagicMock()).on_voice_state_update(
                    member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                )

                overwrites = guild.create_voice_channel.await_args.kwargs["overwrites"]
                self.assertIn(bot_member, overwrites)
                self.assertNotIn(bot_role, overwrites)
                self.assertTrue(overwrites[bot_member].view_channel)
                self.assertTrue(overwrites[bot_member].connect)
                self.assertTrue(overwrites[bot_member].manage_channels)
                self.assertIsNone(overwrites[bot_member].manage_roles)
                self.assertIsNone(overwrites[bot_member].move_members)
                self.assertTrue(overwrites[member].manage_channels)

    async def test_private_preference_affects_only_creators_future_channels(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                config_store.set_quick_channel_config(1, 2, 3)
                guild = MagicMock()
                guild.id = 1
                guild.me.top_role.is_default.return_value = False
                guild.get_channel.return_value = MagicMock(spec=discord.CategoryChannel)
                guild.create_voice_channel = AsyncMock(return_value=SimpleNamespace(id=4))
                member = MagicMock()
                member.id = 10
                member.guild = guild
                member.display_name = "Member"
                member.move_to = AsyncMock()
                cog = QuickChannels(MagicMock())
                config_store.set_quick_channel_visibility(1, 10, "private")

                await cog.on_voice_state_update(
                    member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                )
                overwrites = guild.create_voice_channel.await_args.kwargs["overwrites"]
                self.assertFalse(overwrites[guild.default_role].view_channel)
                self.assertTrue(overwrites[member].view_channel)
                self.assertTrue(overwrites[member].connect)
                self.assertTrue(overwrites[guild.me.top_role].view_channel)
                self.assertTrue(overwrites[member].manage_channels)

                member.id = 11
                await cog.on_voice_state_update(
                    member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                )
                overwrites = guild.create_voice_channel.await_args.kwargs["overwrites"]
                self.assertTrue(overwrites[guild.default_role].view_channel)

                member.id = 10
                config_store.set_quick_channel_visibility(1, 10, "public")
                await cog.on_voice_state_update(
                    member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                )
                overwrites = guild.create_voice_channel.await_args.kwargs["overwrites"]
                self.assertTrue(overwrites[guild.default_role].view_channel)
                self.assertIsNone(overwrites[member].view_channel)

    async def test_setup_command_is_guild_only_and_needs_no_special_permissions(self):
        bot = discord.Bot()
        bot.add_cog(QuickChannels(bot))
        command = next(command for command in bot.pending_application_commands if command.name == "setup")
        data = command.to_dict()
        self.assertNotIn("default_member_permissions", data)
        self.assertEqual(data["contexts"], [discord.InteractionContextType.guild.value])
        self.assertNotIn("channel", {command.name for command in bot.pending_application_commands})
        ctx = SimpleNamespace(guild=None, author=SimpleNamespace(id=10), respond=AsyncMock())
        await QuickChannels.setup_command.callback(QuickChannels(bot), ctx)
        self.assertIn("only be used in a server", ctx.respond.await_args.args[0])

    async def test_setup_modal_prefills_and_saves_per_user_and_server(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                cog = QuickChannels(MagicMock())
                ctx = SimpleNamespace(
                    guild=SimpleNamespace(id=1), author=SimpleNamespace(id=10), send_modal=AsyncMock()
                )
                for current in ("public", "regulars", "private"):
                    with self.subTest(current=current):
                        config_store.set_quick_channel_visibility(1, 10, current)
                        await cog.setup_command.callback(cog, ctx)
                        modal = ctx.send_modal.await_args.args[0]
                        payload = modal.to_dict()
                        self.assertEqual(payload["title"], "Member Setup")
                        label = payload["components"][0]
                        self.assertEqual(label["type"], 18)
                        self.assertIn("new quick channels", label["description"])
                        select = label["component"]
                        self.assertEqual(select["type"], 3)
                        self.assertEqual(
                            {item["value"] for item in select["options"]},
                            {"public", "regulars", "private"},
                        )
                        self.assertTrue(all(item.get("description") for item in select["options"]))
                        self.assertEqual(
                            [item["value"] for item in select["options"] if item.get("default")], [current]
                        )

                interaction = SimpleNamespace(
                    guild_id=1, user=SimpleNamespace(id=10),
                    response=SimpleNamespace(send_message=AsyncMock()),
                    data={"components": [{
                        "type": 18,
                        "component": {"type": 3, "custom_id": select["custom_id"], "values": ["regulars"]},
                    }]},
                )
                store = discord.ui.modal.ModalStore(None)
                store.add_modal(modal, 10)
                await store.dispatch(10, modal.custom_id, interaction)
                self.assertEqual(config_store.get_quick_channel_visibility(1, 10), "regulars")
                self.assertEqual(config_store.get_quick_channel_visibility(1, 11), "public")
                self.assertEqual(config_store.get_quick_channel_visibility(2, 10), "public")
                self.assertTrue(interaction.response.send_message.await_args.kwargs["ephemeral"])

                interaction.user.id = 11
                await modal.callback(interaction)
                self.assertEqual(config_store.get_quick_channel_visibility(1, 11), "public")
                self.assertIn("not for you", interaction.response.send_message.await_args.args[0])

    async def test_regulars_visibility_and_missing_role_fallback(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                config_store.set_quick_channel_config(1, 2, 3)
                guild = MagicMock()
                guild.id = 1
                guild.me.top_role.is_default.return_value = False
                guild.get_channel.return_value = MagicMock(spec=discord.CategoryChannel)
                guild.create_voice_channel = AsyncMock(return_value=SimpleNamespace(id=4))
                member = MagicMock()
                member.id = 10
                member.guild = guild
                member.display_name = "Member"
                member.move_to = AsyncMock()
                cog = QuickChannels(MagicMock())
                config_store.set_quick_channel_visibility(1, 10, "regulars")
                regulars_role = MagicMock(spec=discord.Role)
                regulars_role.is_default.return_value = False
                config_store.set_regulars_role(1, 99)
                guild.get_role.return_value = regulars_role

                async def create():
                    await cog.on_voice_state_update(
                        member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                    )
                    return guild.create_voice_channel.await_args.kwargs["overwrites"]

                overwrites = await create()
                guild.get_role.assert_called_with(99)
                self.assertFalse(overwrites[guild.default_role].view_channel)
                self.assertIsNone(overwrites[guild.default_role].connect)
                self.assertTrue(overwrites[member].view_channel)
                self.assertTrue(overwrites[member].connect)
                self.assertTrue(overwrites[regulars_role].view_channel)
                self.assertTrue(overwrites[regulars_role].connect)
                self.assertIsNone(overwrites[regulars_role].manage_channels)

                guild.get_role.return_value = guild.me.top_role
                overwrites = await create()
                self.assertTrue(overwrites[guild.me.top_role].manage_channels)
                self.assertTrue(overwrites[guild.me.top_role].view_channel)
                self.assertTrue(overwrites[guild.me.top_role].connect)

                for role_id, resolved_role in ((None, None), (99, None), (99, guild.default_role)):
                    with self.subTest(role_id=role_id, resolved_role=resolved_role):
                        config_store.set_regulars_role(1, role_id)
                        guild.get_role.return_value = resolved_role
                        guild.default_role.is_default.return_value = True
                        with self.assertLogs("cogs.quick_channels", level="WARNING"):
                            overwrites = await create()
                        self.assertEqual(set(overwrites), {guild.default_role, member, guild.me.top_role})
                        self.assertFalse(overwrites[guild.default_role].view_channel)
                        self.assertIsNone(overwrites[guild.default_role].connect)
                        self.assertTrue(overwrites[member].view_channel)
                        self.assertTrue(overwrites[member].connect)

    async def test_missing_bot_member_does_not_create_channel(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                config_store.set_quick_channel_config(1, 2, 3)
                guild = MagicMock()
                guild.id = 1
                guild.me = None
                guild.get_channel.return_value = MagicMock(spec=discord.CategoryChannel)
                guild.create_voice_channel = AsyncMock()
                member = MagicMock()
                member.guild = guild
                member.move_to = AsyncMock()
                with self.assertLogs("cogs.quick_channels", level="ERROR"):
                    await QuickChannels(MagicMock()).on_voice_state_update(
                        member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                    )
                guild.create_voice_channel.assert_not_awaited()
                member.move_to.assert_not_awaited()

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
