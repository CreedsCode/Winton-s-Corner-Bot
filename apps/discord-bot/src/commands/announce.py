import logging
from urllib.parse import urlsplit

import discord
from discord.ext import commands

from stores import config_store


logger = logging.getLogger(__name__)
ACTIVE_EVENT_STATUSES = {discord.ScheduledEventStatus.scheduled, discord.ScheduledEventStatus.active}


def validate_buttons(entries: list[tuple[str | None, str | None]]) -> list[tuple[str, str]]:
    buttons = []
    for index, (label, url) in enumerate(entries, start=1):
        if label is None and url is None:
            continue
        label = label.strip() if label is not None else ""
        url = url.strip() if url is not None else ""
        if not label or not url:
            raise ValueError(f"Button {index} needs both a label and a URL.")
        if len(label) > 80:
            raise ValueError(f"Button {index}'s label must be at most 80 characters.")
        try:
            parsed = urlsplit(url)
            valid_url = (
                parsed.scheme in ("https", "http")
                and bool(parsed.hostname)
                and not any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in url)
                and len(url) <= 512
            )
        except ValueError:
            valid_url = False
        if not valid_url:
            raise ValueError(f"Button {index} needs a valid HTTP or HTTPS URL of at most 512 characters.")
        buttons.append((label, url))
    return buttons


async def event_choices(ctx: discord.AutocompleteContext):
    if ctx.interaction.guild is None:
        return []
    try:
        events = await ctx.interaction.guild.fetch_scheduled_events(with_user_count=False)
    except discord.HTTPException:
        logger.exception("Could not fetch events for announcement autocomplete")
        return []
    query = (ctx.value or "").casefold()
    return [
        discord.OptionChoice(name=event.name[:100], value=str(event.id))
        for event in events
        if event.status in ACTIVE_EVENT_STATUSES and query in event.name.casefold()
    ][:25]


async def template_choices(ctx: discord.AutocompleteContext):
    guild = ctx.interaction.guild
    if guild is None:
        return []
    query = (ctx.value or "").casefold()
    return [
        name for name in config_store.list_announcement_templates(guild.id)
        if query in name.casefold()
    ][:25]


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


