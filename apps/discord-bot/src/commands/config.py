import discord
from discord.ext import commands

from commands.announce import can_configure_announcements
from stores import config_store


class Configure(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

    config = discord.SlashCommandGroup(
        "config",
        "Configuration commands",
        default_permission=False
    )

    config_gs = config.create_subgroup(
        "gameserver",
        "Game server related configurations",
    )

    @config.command(name="announcements", description="Set the channel for event announcements")
    async def set_announcements_channel(
        self,
        ctx: discord.ApplicationContext,
        channel: discord.Option(
            discord.TextChannel,
            "Channel for event announcements",
            channel_types=[discord.ChannelType.text, discord.ChannelType.news],
        ),
    ):
        if not await can_configure_announcements(ctx):
            return
        if channel.guild.id != ctx.guild.id:
            await ctx.respond("The channel must belong to this server.", ephemeral=True)
            return
        config_store.set_announcements_channel(ctx.guild.id, channel.id)
        await ctx.respond(f"Announcements will be posted in {channel.mention}.", ephemeral=True)

    @config.command(
        name="quickchannel",
        description="Configure the channel used to create temporary voice channels"
    )
    async def set_quick_channel(
        self,
        ctx: discord.ApplicationContext,
        channel: discord.Option(
            discord.VoiceChannel,
            "Voice channel users join to create a temporary channel"
        ),
        category: discord.Option(
            discord.CategoryChannel,
            "Category for newly created temporary voice channels"
        )
    ):
        if ctx.guild is None:
            await ctx.respond("This command can only be used in a server.", ephemeral=True)
            return

        if not ctx.author.guild_permissions.manage_channels:
            await ctx.respond("You need `Manage Channels` permission to configure this.", ephemeral=True)
            return

        if channel.guild.id != ctx.guild.id or category.guild.id != ctx.guild.id:
            await ctx.respond("The channel and category must belong to this server.", ephemeral=True)
            return

        config_store.set_quick_channel_config(
            guild_id=ctx.guild.id,
            create_channel_id=channel.id,
            category_id=category.id
        )

        await ctx.respond(
            f"Quick channels will be created in {category.mention} "
            f"when users join {channel.mention}.",
            ephemeral=True
        )

    @config_gs.command(
        name="minecraft",
        description="Set the minecraft server address"
    )
    async def set_mc_server_address(self, ctx, server_address: str = None):
        if server_address is None:
            await ctx.respond(
                f"Successfully removed the minecraft server address.",
                ephemeral=True)
            return

        await ctx.respond(
            f"Successfully set the minecraft server address to `{server_address}`.",
            ephemeral=True)


def setup(bot):
    bot.add_cog(Configure(bot))
