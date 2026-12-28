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
                    ("regulars", "Visible to regulars"),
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
        description="Configure your member settings",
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

    async def _discard_failed_channel(self, guild_id: int, channel: discord.VoiceChannel):
        try:
            await channel.delete(reason="Quick channel setup failed.")
        except discord.NotFound:
            pass
        except discord.HTTPException:
            logger.exception("Could not delete incomplete quick channel %s in guild %s.", channel.id, guild_id)
            return
        quick_channel_store.remove_quick_channel(guild_id, channel.id)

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
        category_permissions = category.permissions_for(bot_member)
        if (
            category.overwrites_for(member.guild.default_role).view_channel is not False
            or not category_permissions.view_channel
            or not category_permissions.manage_channels
            or not category_permissions.manage_roles
        ):
            logger.error(
                "Could not create quick channel in guild %s: category must hide @everyone and give "
                "the bot View Channel, Manage Channels and Manage Permissions.", member.guild.id,
            )
            return
        visibility = config_store.get_quick_channel_visibility(member.guild.id, member.id)
        regulars_role = None
        if visibility == "regulars":
            regulars_role_id = config_store.get_regulars_role(member.guild.id)
            regulars_role = member.guild.get_role(regulars_role_id) if regulars_role_id is not None else None
            if regulars_role is None or regulars_role.is_default():
                logger.warning(
                    "Regulars role %s is unavailable in guild %s; creating a private quick channel for user %s.",
                    regulars_role_id, member.guild.id, member.id,
                )
        visibility_label = "" if visibility == "public" else f"{visibility.title()} "
        quick_channel = await member.guild.create_voice_channel(
            name=f"{member.display_name}'s {visibility_label}Channel",
            category=category,
            bitrate=member.guild.bitrate_limit,
        )
        quick_channel_store.add_quick_channel(member.guild.id, quick_channel.id)
        inherited_permissions = quick_channel.permissions_for(bot_member)
        if (
            quick_channel.overwrites_for(member.guild.default_role).view_channel is not False
            or not inherited_permissions.view_channel
            or not inherited_permissions.manage_channels
            or not inherited_permissions.manage_roles
        ):
            logger.error(
                "Quick channel %s in guild %s did not inherit the required category permissions.",
                quick_channel.id, member.guild.id,
            )
            await self._discard_failed_channel(member.guild.id, quick_channel)
            return

        overwrites = {}

        def overwrite_for(target):
            if target not in overwrites:
                overwrites[target] = quick_channel.overwrites_for(target)
            return overwrites[target]

        creator_overwrite = overwrite_for(member)
        creator_overwrite.view_channel = True
        creator_overwrite.read_message_history = True
        creator_overwrite.move_members = True
        creator_overwrite.manage_channels = True
        if regulars_role is not None and not regulars_role.is_default():
            regulars_overwrite = overwrite_for(regulars_role)
            regulars_overwrite.view_channel = True
            regulars_overwrite.read_message_history = True
        if visibility == "public":
            everyone_overwrite = overwrite_for(member.guild.default_role)
            everyone_overwrite.view_channel = True
            everyone_overwrite.read_message_history = True

        try:
            for target, overwrite in overwrites.items():
                await quick_channel.set_permissions(target, overwrite=overwrite)
        except discord.HTTPException:
            logger.exception("Could not configure quick channel %s in guild %s.", quick_channel.id, member.guild.id)
            await self._discard_failed_channel(member.guild.id, quick_channel)
            return
        await member.move_to(quick_channel)


def setup(bot):
    bot.add_cog(QuickChannels(bot))
