import discord
from discord import app_commands
from discord.ext import commands

class Utility(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    @app_commands.command(name="serverstats", description="Get server statistics")
    async def serverstats(self, interaction: discord.Interaction):
        guild = interaction.guild
        if not guild:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return

        embed = discord.Embed(title=f"Stats for {guild.name}", color=0x2b2d31)
        embed.add_field(name="Total Members", value=str(guild.member_count), inline=True)
        embed.add_field(name="Roles", value=str(len(guild.roles)), inline=True)
        embed.add_field(name="Created At", value=guild.created_at.strftime("%Y-%m-%d"), inline=True)
        
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="purge", description="Delete a number of messages")
    @app_commands.checks.has_permissions(manage_messages=True)
    @app_commands.describe(limit="Number of messages to delete")
    async def purge(self, interaction: discord.Interaction, limit: int):
        if limit < 1 or limit > 100:
            await interaction.response.send_message("Limit must be between 1 and 100.", ephemeral=True)
            return
        
        deleted = await interaction.channel.purge(limit=limit)
        await interaction.response.send_message(f"Deleted {len(deleted)} messages.", ephemeral=True, delete_after=5)

async def setup(bot):
    await bot.add_cog(Utility(bot))
