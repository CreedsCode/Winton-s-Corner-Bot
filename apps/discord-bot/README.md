# Winton-s-Corner-Bot

A Discord bot with dynamic voice channels and invite conversion analytics.

## Features

- 📊 Discord invite conversion tracking with PostHog analytics
- 🎤 Dynamic voice channel creation
- 📈 Real-time conversion metrics
- 📣 Scheduled event announcements with reusable templates

Quick channels inherit their category's permissions, then give their creator **View Channel**,
**Read Message History**, **Move Members**, and **Manage Channels**. The category must deny `@everyone`
**View Channel** and give the bot **View Channel**, **Manage Channels**, and **Manage
Permissions**. **Connect** remains governed by inherited permissions. If the category is
misconfigured or channel setup fails, the bot logs an error and does not move the creator.
New quick channels are public by default. Each user can change their own default per server
with the visibility dropdown in `/setup`; this affects future
channels only. Public channels allow `@everyone` **View Channel** and **Read Message History**.
Private and regulars channels include their selected visibility in their name.
Regulars channels deny **View Channel** to `@everyone` and allow the configured regulars
role **View Channel** and **Read Message History**. If the role is unset or deleted, they are
created as private channels and the bot logs a warning. Users with Administrator or an
explicit allow may still be able to see restricted channels.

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
- `/config regulars [role]` - Set the regulars role, or clear it by omitting the role
- `/setup` - Configure your member settings, including quick channel visibility
- `/config announcements <channel>` - Set a text or Announcement channel for this server
- `/template create <name>` - Create an empty template
- `/template role add <name> <role>` - Add a role to ping
- `/template role remove <name> <role>` - Remove a role, including a deleted role
- `/template button add <name> <label> <url>` - Add a link button
- `/template button remove <name> <label>` - Remove a button by its label
- `/template list [name]` - List templates, or show the roles and buttons in one template
- `/template delete <name>` - Delete a template
- `/announce <event> [template]` - Post a scheduled or active event using an optional template

The event and template options offer searchable suggestions. `/announce` defaults to members
with **Manage Events**, while `/template` and `/config` default to members with **Manage Server**.
Server administrators can adjust command access; template management also requires
**Manage Server**.

For example, use `/template button add` with the template name,
label `Event details`, and URL `https://example.com/event`. Templates can include up to
five buttons and ping up to five roles. Adding or removing one leaves the others unchanged.

Each announcement creates a new permanent, unlimited-use invite in the event's channel, or in
the first channel in Discord's channel list for an external event. The bot needs **View Channel**
and **Create Invite** in that channel, and permission to send messages in the announcement
channel. Roles must be mentionable, or the bot must have
**Mention @everyone, @here, and All Roles** in that channel.

### Required Bot Permissions

- `Manage Server` (to access invite information)
- `Create Invite` in the event's channel (or the first channel for an external event)
- `Manage Channels` (to create and delete voice channels)
- `Manage Permissions` in the voice channel (to grant and revoke temporary `/invite` access)
- `View Channels`
- `Send Messages`

## Development

```bash
source venv/bin/activate
```