class Announce(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    announcement_templates = discord.SlashCommandGroup(
        "template",
        "Manage announcement templates",
        default_member_permissions=discord.Permissions(manage_guild=True),
        contexts={discord.InteractionContextType.guild},
    )
    announcement_roles = announcement_templates.create_subgroup(
        "role", "Manage roles in announcement templates",
    )
    announcement_buttons = announcement_templates.create_subgroup(
        "button", "Manage buttons in announcement templates",
    )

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

    @commands.slash_command(
        name="announce",
        description="Announce a scheduled server event",
        contexts={discord.InteractionContextType.guild},
    )
    @discord.default_permissions(manage_events=True)
    async def announce(
        self,
        ctx: discord.ApplicationContext,
        event: discord.Option(str, "Select a scheduled event", autocomplete=event_choices),
        template: discord.Option(str, "Optional announcement template", autocomplete=template_choices, required=False) = None,
    ):
        await ctx.defer(ephemeral=True)
        guild = ctx.guild
        if guild is None:
            await ctx.followup.send("This command can only be used in a server.", ephemeral=True)
            return

        channel_id = config_store.get_announcements_channel(guild.id)
        if channel_id is None:
            await ctx.followup.send("Configure an announcement channel with `/config announcements` first.", ephemeral=True)
            return
        channel = guild.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            await ctx.followup.send("The configured announcement channel is unavailable. Reconfigure it first.", ephemeral=True)
            return

        selected_template = config_store.get_announcement_template(guild.id, template) if template else ([], [])
        if selected_template is None:
            await ctx.followup.send("That announcement template does not exist in this server.", ephemeral=True)
            return

        try:
            event_id = int(event)
            if event_id <= 0:
                raise ValueError
        except (ValueError, TypeError):
            await ctx.followup.send("Select an event from the suggestions.", ephemeral=True)
            return

        try:
            selected_event = await guild.fetch_scheduled_event(event_id, with_user_count=False)
            if selected_event is None or selected_event.status not in ACTIVE_EVENT_STATUSES:
                await ctx.followup.send("That event is no longer scheduled or active.", ephemeral=True)
                return
        except discord.NotFound:
            await ctx.followup.send("That event no longer exists in this server.", ephemeral=True)
            return
        except discord.Forbidden:
            await ctx.followup.send("I cannot read this server's events. Check my server permissions.", ephemeral=True)
            return
        except discord.HTTPException:
            logger.exception("Could not fetch event for guild %s", guild.id)
            await ctx.followup.send("Discord could not retrieve the event. Please try again.", ephemeral=True)
            return

        role_ids, buttons = selected_template
        roles = [guild.get_role(role_id) for role_id in role_ids]
        if any(role is None or role.is_default() for role in roles):
            await ctx.followup.send("A role in this template is no longer available. Update the template first.", ephemeral=True)
            return
        if roles and any(not role.mentionable for role in roles):
            bot_member = guild.me
            if bot_member is None or not channel.permissions_for(bot_member).mention_everyone:
                await ctx.followup.send(
                    "I cannot ping a role in this template. Make the role mentionable or grant me "
                    "`Mention @everyone, @here, and All Roles` in the announcement channel.",
                    ephemeral=True,
                )
                return

        location = selected_event.location.value
        if isinstance(location, str):
            invite_channel = next(
                (candidate for _, channels in guild.by_category() for candidate in channels),
                None,
            )
            if invite_channel is None:
                await ctx.followup.send("There is no channel available to create an event invite.", ephemeral=True)
                return
        else:
            invite_channel = guild.get_channel(location.id)
            if invite_channel is None:
                try:
                    invite_channel = await guild.fetch_channel(location.id)
                except discord.NotFound:
                    await ctx.followup.send("The event's channel no longer exists.", ephemeral=True)
                    return
                except discord.Forbidden:
                    await ctx.followup.send("I cannot access the event's channel to create an invite.", ephemeral=True)
                    return
                except discord.HTTPException:
                    logger.exception("Could not fetch event channel %s in guild %s", location.id, guild.id)
                    await ctx.followup.send("Discord could not retrieve the event's channel. Please try again.", ephemeral=True)
                    return
            if not isinstance(invite_channel, discord.abc.GuildChannel) or isinstance(invite_channel, discord.CategoryChannel):
                await ctx.followup.send("The event's channel cannot be used to create an invite.", ephemeral=True)
                return

        try:
            invite = await invite_channel.create_invite(max_age=0, max_uses=0, unique=True)
        except discord.Forbidden:
            await ctx.followup.send(
                "I cannot create an invite in the selected channel. Check my `View Channel` and "
                "`Create Invite` permissions there.", ephemeral=True,
            )
            return
        except discord.HTTPException:
            logger.exception("Could not create event invite in channel %s for guild %s", invite_channel.id, guild.id)
            await ctx.followup.send("Discord could not create the event invite. Please check the bot logs.", ephemeral=True)
            return

        content = f"https://discord.gg/{invite.code}?event={event_id}"
        if roles:
            content += " " + " ".join(role.mention for role in roles)
        view = None
        if buttons:
            view = discord.ui.View(timeout=None)
            for label, url in buttons:
                view.add_item(discord.ui.Button(label=label, url=url))

        try:
            await channel.send(
                content,
                view=view,
                allowed_mentions=discord.AllowedMentions(everyone=False, users=False, roles=roles),
            )
        except discord.Forbidden:
            await ctx.followup.send("I cannot post in the announcement channel. Check my channel permissions.", ephemeral=True)
            return
        except discord.HTTPException:
            logger.exception("Could not post announcement in guild %s channel %s", guild.id, channel.id)
            await ctx.followup.send("Discord rejected the announcement. Please check the bot logs.", ephemeral=True)
            return

        await ctx.followup.send(f"Announcement posted in {channel.mention}.", ephemeral=True)


def setup(bot):
    bot.add_cog(Announce(bot))
