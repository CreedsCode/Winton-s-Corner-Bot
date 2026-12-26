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


class Announce(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @commands.slash_command(name="announce", description="Announce a scheduled server event")
    @discord.default_permissions(manage_events=True)
    @discord.guild_only()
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
            invites = await guild.invites()
        except discord.NotFound:
            await ctx.followup.send("That event no longer exists in this server.", ephemeral=True)
            return
        except discord.Forbidden:
            await ctx.followup.send("I cannot read this server's events or invites. Check my server permissions.", ephemeral=True)
            return
        except discord.HTTPException:
            logger.exception("Could not fetch event or invites for guild %s", guild.id)
            await ctx.followup.send("Discord could not retrieve the event or invites. Please try again.", ephemeral=True)
            return

        permanent_invites = [
            invite for invite in invites
            if invite.max_age == 0 and invite.max_uses == 0 and not invite.temporary
            and not invite.revoked and invite.created_at is not None
        ]
        if not permanent_invites:
            await ctx.followup.send("This server has no permanent, unlimited-use invite. Create one first.", ephemeral=True)
            return
        invite = min(permanent_invites, key=lambda item: (item.created_at, item.code))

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
