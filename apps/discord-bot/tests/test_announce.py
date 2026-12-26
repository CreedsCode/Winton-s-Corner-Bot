import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from threading import Barrier
from time import sleep
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from commands.announce import (
    Announce, event_choices, template_button_choices, template_choices, template_role_choices, validate_buttons,
)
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

    async def test_announce_send_dispatches_event_autocomplete(self):
        self.guild.fetch_scheduled_events = AsyncMock(return_value=[
            SimpleNamespace(id=3, name="Raid night", status=discord.ScheduledEventStatus.scheduled)
        ])
        bot = discord.Bot()
        bot.add_cog(Announce(bot))
        group = next(command for command in bot.pending_application_commands if command.name == "announce")
        interaction = SimpleNamespace(
            guild=self.guild,
            data={"options": [{
                "name": "send", "type": 1,
                "options": [{"name": "event", "type": 3, "value": "raid", "focused": True}],
            }]},
            response=SimpleNamespace(send_autocomplete_result=AsyncMock()),
        )
        context = discord.AutocompleteContext(bot, interaction)
        await group.invoke_autocomplete_callback(context)
        choices = interaction.response.send_autocomplete_result.await_args.kwargs["choices"]
        self.assertEqual([(choice.name, choice.value) for choice in choices], [("Raid night", "3")])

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

    async def test_simultaneous_template_updates_do_not_lose_edits(self):
        config_store.create_announcement_template(1, "raid")
        barrier = Barrier(2)

        def edit(role_id):
            barrier.wait(timeout=5)

            def add(roles, buttons):
                sleep(0.05)
                roles.append(role_id)

            return config_store.update_announcement_template(1, "raid", add)

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(edit, [1, 2]))
        self.assertEqual(results, [True, True])
        self.assertCountEqual(config_store.get_announcement_template(1, "raid")[0], [1, 2])

    async def test_config_command_saves_and_rejects_unauthorized_access(self):
        await Configure.set_announcements_channel.callback(self.config, self.ctx, self.channel)
        self.assertEqual(config_store.get_announcements_channel(1), 2)
        self.ctx.author.guild_permissions.manage_guild = False
        self.channel.id = 5
        await Configure.set_announcements_channel.callback(self.config, self.ctx, self.channel)
        self.assertEqual(config_store.get_announcements_channel(1), 2)
        self.assertIn("Manage Server", self.ctx.respond.await_args.args[0])

    async def test_announcement_channel_can_be_configured_and_posted_to(self):
        channel = discord.TextChannel(
            state=MagicMock(), guild=self.guild,
            data={"id": "22", "name": "announcements", "type": discord.ChannelType.news.value},
        )
        self.guild.get_channel.return_value = channel
        await Configure.set_announcements_channel.callback(self.config, self.ctx, channel)
        self.assertEqual(config_store.get_announcements_channel(1), 22)
        with patch.object(discord.TextChannel, "send", new_callable=AsyncMock) as send:
            await Announce.announce.callback(self.cog, self.ctx, "3", None)
            self.assertEqual(send.await_args.args[0], "https://discord.gg/old?event=3")

    async def test_announcement_channel_picker_accepts_text_and_news(self):
        bot = discord.Bot()
        bot.add_cog(Configure(bot))
        config = next(command for command in bot.pending_application_commands if command.name == "config")
        command = next(option for option in config.to_dict()["options"] if option["name"] == "announcements")
        self.assertEqual(
            set(command["options"][0]["channel_types"]),
            {discord.ChannelType.text.value, discord.ChannelType.news.value},
        )

    async def test_incremental_template_edits_preserve_other_fields(self):
        role = MagicMock(spec=discord.Role)
        role.id = 4
        role.guild = self.guild
        role.is_default.return_value = False
        await Announce.create_announcement_template.callback(self.cog, self.ctx, "raid")
        await Announce.add_announcement_role.callback(self.cog, self.ctx, "RAID", role)
        await Announce.add_announcement_button.callback(
            self.cog, self.ctx, "raid", "Details", "https://example.com"
        )
        await Announce.add_announcement_button.callback(
            self.cog, self.ctx, "raid", "Stream", "https://example.com/live;quality=high"
        )
        self.assertEqual(
            config_store.get_announcement_template(1, "raid"),
            ([4], [["Details", "https://example.com"], ["Stream", "https://example.com/live;quality=high"]]),
        )
        await Announce.create_announcement_template.callback(self.cog, self.ctx, "RAID")
        self.assertIn("already exists", self.ctx.respond.await_args.args[0])
        await Announce.remove_announcement_role.callback(self.cog, self.ctx, "raid", "4")
        await Announce.remove_announcement_button.callback(self.cog, self.ctx, "raid", "details")
        self.assertEqual(
            config_store.get_announcement_template(1, "raid"),
            ([], [["Stream", "https://example.com/live;quality=high"]]),
        )

    async def test_template_edits_reject_invalid_duplicate_and_excess_entries(self):
        config_store.set_announcement_template(
            1, "raid", [1, 2, 3, 4, 5],
            [(f"Button {i}", f"https://example.com/{i}") for i in range(5)],
        )
        original = config_store.get_announcement_template(1, "raid")
        role = MagicMock(spec=discord.Role)
        role.guild = self.guild
        role.is_default.return_value = False
        role.id = 4
        await Announce.add_announcement_role.callback(self.cog, self.ctx, "raid", role)
        self.assertIn("already", self.ctx.respond.await_args.args[0])
        role.id = 6
        await Announce.add_announcement_role.callback(self.cog, self.ctx, "raid", role)
        self.assertIn("at most five", self.ctx.respond.await_args.args[0])
        role.is_default.return_value = True
        await Announce.add_announcement_role.callback(self.cog, self.ctx, "raid", role)
        self.assertIn("@everyone", self.ctx.respond.await_args.args[0])
        await Announce.add_announcement_button.callback(
            self.cog, self.ctx, "raid", "button 1", "https://example.com"
        )
        self.assertIn("already", self.ctx.respond.await_args.args[0])
        await Announce.add_announcement_button.callback(
            self.cog, self.ctx, "raid", "Extra", "https://example.com"
        )
        self.assertIn("at most five", self.ctx.respond.await_args.args[0])
        await Announce.add_announcement_button.callback(
            self.cog, self.ctx, "raid", "Bad", "javascript:alert(1)"
        )
        self.assertIn("valid HTTP", self.ctx.respond.await_args.args[0])
        await Announce.remove_announcement_role.callback(self.cog, self.ctx, "raid", "not a role")
        self.assertIn("Select a role", self.ctx.respond.await_args.args[0])
        await Announce.remove_announcement_button.callback(self.cog, self.ctx, "raid", "missing")
        self.assertIn("not in", self.ctx.respond.await_args.args[0])
        await Announce.remove_announcement_button.callback(self.cog, self.ctx, "missing", "missing")
        self.assertIn("does not exist", self.ctx.respond.await_args.args[0])
        self.assertEqual(config_store.get_announcement_template(1, "raid"), original)

    async def test_template_suggestions_include_deleted_roles(self):
        config_store.set_announcement_template(1, "raid", [42], [("Info", "https://example.com")])
        self.guild.get_role.return_value = None
        context = SimpleNamespace(
            interaction=SimpleNamespace(guild=self.guild), options={"name": "raid"}, value=""
        )
        roles = await template_role_choices(context)
        self.assertEqual(roles[0].value, "42")
        self.assertIn("Deleted", roles[0].name)
        self.assertEqual(await template_button_choices(context), ["Info"])
        await Announce.remove_announcement_role.callback(self.cog, self.ctx, "raid", roles[0].value)
        self.assertEqual(
            config_store.get_announcement_template(1, "raid"), ([], [["Info", "https://example.com"]])
        )

    async def test_template_configuration_requires_manage_server(self):
        self.ctx.author.guild_permissions.manage_guild = False
        role = MagicMock()
        commands = [
            (Announce.create_announcement_template, ("test",)),
            (Announce.add_announcement_role, ("test", role)),
            (Announce.remove_announcement_role, ("test", "4")),
            (Announce.add_announcement_button, ("test", "Info", "https://example.com")),
            (Announce.remove_announcement_button, ("test", "Info")),
            (Announce.list_announcement_templates, (None,)),
            (Announce.delete_announcement_template, ("test",)),
        ]
        for command, args in commands:
            with self.subTest(command=command.name):
                await command.callback(self.cog, self.ctx, *args)
                self.assertIn("Manage Server", self.ctx.respond.await_args.args[0])
        self.assertIsNone(config_store.get_announcement_template(1, "test"))

    async def test_template_list_shows_details_and_splits_long_lists(self):
        config_store.set_announcement_template(1, "raid", [42], [("Info", "https://example.com")])
        await Announce.list_announcement_templates.callback(self.cog, self.ctx, "raid")
        message = self.ctx.respond.await_args.args[0]
        self.assertIn("<@&42>", message)
        self.assertIn("https://example.com", message)
        self.assertEqual(self.ctx.respond.await_args.kwargs["allowed_mentions"].to_dict()["parse"], [])
        for index in range(45):
            config_store.create_announcement_template(1, f"{index:02} " + "x" * 90)
        self.ctx.respond.reset_mock()
        await Announce.list_announcement_templates.callback(self.cog, self.ctx, None)
        messages = [self.ctx.respond.await_args.args[0]] + [
            call.args[0] for call in self.ctx.followup.send.await_args_list
        ]
        self.assertTrue(all(len(message) <= 2000 for message in messages))
        combined = "\n".join(messages)
        self.assertIn("00 " + "x" * 90, combined)
        self.assertIn("44 " + "x" * 90, combined)

    async def test_command_defaults_to_manage_events(self):
        bot = discord.Bot()
        bot.add_cog(Announce(bot))
        command = next(command for command in bot.pending_application_commands if command.name == "announce")
        data = command.to_dict()
        self.assertEqual(data["default_member_permissions"], discord.Permissions(manage_events=True).value)
        send = next(option for option in data["options"] if option["name"] == "send")
        self.assertEqual(send["type"], 1)
        fields = {option["name"]: option for option in send["options"]}
        self.assertTrue(fields["event"]["required"])
        self.assertTrue(fields["event"]["autocomplete"])
        self.assertFalse(fields["template"]["required"])
        self.assertTrue(fields["template"]["autocomplete"])

    async def test_template_commands_register_under_announce(self):
        bot = discord.Bot()
        bot.add_cog(Configure(bot))
        bot.add_cog(Announce(bot))
        commands = {command.name: command.to_dict() for command in bot.pending_application_commands}
        self.assertNotIn("announcement-template", {option["name"] for option in commands["config"]["options"]})
        self.assertNotIn("at", commands)
        group = commands["announce"]
        self.assertEqual(group["default_member_permissions"], discord.Permissions(manage_events=True).value)
        self.assertEqual(group["contexts"], [discord.InteractionContextType.guild.value])
        self.assertEqual(
            {option["name"] for option in group["options"]},
            {"send", "create", "role", "button", "list", "delete"},
        )
        subgroups = {option["name"]: option for option in group["options"]}
        for subgroup in ("role", "button"):
            self.assertEqual(subgroups[subgroup]["type"], 2)
            self.assertEqual({option["name"] for option in subgroups[subgroup]["options"]}, {"add", "remove"})
            for command in subgroups[subgroup]["options"]:
                fields = {option["name"]: option for option in command["options"]}
                self.assertTrue(fields["name"]["required"])
                self.assertTrue(fields["name"]["autocomplete"])
        command = next(option for option in subgroups["button"]["options"] if option["name"] == "add")
        fields = {option["name"]: option for option in command["options"]}
        self.assertTrue(fields["label"]["required"])
        self.assertTrue(fields["url"]["required"])
        self.assertEqual(fields["label"]["max_length"], 80)
        self.assertEqual(fields["url"]["max_length"], 512)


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
