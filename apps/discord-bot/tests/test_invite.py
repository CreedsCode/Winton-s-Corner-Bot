import asyncio
import sqlite3
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from commands.invite import Invite
from stores import db, invite_store


class InviteDatabaseTest(unittest.TestCase):
    def test_existing_invites_are_migrated_with_original_default_expiry(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bot.db"
            with sqlite3.connect(path) as connection:
                connection.execute(
                    """
                    CREATE TABLE temporary_invites (
                        guild_id INTEGER NOT NULL,
                        channel_id INTEGER NOT NULL,
                        user_id INTEGER NOT NULL,
                        had_view_channel BOOLEAN NOT NULL,
                        created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                        PRIMARY KEY (guild_id, channel_id, user_id)
                    )
                    """
                )
                connection.execute(
                    "INSERT INTO temporary_invites VALUES (1, 2, 3, 0, '2026-01-01 12:00:00')"
                )
            with patch.object(db, "DB_PATH", path):
                db.init_db()
                db.init_db()
                row = invite_store.get_all_temporary_invites()[0]
            self.assertEqual(datetime.fromisoformat(row[4]), datetime(2026, 1, 1, 12, 10, tzinfo=timezone.utc))


class InviteTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = patch.object(db, "DB_PATH", Path(self.directory.name) / "bot.db")
        patcher.start()
        self.addCleanup(patcher.stop)
        db.init_db()
        self.cog = Invite(MagicMock())
        self.addCleanup(self.cog.cog_unload)

        self.channel = MagicMock(spec=discord.VoiceChannel)
        self.channel.id = 2
        self.channel.name = "Voice"
        self.channel.overwrites = {}
        self.channel.permissions_for.return_value.manage_channels = True
        self.channel.set_permissions = AsyncMock()
        self.user = MagicMock()
        self.user.id = 3
        self.user.mention = "<@3>"
        self.ctx = SimpleNamespace(
            guild=SimpleNamespace(id=1, me=object()),
            author=SimpleNamespace(voice=SimpleNamespace(channel=self.channel)),
            respond=AsyncMock(),
        )

    async def test_explicit_and_default_durations_are_persisted(self):
        for duration, expected in ((45, 45), (None, 10)):
            before = datetime.now(timezone.utc)
            await Invite.invite_user.callback(self.cog, self.ctx, self.user, duration)
            expires_at = datetime.fromisoformat(invite_store.get_all_temporary_invites()[0][4])
            self.assertGreaterEqual(expires_at, before + timedelta(minutes=expected))
            self.assertLessEqual(expires_at, datetime.now(timezone.utc) + timedelta(minutes=expected))

    async def test_invite_does_not_require_manage_channels(self):
        self.channel.permissions_for.return_value.manage_channels = False
        self.channel.permissions_for.return_value.manage_roles = True
        await Invite.invite_user.callback(self.cog, self.ctx, self.user, 20)
        self.channel.set_permissions.assert_awaited_once()
        self.assertIsNotNone(invite_store.get_temporary_invite(1, 2, 3))

    async def test_discord_permission_denial_is_actionable(self):
        self.channel.permissions_for.return_value = discord.Permissions(
            manage_roles=True, view_channel=True
        )
        self.channel.set_permissions.side_effect = discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"),
            {"code": 50013, "message": "Missing Permissions"},
        )
        with self.assertLogs("commands.invite", level="WARNING") as logs:
            await Invite.invite_user.callback(self.cog, self.ctx, self.user, 20)
        response = self.ctx.respond.await_args
        self.assertEqual(response.args[0], "Discord denied the permission change.")
        self.assertIn("Discord code 50013", logs.output[0])
        self.assertIn("manage_permissions=True", logs.output[0])
        self.assertIn("view_channel=True", logs.output[0])
        self.assertIn("requested overwrite allow=['view_channel']", logs.output[0])
        self.assertTrue(response.kwargs["ephemeral"])
        self.assertIsNone(invite_store.get_temporary_invite(1, 2, 3))

    async def test_discord_permission_denial_reports_missing_effective_permissions(self):
        self.channel.permissions_for.return_value = discord.Permissions.none()
        self.channel.set_permissions.side_effect = discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"), "Permission denied"
        )
        with self.assertLogs("commands.invite", level="WARNING") as logs:
            await Invite.invite_user.callback(self.cog, self.ctx, self.user, 20)
        self.assertIn("manage_permissions=False", logs.output[0])
        self.assertIn("view_channel=False", logs.output[0])
        self.assertEqual(self.ctx.respond.await_args.args[0], "Discord denied the permission change.")
        self.assertIsNone(invite_store.get_temporary_invite(1, 2, 3))

    async def test_discord_permission_denial_when_bot_member_is_unavailable(self):
        self.ctx.guild.me = None
        self.channel.set_permissions.side_effect = discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"), "Permission denied"
        )
        with self.assertLogs("commands.invite", level="WARNING") as logs:
            await Invite.invite_user.callback(self.cog, self.ctx, self.user, 20)
        self.assertIn("cached effective permissions: unavailable", logs.output[0])
        self.assertEqual(self.ctx.respond.await_args.args[0], "Discord denied the permission change.")
        self.assertIsNone(invite_store.get_temporary_invite(1, 2, 3))

    async def test_reinvite_preserves_original_permission(self):
        await Invite.invite_user.callback(self.cog, self.ctx, self.user, 20)
        old_task = self.cog.temporary_voice_invites[(1, 2, 3)]
        self.channel.overwrites = {self.user: discord.PermissionOverwrite(view_channel=True)}
        await Invite.invite_user.callback(self.cog, self.ctx, self.user, 45)
        self.assertFalse(invite_store.get_temporary_invite(1, 2, 3))
        self.assertTrue(old_task.cancelling())

    async def test_failed_reinvite_keeps_existing_expiration(self):
        await Invite.invite_user.callback(self.cog, self.ctx, self.user, 20)
        old_task = self.cog.temporary_voice_invites[(1, 2, 3)]
        old_expiration = invite_store.get_all_temporary_invites()[0][4]
        self.channel.set_permissions.side_effect = discord.Forbidden(
            SimpleNamespace(status=403, reason="Forbidden"), "Permission denied"
        )
        await Invite.invite_user.callback(self.cog, self.ctx, self.user, 45)
        self.assertIs(self.cog.temporary_voice_invites[(1, 2, 3)], old_task)
        self.assertFalse(old_task.cancelling())
        self.assertEqual(invite_store.get_all_temporary_invites()[0][4], old_expiration)

    async def test_restoration_uses_stored_deadline(self):
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=37)
        invite_store.add_temporary_invite(1, 2, 3, False, expires_at.isoformat())
        with patch.object(self.cog, "expire_temporary_voice_invite", new_callable=AsyncMock) as expire:
            await self.cog._restore_temporary_invites()
            await asyncio.sleep(0)
        expire.assert_awaited_once_with(guild_id=1, channel_id=2, user_id=3, expires_at=expires_at)

    async def test_expired_invite_is_revoked_immediately(self):
        with (
            patch("commands.invite.asyncio.sleep", new_callable=AsyncMock) as sleep,
            patch.object(self.cog, "revoke_temporary_voice_invite", new_callable=AsyncMock) as revoke,
        ):
            await self.cog.expire_temporary_voice_invite(
                1, 2, 3, datetime.now(timezone.utc) - timedelta(minutes=1)
            )
        sleep.assert_awaited_once_with(0)
        revoke.assert_awaited_once()

    async def test_voice_state_change_in_same_channel_does_not_consume_invite(self):
        state = SimpleNamespace(channel=self.channel)
        with patch.object(self.cog, "revoke_temporary_voice_invite", new_callable=AsyncMock) as revoke:
            await self.cog.on_voice_state_update(self.user, state, state)
        revoke.assert_not_awaited()

    async def test_joining_channel_consumes_invite(self):
        self.user.guild.id = 1
        with patch.object(self.cog, "revoke_temporary_voice_invite", new_callable=AsyncMock) as revoke:
            await self.cog.on_voice_state_update(
                self.user, SimpleNamespace(channel=None), SimpleNamespace(channel=self.channel)
            )
        revoke.assert_awaited_once_with(
            guild_id=1, channel_id=2, user_id=3, reason="Temporary access consumed."
        )


if __name__ == "__main__":
    unittest.main()
