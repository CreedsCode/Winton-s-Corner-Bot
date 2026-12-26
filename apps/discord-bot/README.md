# Winton-s-Corner-Bot

A Discord bot with dynamic voice channels and invite conversion analytics.

## Features

- 📊 Discord invite conversion tracking with PostHog analytics
- 🎤 Dynamic voice channel creation
- 📈 Real-time conversion metrics
- 📣 Scheduled event announcements with reusable templates

## Setup

1. **Clone the repository**
   ```bash
   git clone <repository-url>
   cd Winton-s-Corner-Bot
   ```

2. **Create and activate virtual environment**
   ```bash
   python -m venv venv
   source venv/bin/activate
   ```

3. **Install dependencies**
   ```bash
   pip install -r requirements.txt
   ```

4. **Configure environment variables**
   
   Copy `.env.example` to `.env` and fill in your values:
   ```bash
   cp .env.example .env
   ```

   Required variables:
   - `TOKEN`: Your Discord bot token
   - `BOT_DEV_GUILDS`: Your Discord guild ID(s)
   - `POSTHOG_API_KEY`: Your PostHog API key (optional)
   - `POSTHOG_HOST`: PostHog host URL (default: https://app.posthog.com)
   - `TARGET_INVITE_CODE`: The invite code to track (default: GbjrfMQey2)

5. **Run with Docker (Recommended)**
   ```bash
   docker-compose up -d
   ```

   Or run locally:
   ```bash
   python src/main.py
   ```

## Invite Conversion Tracking

The bot automatically tracks when users join via specific Discord invites and sends conversion events to PostHog.

### How it works:

1. Bot caches all server invites on startup
2. When a user joins, it compares invite usage to detect which invite was used
3. If the invite matches `TARGET_INVITE_CODE`, sends a conversion event to PostHog

Join events are not stored locally.

### PostHog Events

**Event Name:** `discord_invite_conversion`

**Properties:**
- `invite_code`: The Discord invite code used
- `username`: Discord username
- `platform`: "discord"
- `guild_name`: Server name
- `account_age_days`: Age of the Discord account
- `is_bot`: Whether the user is a bot

### Commands

- `/invite @user [duration]` - Temporarily allow a user to view your current voice channel until they join or the duration expires (default 10 minutes, maximum 90)
- `/vcusers` - Show users in your current voice channel
- `/config quickchannel <channel> <category>` - Set the join channel and category for temporary voice channels
- `/config announcements <channel>` - Set the event announcement channel for this server
- `/config announcement-template create <name>` - Create an empty template
- `/config announcement-template role-add <name> <role>` - Add a role to ping
- `/config announcement-template role-remove <name> <role>` - Remove a role, including a deleted role
- `/config announcement-template button-add <name> <label> <url>` - Add a link button
- `/config announcement-template button-remove <name> <label>` - Remove a button by its label
- `/config announcement-template list [name]` - List templates, or show the roles and buttons in one template
- `/config announcement-template delete <name>` - Delete a template
- `/announce <event> [template]` - Post a scheduled or active event using an optional template

The event and template options offer searchable suggestions. `/announce` defaults to members
with **Manage Events**; server administrators can adjust command access. Announcement
configuration requires **Manage Server**.

For example, use `/config announcement-template button-add` with the template name,
label `Event details`, and URL `https://example.com/event`. Templates can include up to
five buttons and ping up to five roles. Adding or removing one leaves the others unchanged.

Announcements use the oldest existing permanent, unlimited-use server invite. Create one
first if none exists. The bot needs **Manage Server** to list invites and permission to send
messages in the announcement channel. Roles must be mentionable, or the bot must have
**Mention @everyone, @here, and All Roles** in that channel.

### Required Bot Permissions

- `Manage Server` (to access invite information)
- `Manage Channels` (to create and delete voice channels)
- `Manage Permissions` in the voice channel (to grant and revoke temporary `/invite` access)
- `View Channels`
- `Send Messages`

## Development

```bash
source venv/bin/activate
```
