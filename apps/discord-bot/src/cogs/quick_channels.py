import logging

import discord
from discord.ext import commands

from stores import config_store, quick_channel_store


logger = logging.getLogger(__name__)


class QuickChannelSetupModal(discord.ui.DesignerModal):
    def __init__(self, guild_id: int, user_id: int, visibility: config_store.QuickChannelVisibility):
        super().__init__(title="Member Setup", timeout=300)
        self.guild_id = guild_id
        self.user_id = user_id
        self.visibility = discord.ui.Select(
            custom_id="quickchannel_visibility",
            options=[
                discord.SelectOption(
                    label=mode.title(), value=mode, description=hint, default=mode == visibility
                )
                for mode, hint in (
                    ("public", "Visible to everyone."),
                    ("regulars", "Visible to regulars; private if the role is missing."),
                    ("private", "Hidden from @everyone."),
                )
            ],
        )
        self.add_item(discord.ui.Label(
            "Quick channel visibility",
            self.visibility,
            description="Applies to new quick channels you create in this server.",
        ))

    async def callback(self, interaction: discord.Interaction):
        if interaction.guild_id != self.guild_id or interaction.user.id != self.user_id:
            await interaction.response.send_message("This setup is not for you.", ephemeral=True)
            return
        values = self.visibility.values
        if len(values) != 1 or values[0] not in ("public", "regulars", "private"):
            await interaction.response.send_message("Choose a valid visibility option.", ephemeral=True)
            return
        visibility = values[0]
        config_store.set_quick_channel_visibility(self.guild_id, self.user_id, visibility)
        await interaction.response.send_message(
            f"Your new quick channels will be {visibility} in this server.", ephemeral=True
        )


class QuickChannels(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._startup_cleanup_done = False

    @commands.slash_command(
        name="setup",
        description="Configure your quick channel preferences",
        contexts={discord.InteractionContextType.guild},
    )
    async def setup_command(self, ctx: discord.ApplicationContext):
        if ctx.guild is None:
            await ctx.respond("This command can only be used in a server.", ephemeral=True)
            return
        visibility = config_store.get_quick_channel_visibility(ctx.guild.id, ctx.author.id)
        await ctx.send_modal(QuickChannelSetupModal(ctx.guild.id, ctx.author.id, visibility))

    async def _cleanup_stale_quick_channels(self):
        for guild_id, channel_id in quick_channel_store.get_all_quick_channels():
            guild = self.bot.get_guild(guild_id)
            if guild is None:
                quick_channel_store.remove_quick_channel(guild_id, channel_id)
                continue

            channel = guild.get_channel(channel_id)
            if channel is not None:
                continue

            try:
                await guild.fetch_channel(channel_id)
            except discord.NotFound:
                quick_channel_store.remove_quick_channel(guild_id, channel_id)
            except discord.Forbidden:
                pass

    @commands.Cog.listener()
    async def on_ready(self):
        if self._startup_cleanup_done:
            return

        await self._cleanup_stale_quick_channels()
        self._startup_cleanup_done = True

    @commands.Cog.listener()
    async def on_voice_state_update(self, member: discord.Member, before: discord.VoiceState, after: discord.VoiceState):
        if before.channel is not None:
            previous_channel = before.channel
            if (
                len(previous_channel.voice_states) == 0
                and quick_channel_store.is_quick_channel(member.guild.id, previous_channel.id)
            ):
                try:
                    await previous_channel.delete(reason='Quick channel is empty.')
                except discord.NotFound:
                    pass
                quick_channel_store.remove_quick_channel(member.guild.id, previous_channel.id)

        config = config_store.get_quick_channel_config(member.guild.id)
        if config is None or after.channel is None:
            return

        trigger_channel_id, category_id = config
        if after.channel.id != trigger_channel_id:
            return

        category = member.guild.get_channel(category_id)
        if not isinstance(category, discord.CategoryChannel):
            print(
                f"Could not create quick channel for guild {member.guild.id}: "
                f"configured category {category_id} was not found."
            )
            return

        bot_member = member.guild.me
        if bot_member is None:
            logger.error("Could not create quick channel in guild %s: bot member is unavailable.", member.guild.id)
            return
        bot_role = bot_member.top_role
        bot_target = bot_member if bot_role.is_default() else bot_role
        visibility = config_store.get_quick_channel_visibility(member.guild.id, member.id)
        private = visibility != "public"
        creator_overwrite = discord.PermissionOverwrite(move_members=True, manage_channels=True)
        if private:
            creator_overwrite.view_channel = True
            creator_overwrite.connect = True
        overwrites = {
            member.guild.default_role: discord.PermissionOverwrite(view_channel=not private),
            member: creator_overwrite,
        }
        bot_overwrite = overwrites.setdefault(bot_target, discord.PermissionOverwrite())
        bot_overwrite.view_channel = True
        bot_overwrite.connect = True
        bot_overwrite.manage_channels = True

        if visibility == "regulars":
            regulars_role_id = config_store.get_regulars_role(member.guild.id)
            regulars_role = member.guild.get_role(regulars_role_id) if regulars_role_id is not None else None
            if regulars_role is None or regulars_role.is_default():
                logger.warning(
                    "Regulars role %s is unavailable in guild %s; creating a private quick channel for user %s.",
                    regulars_role_id, member.guild.id, member.id,
                )
            else:
                regulars_overwrite = overwrites.setdefault(regulars_role, discord.PermissionOverwrite())
                regulars_overwrite.view_channel = True
                regulars_overwrite.connect = True

        quick_channel = await member.guild.create_voice_channel(
            name=member.display_name + "'s Channel",
            category=category,
            bitrate=member.guild.bitrate_limit,
            overwrites=overwrites,
        )
        quick_channel_store.add_quick_channel(member.guild.id, quick_channel.id)
        await member.move_to(quick_channel)


def setup(bot):
    bot.add_cog(QuickChannels(bot))
