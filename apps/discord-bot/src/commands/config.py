import discord
from discord.ext import commands

from commands.announce import template_choices, validate_buttons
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
    announcement_templates = config.create_subgroup(
        "announcement-template",
        "Manage reusable announcement templates",
    )

    @config.command(name="announcements", description="Set the channel for event announcements")
    async def set_announcements_channel(
        self,
        ctx: discord.ApplicationContext,
        channel: discord.Option(discord.TextChannel, "Channel for event announcements"),
    ):
        if ctx.guild is None:
            await ctx.respond("This command can only be used in a server.", ephemeral=True)
            return
        if not ctx.author.guild_permissions.manage_guild:
            await ctx.respond("You need `Manage Server` permission to configure announcements.", ephemeral=True)
            return
        if channel.guild.id != ctx.guild.id:
            await ctx.respond("The channel must belong to this server.", ephemeral=True)
            return
        config_store.set_announcements_channel(ctx.guild.id, channel.id)
        await ctx.respond(f"Announcements will be posted in {channel.mention}.", ephemeral=True)

    @announcement_templates.command(name="set", description="Create or replace an announcement template")
    async def set_announcement_template(
        self,
        ctx: discord.ApplicationContext,
        name: discord.Option(str, "Template name", max_length=100),
        role1: discord.Option(discord.Role, "First role to ping", required=False) = None,
        role2: discord.Option(discord.Role, "Second role to ping", required=False) = None,
        role3: discord.Option(discord.Role, "Third role to ping", required=False) = None,
        role4: discord.Option(discord.Role, "Fourth role to ping", required=False) = None,
        role5: discord.Option(discord.Role, "Fifth role to ping", required=False) = None,
        button1_label: discord.Option(str, "First button label", required=False, max_length=80) = None,
        button1_url: discord.Option(str, "First button URL", required=False, max_length=512) = None,
        button2_label: discord.Option(str, "Second button label", required=False, max_length=80) = None,
        button2_url: discord.Option(str, "Second button URL", required=False, max_length=512) = None,
        button3_label: discord.Option(str, "Third button label", required=False, max_length=80) = None,
        button3_url: discord.Option(str, "Third button URL", required=False, max_length=512) = None,
        button4_label: discord.Option(str, "Fourth button label", required=False, max_length=80) = None,
        button4_url: discord.Option(str, "Fourth button URL", required=False, max_length=512) = None,
        button5_label: discord.Option(str, "Fifth button label", required=False, max_length=80) = None,
        button5_url: discord.Option(str, "Fifth button URL", required=False, max_length=512) = None,
    ):
        if ctx.guild is None:
            await ctx.respond("This command can only be used in a server.", ephemeral=True)
            return
        if not ctx.author.guild_permissions.manage_guild:
            await ctx.respond("You need `Manage Server` permission to configure announcements.", ephemeral=True)
            return
        name = name.strip()
        if not name:
            await ctx.respond("The template name cannot be empty.", ephemeral=True)
            return
        roles = [role for role in (role1, role2, role3, role4, role5) if role is not None]
        if any(role.guild.id != ctx.guild.id or role.is_default() for role in roles):
            await ctx.respond("Choose server roles other than @everyone.", ephemeral=True)
            return
        try:
            parsed_buttons = validate_buttons([
                (button1_label, button1_url),
                (button2_label, button2_url),
                (button3_label, button3_url),
                (button4_label, button4_url),
                (button5_label, button5_url),
            ])
        except ValueError as exc:
            await ctx.respond(str(exc), ephemeral=True)
            return
        role_ids = list(dict.fromkeys(role.id for role in roles))
        config_store.set_announcement_template(ctx.guild.id, name, role_ids, parsed_buttons)
        await ctx.respond(f"Announcement template `{discord.utils.escape_markdown(name)}` saved.", ephemeral=True)

    @announcement_templates.command(name="delete", description="Delete an announcement template")
    async def delete_announcement_template(
        self,
        ctx: discord.ApplicationContext,
        name: discord.Option(str, "Template name", autocomplete=template_choices),
    ):
        if ctx.guild is None:
            await ctx.respond("This command can only be used in a server.", ephemeral=True)
            return
        if not ctx.author.guild_permissions.manage_guild:
            await ctx.respond("You need `Manage Server` permission to configure announcements.", ephemeral=True)
            return
        if not config_store.delete_announcement_template(ctx.guild.id, name):
            await ctx.respond("That announcement template does not exist in this server.", ephemeral=True)
            return
        await ctx.respond("Announcement template deleted.", ephemeral=True)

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
