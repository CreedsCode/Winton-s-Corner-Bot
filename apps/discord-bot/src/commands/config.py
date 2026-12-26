import discord
from discord.ext import commands

from commands.announce import template_choices, validate_buttons
from stores import config_store


async def can_configure_announcements(ctx: discord.ApplicationContext) -> bool:
    if ctx.guild is None:
        await ctx.respond("This command can only be used in a server.", ephemeral=True)
        return False
    if not ctx.author.guild_permissions.manage_guild:
        await ctx.respond("You need `Manage Server` permission to configure announcements.", ephemeral=True)
        return False
    return True


async def template_role_choices(ctx: discord.AutocompleteContext):
    guild = ctx.interaction.guild
    name = ctx.options.get("name")
    template = config_store.get_announcement_template(guild.id, name) if guild and name else None
    if template is None:
        return []
    query = (ctx.value or "").casefold()
    choices = []
    for role_id in template[0]:
        role = guild.get_role(role_id)
        label = role.name if role else f"Deleted role ({role_id})"
        if query in label.casefold() or query in str(role_id):
            choices.append(discord.OptionChoice(name=label[:100], value=str(role_id)))
    return choices[:25]


async def template_button_choices(ctx: discord.AutocompleteContext):
    guild = ctx.interaction.guild
    name = ctx.options.get("name")
    template = config_store.get_announcement_template(guild.id, name) if guild and name else None
    if template is None:
        return []
    query = (ctx.value or "").casefold()
    return [label for label, _ in template[1] if query in label.casefold()][:25]


