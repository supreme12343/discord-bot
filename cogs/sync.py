import discord
from discord import app_commands
from discord.ext import commands

class Sync(commands.Cog):
    def __init__(self, client):
        self.client = client

    @app_commands.command(name="sync67", description="[Admin] Sync bot commands with Discord immediately")
    @app_commands.describe(scope="Choose how to sync commands")
    @app_commands.choices(scope=[
        app_commands.Choice(name="This Server (Instant)", value="guild"),
        app_commands.Choice(name="Global (Slow - up to 1 hour)", value="global"),
        app_commands.Choice(name="Clear This Server (Removes duplicates)", value="clear")
    ])
    @app_commands.checks.has_permissions(administrator=True)
    async def sync(self, interaction: discord.Interaction, scope: str):
        await interaction.response.defer(ephemeral=True)

        try:
            if scope == "guild":
                # This copies all global commands to the current guild for instant availability
                self.client.tree.copy_global_to(guild=interaction.guild)
                synced = await self.client.tree.sync(guild=interaction.guild)
                await interaction.followup.send(f"✅ **Instantly Synced** {len(synced)} commands to this server!")

            elif scope == "global":
                # Standard sync. Takes time to propagate to all servers.
                synced = await self.client.tree.sync()
                await interaction.followup.send(f"🌎 **Globally Synced** {len(synced)} commands. (Note: It may take up to an hour for these to appear in other servers).")

            elif scope == "clear":
                # Removes guild-specific commands (useful if you have double commands appearing)
                self.client.tree.clear_commands(guild=interaction.guild)
                await self.client.tree.sync(guild=interaction.guild)
                await interaction.followup.send("🧹 **Cleared** local guild commands. Global commands will remain.")

        except Exception as e:
            await interaction.followup.send(f"❌ **Sync Failed:** {e}")

async def setup(client):
    await client.add_cog(Sync(client))