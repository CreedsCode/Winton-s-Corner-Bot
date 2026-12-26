import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from commands.announce import Announce, event_choices, template_choices, validate_buttons
from commands.config import Configure
from stores import config_store, db


class AnnouncementTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        patcher = patch.object(db, "DB_PATH", Path(directory.name) / "bot.db")
        patcher.start()
        self.addCleanup(patcher.stop)
        db.init_db()
        self.guild = MagicMock()
        self.guild.id = 1
        self.channel = MagicMock(spec=discord.TextChannel)
        self.channel.id = 2
        self.channel.guild = self.guild
        self.channel.mention = "<#2>"
        self.channel.send = AsyncMock()
        self.guild.get_channel.return_value = self.channel
        self.guild.fetch_scheduled_event = AsyncMock(return_value=SimpleNamespace(
            id=3, status=discord.ScheduledEventStatus.scheduled
        ))
        self.guild.invites = AsyncMock(return_value=[
            self.invite("new", 2024), self.invite("old", 2020),
            self.invite("limited", 2010, max_uses=1),
        ])
        self.ctx = SimpleNamespace(
            guild=self.guild,
            author=SimpleNamespace(guild_permissions=SimpleNamespace(manage_guild=True)),
            defer=AsyncMock(),
            followup=SimpleNamespace(send=AsyncMock()),
            respond=AsyncMock(),
        )
        self.cog = Announce(MagicMock())
        self.config = Configure(MagicMock())

    @staticmethod
    def invite(code, year, max_age=0, max_uses=0, temporary=False):
        return SimpleNamespace(
            code=code, created_at=datetime(year, 1, 1, tzinfo=timezone.utc),
            max_age=max_age, max_uses=max_uses, temporary=temporary, revoked=False,
        )

    async def test_post_with_template_and_oldest_permanent_invite(self):
        config_store.set_announcements_channel(1, 2)
        role = MagicMock(spec=discord.Role)
        role.id = 4
        role.mention = "<@&4>"
        role.mentionable = True
        role.is_default.return_value = False
        self.guild.get_role.return_value = role
        config_store.set_announcement_template(1, "raid", [4], [("Info", "https://example.com")])

        await Announce.announce.callback(self.cog, self.ctx, "3", "raid")

        self.ctx.defer.assert_awaited_once_with(ephemeral=True)
        self.guild.fetch_scheduled_event.assert_awaited_once_with(3, with_user_count=False)
        sent = self.channel.send.await_args
        self.assertEqual(sent.args[0], "https://discord.gg/old?event=3 <@&4>")
        self.assertEqual(sent.kwargs["allowed_mentions"].roles, [role])
        self.assertFalse(sent.kwargs["allowed_mentions"].everyone)
        self.assertFalse(sent.kwargs["allowed_mentions"].users)
        self.assertEqual(sent.kwargs["allowed_mentions"].to_dict()["roles"], [4])
        self.assertEqual(sent.kwargs["view"].children[0].label, "Info")
        self.assertEqual(sent.kwargs["view"].children[0].url, "https://example.com")
        self.assertEqual(sent.kwargs["view"].children[0].style, discord.ButtonStyle.link)

    async def test_post_without_template_has_no_roles_or_buttons(self):
        config_store.set_announcements_channel(1, 2)
        await Announce.announce.callback(self.cog, self.ctx, "3", None)
        sent = self.channel.send.await_args
        self.assertEqual(sent.args[0], "https://discord.gg/old?event=3")
        self.assertEqual(sent.kwargs["allowed_mentions"].roles, [])
        self.assertIsNone(sent.kwargs["view"])

    async def test_unavailable_configuration_event_or_invite_does_not_post(self):
        await Announce.announce.callback(self.cog, self.ctx, "3", None)
        self.assertIn("/config announcements", self.ctx.followup.send.await_args.args[0])
        config_store.set_announcements_channel(1, 2)
        await Announce.announce.callback(self.cog, self.ctx, "invalid", None)
        self.assertIn("Select an event", self.ctx.followup.send.await_args.args[0])
        self.guild.fetch_scheduled_event.return_value.status = discord.ScheduledEventStatus.completed
        await Announce.announce.callback(self.cog, self.ctx, "3", None)
        self.assertIn("no longer", self.ctx.followup.send.await_args.args[0])
        self.guild.fetch_scheduled_event.return_value.status = discord.ScheduledEventStatus.active
        self.guild.invites.return_value = [self.invite("temporary", 2020, max_age=3600)]
        await Announce.announce.callback(self.cog, self.ctx, "3", None)
        self.assertIn("no permanent", self.ctx.followup.send.await_args.args[0])
        self.channel.send.assert_not_awaited()

    async def test_missing_template_or_deleted_role_does_not_post(self):
        config_store.set_announcements_channel(1, 2)
        await Announce.announce.callback(self.cog, self.ctx, "3", "missing")
        self.assertIn("does not exist", self.ctx.followup.send.await_args.args[0])
        config_store.set_announcement_template(1, "old", [4], [])
        self.guild.get_role.return_value = None
        await Announce.announce.callback(self.cog, self.ctx, "3", "old")
        self.assertIn("no longer available", self.ctx.followup.send.await_args.args[0])
        self.channel.send.assert_not_awaited()

    async def test_unmentionable_role_requires_permission(self):
        config_store.set_announcements_channel(1, 2)
        config_store.set_announcement_template(1, "team", [4], [])
        role = MagicMock(spec=discord.Role)
        role.is_default.return_value = False
        role.mentionable = False
        self.guild.get_role.return_value = role
        self.channel.permissions_for.return_value.mention_everyone = False
        await Announce.announce.callback(self.cog, self.ctx, "3", "team")
        self.assertIn("cannot ping", self.ctx.followup.send.await_args.args[0])
        self.channel.send.assert_not_awaited()

    async def test_discord_denial_is_reported(self):
        config_store.set_announcements_channel(1, 2)
        self.channel.send.side_effect = discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"), "Missing Permissions"
        )
        await Announce.announce.callback(self.cog, self.ctx, "3", None)
        self.assertIn("cannot post", self.ctx.followup.send.await_args.args[0])

    async def test_event_autocomplete_filters_and_limits_results(self):
        self.guild.fetch_scheduled_events = AsyncMock(return_value=[
            SimpleNamespace(id=i, name=f"Raid {i}", status=discord.ScheduledEventStatus.scheduled)
            for i in range(30)
        ] + [SimpleNamespace(id=40, name="Raid completed", status=discord.ScheduledEventStatus.completed)])
        context = SimpleNamespace(interaction=SimpleNamespace(guild=self.guild), value="raid")
        result = await event_choices(context)
        self.assertEqual(len(result), 25)
        self.assertEqual(result[0].value, "0")
        context.value = "completed"
        self.assertEqual(await event_choices(context), [])

    async def test_templates_are_guild_scoped_and_replaceable(self):
        config_store.set_announcement_template(1, "Raid", [3], [("Info", "https://example.com")])
        config_store.set_announcement_template(2, "Raid", [4], [])
        config_store.set_announcement_template(1, "raid", [], [])
        self.assertEqual(config_store.get_announcement_template(1, "RAID"), ([], []))
        self.assertEqual(config_store.get_announcement_template(2, "raid"), ([4], []))
        context = SimpleNamespace(interaction=SimpleNamespace(guild=self.guild), value="ai")
        self.assertEqual(await template_choices(context), ["Raid"])
        self.assertTrue(config_store.delete_announcement_template(1, "raid"))
        self.assertFalse(config_store.delete_announcement_template(1, "raid"))
        self.assertIsNotNone(config_store.get_announcement_template(2, "raid"))

    async def test_config_command_saves_and_rejects_unauthorized_access(self):
        await Configure.set_announcements_channel.callback(self.config, self.ctx, self.channel)
        self.assertEqual(config_store.get_announcements_channel(1), 2)
        self.ctx.author.guild_permissions.manage_guild = False
        self.channel.id = 5
        await Configure.set_announcements_channel.callback(self.config, self.ctx, self.channel)
        self.assertEqual(config_store.get_announcements_channel(1), 2)
        self.assertIn("Manage Server", self.ctx.respond.await_args.args[0])

    async def test_config_template_validates_roles_and_buttons(self):
        role = MagicMock(spec=discord.Role)
        role.id = 4
        role.guild = self.guild
        role.is_default.return_value = False
        await Configure.set_announcement_template.callback(
            self.config, self.ctx, "raid", role1=role,
            button1_label="Details", button1_url="https://example.com",
            button2_label="Stream", button2_url="https://example.com/live;quality=high",
        )
        self.assertEqual(
            config_store.get_announcement_template(1, "raid"),
            ([4], [["Details", "https://example.com"], ["Stream", "https://example.com/live;quality=high"]]),
        )
        role.is_default.return_value = True
        await Configure.set_announcement_template.callback(
            self.config, self.ctx, "bad", role1=role
        )
        self.assertIsNone(config_store.get_announcement_template(1, "bad"))

    async def test_incomplete_button_does_not_replace_existing_template(self):
        config_store.set_announcement_template(1, "raid", [], [("Details", "https://example.com")])
        await Configure.set_announcement_template.callback(
            self.config, self.ctx, "raid", button1_label="New label"
        )
        self.assertIn("Button 1 needs both", self.ctx.respond.await_args.args[0])
        self.assertEqual(
            config_store.get_announcement_template(1, "raid"),
            ([], [["Details", "https://example.com"]]),
        )

    async def test_template_configuration_requires_manage_server(self):
        self.ctx.author.guild_permissions.manage_guild = False
        await Configure.set_announcement_template.callback(
            self.config, self.ctx, "test"
        )
        self.assertIsNone(config_store.get_announcement_template(1, "test"))
        self.assertIn("Manage Server", self.ctx.respond.await_args.args[0])

    async def test_command_defaults_to_manage_events(self):
        bot = discord.Bot()
        bot.add_cog(Announce(bot))
        command = next(command for command in bot.pending_application_commands if command.name == "announce")
        data = command.to_dict()
        self.assertEqual(data["default_member_permissions"], discord.Permissions(manage_events=True).value)
        self.assertTrue(data["options"][0]["autocomplete"])
        self.assertTrue(data["options"][1]["autocomplete"])

    async def test_template_command_registers_separate_button_fields(self):
        bot = discord.Bot()
        bot.add_cog(Configure(bot))
        config = next(command for command in bot.pending_application_commands if command.name == "config")
        group = next(option for option in config.to_dict()["options"] if option["name"] == "announcement-template")
        command = next(option for option in group["options"] if option["name"] == "set")
        fields = {option["name"]: option for option in command["options"]}
        self.assertNotIn("buttons", fields)
        for index in range(1, 6):
            self.assertFalse(fields[f"button{index}_label"]["required"])
            self.assertFalse(fields[f"button{index}_url"]["required"])
            self.assertEqual(fields[f"button{index}_label"]["max_length"], 80)
            self.assertEqual(fields[f"button{index}_url"]["max_length"], 512)


class ButtonValidationTest(unittest.TestCase):
    def test_invalid_buttons_are_rejected(self):
        for pair in (("Name", None), (None, "https://example.com"), (" ", "https://example.com"),
                     ("x", "javascript:alert(1)"), ("x", "https://"), ("x", "https://example.com/\x00")):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                validate_buttons([pair])

    def test_optional_pairs_are_skipped_and_values_are_trimmed(self):
        self.assertEqual(
            validate_buttons([(None, None), (" Details ", " https://example.com/a;b ")]),
            [("Details", "https://example.com/a;b")],
        )


if __name__ == "__main__":
    unittest.main()
