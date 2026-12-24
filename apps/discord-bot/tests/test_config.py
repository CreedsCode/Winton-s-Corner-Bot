import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import discord

from commands.config import Configure
from stores import config_store, db


class QuickChannelConfigTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        patcher = patch.object(db, "DB_PATH", Path(self.directory.name) / "bot.db")
        patcher.start()
        self.addCleanup(patcher.stop)
        db.init_db()
        self.cog = Configure(MagicMock())
        self.ctx = SimpleNamespace(
            guild=SimpleNamespace(id=1),
            author=SimpleNamespace(guild_permissions=SimpleNamespace(manage_channels=True)),
            respond=AsyncMock(),
        )
        self.channel = MagicMock(spec=discord.VoiceChannel)
        self.channel.id = 2
        self.channel.guild = self.ctx.guild
        self.category = MagicMock(spec=discord.CategoryChannel)
        self.category.id = 3
        self.category.guild = self.ctx.guild

    async def test_configures_quick_channel_for_guild(self):
        await Configure.set_quick_channel.callback(self.cog, self.ctx, self.channel, self.category)
        self.assertEqual(config_store.get_quick_channel_config(1), (2, 3))
        self.ctx.respond.assert_awaited_once()

    async def test_config_updates_are_isolated_by_guild(self):
        config_store.set_quick_channel_config(1, 2, 3)
        config_store.set_quick_channel_config(4, 5, 6)
        config_store.set_quick_channel_config(1, 7, 8)
        self.assertEqual(config_store.get_quick_channel_config(1), (7, 8))
        self.assertEqual(config_store.get_quick_channel_config(4), (5, 6))
        self.assertIsNone(config_store.get_quick_channel_config(9))

    async def test_rejects_channels_from_another_guild(self):
        for item in (self.channel, self.category):
            with self.subTest(item=item):
                item.guild = SimpleNamespace(id=4)
                await Configure.set_quick_channel.callback(self.cog, self.ctx, self.channel, self.category)
                self.assertIsNone(config_store.get_quick_channel_config(1))
                self.assertIn("must belong to this server", self.ctx.respond.await_args.args[0])
                item.guild = self.ctx.guild

    async def test_requires_manage_channels(self):
        self.ctx.author.guild_permissions.manage_channels = False
        await Configure.set_quick_channel.callback(self.cog, self.ctx, self.channel, self.category)
        self.assertIsNone(config_store.get_quick_channel_config(1))
        self.assertIn("Manage Channels", self.ctx.respond.await_args.args[0])


if __name__ == "__main__":
    unittest.main()
