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
    def make_voice_setup(self):
        guild = MagicMock()
        guild.id = 1
        guild.bitrate_limit = 64000
        guild.me.top_role.is_default.return_value = False
        category = MagicMock(spec=discord.CategoryChannel)
        inherited = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False, connect=False),
            guild.me.top_role: discord.PermissionOverwrite(
                view_channel=True, manage_channels=True, manage_roles=True
            ),
        }
        bot_permissions = SimpleNamespace(view_channel=True, manage_channels=True, manage_roles=True)
        category.permissions_for.return_value = bot_permissions

        def clone_overwrite(overwrite):
            return discord.PermissionOverwrite.from_pair(*overwrite.pair())

        category.overwrites_for.side_effect = lambda target: clone_overwrite(
            inherited.get(target, discord.PermissionOverwrite())
        )
        guild.get_channel.return_value = category
        channels = []

        async def create_voice_channel(**kwargs):
            channel = MagicMock(spec=discord.VoiceChannel)
            channel.id = 4 + len(channels)
            channel.permissions_for.return_value = bot_permissions
            channel.overwrites_for.side_effect = lambda target: clone_overwrite(
                inherited.get(target, discord.PermissionOverwrite())
            )
            channel.applied = {}

            async def set_permissions(target, *, overwrite):
                channel.applied[target] = clone_overwrite(overwrite)

            channel.set_permissions = AsyncMock(side_effect=set_permissions)
            channel.delete = AsyncMock()
            channels.append(channel)
            return channel

        guild.create_voice_channel = AsyncMock(side_effect=create_voice_channel)
        member = MagicMock()
        member.id = 10
        member.guild = guild
        member.display_name = "Member"
        member.move_to = AsyncMock()
        return guild, member, category, inherited, channels

    async def test_joining_configured_channel_creates_and_stores_channel(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                config_store.set_quick_channel_config(1, 2, 3)
                guild, member, category, inherited, channels = self.make_voice_setup()
                inherited[member] = discord.PermissionOverwrite(speak=False, connect=False)
                cog = QuickChannels(MagicMock())

                await cog.on_voice_state_update(
                    member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                )

                self.assertEqual(guild.create_voice_channel.await_args.kwargs["category"], category)
                self.assertEqual(guild.create_voice_channel.await_args.kwargs["name"], "Member's Channel")
                self.assertNotIn("overwrites", guild.create_voice_channel.await_args.kwargs)
                created_channel = channels[0]
                overwrites = created_channel.applied
                self.assertEqual(set(overwrites), {member, guild.default_role})
                self.assertTrue(overwrites[guild.default_role].view_channel)
                self.assertFalse(overwrites[guild.default_role].connect)
                self.assertTrue(overwrites[guild.default_role].read_message_history)
                self.assertTrue(overwrites[member].move_members)
                self.assertTrue(overwrites[member].manage_channels)
                self.assertTrue(overwrites[member].view_channel)
                self.assertFalse(overwrites[member].connect)
                self.assertFalse(overwrites[member].speak)
                self.assertNotIn(guild.me, overwrites)
                self.assertTrue(inherited[guild.me.top_role].manage_roles)
                self.assertEqual(created_channel.set_permissions.await_args_list[-1].args[0], guild.default_role)
                self.assertTrue(quick_channel_store.is_quick_channel(1, 4))
                member.move_to.assert_awaited_once_with(created_channel)

    async def test_inherited_bot_member_overwrite_is_not_changed(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                config_store.set_quick_channel_config(1, 2, 3)
                guild, member, _, inherited, channels = self.make_voice_setup()
                inherited[guild.me] = discord.PermissionOverwrite(manage_roles=True, speak=False, connect=False)

                await QuickChannels(MagicMock()).on_voice_state_update(
                    member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                )

                overwrites = channels[0].applied
                self.assertNotIn(guild.me, overwrites)
                self.assertTrue(inherited[guild.me].manage_roles)
                self.assertFalse(inherited[guild.me].speak)
                self.assertTrue(overwrites[member].manage_channels)

    async def test_private_preference_affects_only_creators_future_channels(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                config_store.set_quick_channel_config(1, 2, 3)
                guild, member, _, inherited, channels = self.make_voice_setup()
                inherited[member] = discord.PermissionOverwrite(read_message_history=False)
                cog = QuickChannels(MagicMock())
                config_store.set_quick_channel_visibility(1, 10, "private")

                await cog.on_voice_state_update(
                    member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                )
                self.assertEqual(guild.create_voice_channel.await_args.kwargs["name"], "Member's Private Channel")
                overwrites = channels[-1].applied
                self.assertNotIn(guild.default_role, overwrites)
                self.assertFalse(inherited[guild.default_role].view_channel)
                self.assertTrue(overwrites[member].view_channel)
                self.assertTrue(overwrites[member].read_message_history)
                self.assertIsNone(overwrites[member].connect)
                self.assertNotIn(guild.me, overwrites)
                self.assertTrue(overwrites[member].manage_channels)

                member.id = 11
                await cog.on_voice_state_update(
                    member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                )
                overwrites = channels[-1].applied
                self.assertTrue(overwrites[guild.default_role].view_channel)

                member.id = 10
                config_store.set_quick_channel_visibility(1, 10, "public")
                await cog.on_voice_state_update(
                    member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                )
                overwrites = channels[-1].applied
                self.assertTrue(overwrites[guild.default_role].view_channel)
                self.assertTrue(overwrites[member].view_channel)

    async def test_setup_command_is_guild_only_and_needs_no_special_permissions(self):
        bot = discord.Bot()
        bot.add_cog(QuickChannels(bot))
        command = next(command for command in bot.pending_application_commands if command.name == "setup")
        data = command.to_dict()
        self.assertEqual(data["description"], "Configure your member settings")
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
                        regulars = next(item for item in select["options"] if item["value"] == "regulars")
                        self.assertEqual(regulars["description"], "Visible to regulars")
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
                guild, member, _, inherited, channels = self.make_voice_setup()
                cog = QuickChannels(MagicMock())
                config_store.set_quick_channel_visibility(1, 10, "regulars")
                regulars_role = MagicMock(spec=discord.Role)
                regulars_role.is_default.return_value = False
                inherited[regulars_role] = discord.PermissionOverwrite(connect=False, read_message_history=False)
                config_store.set_regulars_role(1, 99)
                guild.get_role.return_value = regulars_role

                async def create():
                    await cog.on_voice_state_update(
                        member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                    )
                    return channels[-1].applied

                overwrites = await create()
                self.assertEqual(guild.create_voice_channel.await_args.kwargs["name"], "Member's Regulars Channel")
                guild.get_role.assert_called_with(99)
                self.assertNotIn(guild.default_role, overwrites)
                self.assertFalse(inherited[guild.default_role].view_channel)
                self.assertTrue(overwrites[member].view_channel)
                self.assertIsNone(overwrites[member].connect)
                self.assertTrue(overwrites[regulars_role].view_channel)
                self.assertFalse(overwrites[regulars_role].connect)
                self.assertTrue(overwrites[regulars_role].read_message_history)
                self.assertIsNone(overwrites[regulars_role].manage_channels)

                guild.get_role.return_value = guild.me.top_role
                overwrites = await create()
                self.assertTrue(overwrites[guild.me.top_role].manage_channels)
                self.assertTrue(overwrites[guild.me.top_role].manage_roles)
                self.assertTrue(overwrites[guild.me.top_role].view_channel)
                self.assertIsNone(overwrites[guild.me.top_role].connect)
                self.assertTrue(overwrites[guild.me.top_role].read_message_history)

                for role_id, resolved_role in ((None, None), (99, None), (99, guild.default_role)):
                    with self.subTest(role_id=role_id, resolved_role=resolved_role):
                        config_store.set_regulars_role(1, role_id)
                        guild.get_role.return_value = resolved_role
                        guild.default_role.is_default.return_value = True
                        with self.assertLogs("cogs.quick_channels", level="WARNING"):
                            overwrites = await create()
                        self.assertEqual(
                            guild.create_voice_channel.await_args.kwargs["name"], "Member's Regulars Channel"
                        )
                        self.assertEqual(set(overwrites), {member})
                        self.assertFalse(inherited[guild.default_role].view_channel)
                        self.assertTrue(overwrites[member].view_channel)
                        self.assertIsNone(overwrites[member].connect)

    async def test_invalid_category_is_rejected_before_channel_creation(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                config_store.set_quick_channel_config(1, 2, 3)
                guild, member, category, inherited, _ = self.make_voice_setup()
                cog = QuickChannels(MagicMock())
                for missing in ("visibility", "manage_roles"):
                    with self.subTest(missing=missing):
                        inherited[guild.default_role].view_channel = missing == "visibility"
                        category.permissions_for.return_value.manage_roles = missing != "manage_roles"
                        with self.assertLogs("cogs.quick_channels", level="ERROR"):
                            await cog.on_voice_state_update(
                                member, SimpleNamespace(channel=None),
                                SimpleNamespace(channel=SimpleNamespace(id=2)),
                            )
                guild.create_voice_channel.assert_not_awaited()
                member.move_to.assert_not_awaited()

    async def test_failed_overwrite_deletes_incomplete_channel_without_moving_creator(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                config_store.set_quick_channel_config(1, 2, 3)
                guild, member, _, _, channels = self.make_voice_setup()
                original_create = guild.create_voice_channel.side_effect

                async def failing_create(**kwargs):
                    channel = await original_create(**kwargs)
                    channel.set_permissions.side_effect = discord.Forbidden(
                        SimpleNamespace(status=403, reason="Forbidden"), "Permission denied"
                    )
                    return channel

                guild.create_voice_channel.side_effect = failing_create
                with self.assertLogs("cogs.quick_channels", level="ERROR"):
                    await QuickChannels(MagicMock()).on_voice_state_update(
                        member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                    )
                channels[0].delete.assert_awaited_once()
                member.move_to.assert_not_awaited()
                self.assertFalse(quick_channel_store.is_quick_channel(1, channels[0].id))

    async def test_unexpected_inheritance_deletes_channel_before_applying_overwrites(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                config_store.set_quick_channel_config(1, 2, 3)
                guild, member, _, _, channels = self.make_voice_setup()
                original_create = guild.create_voice_channel.side_effect

                async def unsynced_create(**kwargs):
                    channel = await original_create(**kwargs)
                    channel.overwrites_for.side_effect = lambda target: discord.PermissionOverwrite()
                    return channel

                guild.create_voice_channel.side_effect = unsynced_create
                with self.assertLogs("cogs.quick_channels", level="ERROR"):
                    await QuickChannels(MagicMock()).on_voice_state_update(
                        member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                    )
                channels[0].set_permissions.assert_not_awaited()
                channels[0].delete.assert_awaited_once()
                member.move_to.assert_not_awaited()
                self.assertFalse(quick_channel_store.is_quick_channel(1, channels[0].id))

    async def test_failed_cleanup_keeps_incomplete_channel_tracked(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(db, "DB_PATH", Path(directory) / "bot.db"):
                db.init_db()
                config_store.set_quick_channel_config(1, 2, 3)
                guild, member, _, _, channels = self.make_voice_setup()
                original_create = guild.create_voice_channel.side_effect

                async def failing_create(**kwargs):
                    channel = await original_create(**kwargs)
                    error = discord.Forbidden(SimpleNamespace(status=403, reason="Forbidden"), "Permission denied")
                    channel.set_permissions.side_effect = error
                    channel.delete.side_effect = error
                    return channel

                guild.create_voice_channel.side_effect = failing_create
                with self.assertLogs("cogs.quick_channels", level="ERROR"):
                    await QuickChannels(MagicMock()).on_voice_state_update(
                        member, SimpleNamespace(channel=None), SimpleNamespace(channel=SimpleNamespace(id=2))
                    )
                self.assertTrue(quick_channel_store.is_quick_channel(1, channels[0].id))
                member.move_to.assert_not_awaited()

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
