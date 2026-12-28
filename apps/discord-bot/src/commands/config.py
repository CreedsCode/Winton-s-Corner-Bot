import discord
from discord.ext import commands

from stores import config_store


class Configure(commands.Cog):

    def __init__(self, bot):
        self.bot = bot

    config = discord.SlashCommandGroup(
        "config",
        "Configuration commands",
        default_member_permissions=discord.Permissions(manage_guild=True)
    )

    config_gs = config.create_subgroup(
        "gameserver",
        "Game server related configurations",
    )

    @config.command(name="regulars", description="Set or clear the regulars role")
    async def set_regulars_role(
        self,
        ctx: discord.ApplicationContext,
        role: discord.Option(discord.Role, "Regulars role; omit to clear", required=False) = None,
    ):
        if ctx.guild is None:
            await ctx.respond("This command can only be used in a server.", ephemeral=True)
            return
        if role is not None and (role.guild.id != ctx.guild.id or role.is_default()):
            await ctx.respond("Choose a server role other than @everyone.", ephemeral=True)
            return
        config_store.set_regulars_role(ctx.guild.id, role.id if role is not None else None)
        if role is None:
            await ctx.respond("The regulars role has been cleared.", ephemeral=True)
        else:
            await ctx.respond(
                f"The regulars role is now {role.mention}.",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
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
        if ctx.guild is None:
            await ctx.respond("This command can only be used in a server.", ephemeral=True)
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
