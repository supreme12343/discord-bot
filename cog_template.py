"""
cogs/_template.py — Reference template for new cogs in this project.

Not loaded automatically (filename starts with _, and load_extensions()
in main.py only picks up files ending in .py — rename this before use,
without the leading underscore, e.g. cogs/trivia.py).

Copy this structure when creating a new feature so every cog in the repo
stays consistent: a Cog class, JSON-file-backed state via load_json/
save_json helpers, slash commands via app_commands, admin-gated commands
via default_permissions, and the required `setup()` at the bottom.
"""

import os
import json
import discord
from discord import app_commands
from discord.ext import commands

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_FILE = os.path.join(ROOT, "your_feature.json")


def load_json(filename: str) -> dict:
    if not os.path.exists(filename):
        return {}
    try:
        with open(filename) as f:
            return json.load(f)
    except json.JSONDecodeError:
        return {}


def save_json(filename: str, data: dict) -> None:
    with open(filename, "w") as f:
        json.dump(data, f, indent=4)


class YourFeature(commands.Cog):
    """One-line description of what this cog does."""

    def __init__(self, client: commands.Bot):
        self.client = client

    @app_commands.command(name="example", description="Example command — replace me.")
    async def example(self, interaction: discord.Interaction):
        data = load_json(DATA_FILE)
        uid = str(interaction.user.id)
        count = data.get(uid, {}).get("count", 0) + 1
        data.setdefault(uid, {})["count"] = count
        save_json(DATA_FILE, data)

        embed = discord.Embed(
            title="Example",
            description=f"You've run this **{count}** time(s).",
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="example_admin", description="[Admin] Example admin-only command.")
    @app_commands.default_permissions(administrator=True)
    async def example_admin(self, interaction: discord.Interaction, user: discord.Member, value: int):
        data = load_json(DATA_FILE)
        data.setdefault(str(user.id), {})["count"] = value
        save_json(DATA_FILE, data)
        await interaction.response.send_message(
            f"✅ Set {user.name}'s count to **{value}**.", ephemeral=True
        )


async def setup(client: commands.Bot):
    await client.add_cog(YourFeature(client))
