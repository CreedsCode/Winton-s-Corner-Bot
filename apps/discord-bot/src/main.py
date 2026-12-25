import os

import discord
from dotenv import load_dotenv
from integrations import posthog_tracker
from stores import db

load_dotenv()

db.init_db()

posthog_tracker.init()

bot = discord.Bot(debug_guilds=os.getenv('BOT_DEV_GUILDS', '1425571463192121354').split(';'))

EXTENSIONS = [
    "commands.config",
    "commands.vcusers",
    "commands.invite",
    "commands.announce",
    "cogs.invite_tracking",
    "cogs.quick_channels",
]

for extension in EXTENSIONS:
    bot.load_extensions(extension)


if __name__ == '__main__':
    try:
        bot.run(os.getenv('TOKEN'))
    finally:
        posthog_tracker.shutdown()