async def send_template_list(ctx: discord.ApplicationContext, lines: list[str]):
    chunks = []
    chunk = ""
    for line in lines:
        if chunk and len(chunk) + len(line) + 1 > 1900:
            chunks.append(chunk)
            chunk = ""
        chunk = f"{chunk}\n{line}" if chunk else line
    if chunk:
        chunks.append(chunk)
    await ctx.respond(chunks[0], ephemeral=True, allowed_mentions=discord.AllowedMentions.none())
    for chunk in chunks[1:]:
        await ctx.followup.send(chunk, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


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
    announcement_templates = discord.SlashCommandGroup(
        "at",
        "Manage reusable announcement templates",
        default_member_permissions=discord.Permissions(manage_guild=True),
        contexts={discord.InteractionContextType.guild},
    )
    announcement_roles = announcement_templates.create_subgroup(
        "role", "Manage roles in announcement templates",
    )
    announcement_buttons = announcement_templates.create_subgroup(
        "button", "Manage buttons in announcement templates",
    )

    @config.command(name="announcements", description="Set the channel for event announcements")
    async def set_announcements_channel(
        self,
        ctx: discord.ApplicationContext,
        channel: discord.Option(discord.TextChannel, "Channel for event announcements"),
    ):
        if not await can_configure_announcements(ctx):
            return
        if channel.guild.id != ctx.guild.id:
            await ctx.respond("The channel must belong to this server.", ephemeral=True)
            return
        config_store.set_announcements_channel(ctx.guild.id, channel.id)
        await ctx.respond(f"Announcements will be posted in {channel.mention}.", ephemeral=True)

    @announcement_templates.command(name="create", description="Create an empty announcement template")
    async def create_announcement_template(
        self,
        ctx: discord.ApplicationContext,
        name: discord.Option(str, "Template name", max_length=100),
    ):
        if not await can_configure_announcements(ctx):
            return
        name = name.strip()
        if not name:
            await ctx.respond("The template name cannot be empty.", ephemeral=True)
            return
        if not config_store.create_announcement_template(ctx.guild.id, name):
            await ctx.respond("A template with that name already exists.", ephemeral=True)
            return
        await ctx.respond("Announcement template created.", ephemeral=True)

    async def _update_template(self, ctx, name, update, success_message):
        try:
            updated = config_store.update_announcement_template(ctx.guild.id, name, update)
        except ValueError as exc:
            await ctx.respond(str(exc), ephemeral=True)
            return
        if not updated:
            await ctx.respond("That announcement template does not exist in this server.", ephemeral=True)
            return
        await ctx.respond(success_message, ephemeral=True)

    @announcement_roles.command(name="add", description="Add a role to an announcement template")
    async def add_announcement_role(
        self,
        ctx: discord.ApplicationContext,
        name: discord.Option(str, "Template name", autocomplete=template_choices),
        role: discord.Option(discord.Role, "Role to ping"),
    ):
        if not await can_configure_announcements(ctx):
            return
        if role.guild.id != ctx.guild.id or role.is_default():
            await ctx.respond("Choose server roles other than @everyone.", ephemeral=True)
            return

        def add(roles, buttons):
            if role.id in roles:
                raise ValueError("That role is already in the template.")
            if len(roles) >= 5:
                raise ValueError("A template can have at most five roles.")
            roles.append(role.id)

        await self._update_template(ctx, name, add, "Role added to the template.")

    @announcement_roles.command(name="remove", description="Remove a role from an announcement template")
    async def remove_announcement_role(
        self,
        ctx: discord.ApplicationContext,
        name: discord.Option(str, "Template name", autocomplete=template_choices),
        role: discord.Option(str, "Role to remove", autocomplete=template_role_choices),
    ):
        if not await can_configure_announcements(ctx):
            return
        try:
            role_id = int(role)
        except ValueError:
            await ctx.respond("Select a role from the suggestions.", ephemeral=True)
            return

        def remove(roles, buttons):
            if role_id not in roles:
                raise ValueError("That role is not in the template.")
            roles.remove(role_id)

        await self._update_template(ctx, name, remove, "Role removed from the template.")

    @announcement_buttons.command(name="add", description="Add a link button to an announcement template")
    async def add_announcement_button(
        self,
        ctx: discord.ApplicationContext,
        name: discord.Option(str, "Template name", autocomplete=template_choices),
        label: discord.Option(str, "Button label", max_length=80),
        url: discord.Option(str, "Button URL", max_length=512),
    ):
        if not await can_configure_announcements(ctx):
            return
        try:
            button = validate_buttons([(label, url)])[0]
        except ValueError as exc:
            await ctx.respond(str(exc), ephemeral=True)
            return

        def add(roles, buttons):
            if any(existing_label.casefold() == button[0].casefold() for existing_label, _ in buttons):
                raise ValueError("A button with that label is already in the template.")
            if len(buttons) >= 5:
                raise ValueError("A template can have at most five buttons.")
            buttons.append(list(button))

        await self._update_template(ctx, name, add, "Button added to the template.")

    @announcement_buttons.command(name="remove", description="Remove a button from an announcement template")
    async def remove_announcement_button(
        self,
        ctx: discord.ApplicationContext,
        name: discord.Option(str, "Template name", autocomplete=template_choices),
        label: discord.Option(str, "Button label", autocomplete=template_button_choices),
    ):
        if not await can_configure_announcements(ctx):
            return

        def remove(roles, buttons):
            for index, (existing_label, _) in enumerate(buttons):
                if existing_label.casefold() == label.casefold():
                    buttons.pop(index)
                    return
            raise ValueError("That button is not in the template.")

        await self._update_template(ctx, name, remove, "Button removed from the template.")

    @announcement_templates.command(name="list", description="List announcement templates or show one template")
    async def list_announcement_templates(
        self,
        ctx: discord.ApplicationContext,
        name: discord.Option(str, "Template to show", autocomplete=template_choices, required=False) = None,
    ):
        if not await can_configure_announcements(ctx):
            return
        if name is None:
            names = config_store.list_announcement_templates(ctx.guild.id)
            if not names:
                await ctx.respond("There are no announcement templates in this server.", ephemeral=True)
                return
            lines = ["**Announcement templates**"] + [
                f"- {discord.utils.escape_markdown(item)}" for item in names
            ]
        else:
            template = config_store.get_announcement_template(ctx.guild.id, name)
            if template is None:
                await ctx.respond("That announcement template does not exist in this server.", ephemeral=True)
                return
            roles, buttons = template
            lines = [f"**Template: {discord.utils.escape_markdown(name)}**", "**Roles:**"]
            lines.extend(f"- <@&{role_id}>" for role_id in roles)
            if not roles:
                lines.append("- None")
            lines.append("**Buttons:**")
            lines.extend(f"- {discord.utils.escape_markdown(label)}: {url}" for label, url in buttons)
            if not buttons:
                lines.append("- None")
        await send_template_list(ctx, lines)

    @announcement_templates.command(name="delete", description="Delete an announcement template")
    async def delete_announcement_template(
        self,
        ctx: discord.ApplicationContext,
        name: discord.Option(str, "Template name", autocomplete=template_choices),
    ):
        if not await can_configure_announcements(ctx):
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
