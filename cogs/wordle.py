import discord
from discord import app_commands
from discord.ext import commands, tasks
import aiohttp
import json
import os
from datetime import date, datetime

WORDLE_CACHE_FILE = "wordle_cache.json"
SUPERUSER_ID = 823861966664892417


class WordleCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.cache: dict = self._load_cache()
        self.daily_update.start()

    def cog_unload(self):
        self.daily_update.cancel()

    def _load_cache(self) -> dict:
        if os.path.exists(WORDLE_CACHE_FILE):
            try:
                with open(WORDLE_CACHE_FILE, "r") as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def _save_cache(self, data: dict):
        with open(WORDLE_CACHE_FILE, "w") as f:
            json.dump(data, f, indent=2)

    async def _fetch_for_date(self, target_date: str) -> dict | None:
        url = f"https://www.nytimes.com/svc/wordle/v2/{target_date}.json"
        headers = {"User-Agent": "Mozilla/5.0 (compatible; Discord Bot)"}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(
                    url, headers=headers, timeout=aiohttp.ClientTimeout(total=10)
                ) as resp:
                    if resp.status == 200:
                        data = await resp.json(content_type=None)
                        solution = data.get("solution", "").upper()
                        puzzle_num = data.get("days_since_launch", 0) + 1
                        editor = data.get("editor", "")
                        if solution:
                            return {
                                "date": target_date,
                                "word": solution,
                                "number": puzzle_num,
                                "editor": editor,
                            }
                    elif resp.status == 404:
                        return {"error": "not_found"}
        except Exception as e:
            print(f"[Wordle] Fetch error for {target_date}: {e}")
        return None

    @tasks.loop(hours=1)
    async def daily_update(self):
        today = date.today().isoformat()
        if self.cache.get("date") != today:
            result = await self._fetch_for_date(today)
            if result and "error" not in result:
                self.cache = result
                self._save_cache(result)
                print(
                    f"[Wordle] Updated: #{result['number']} — {result['word']} ({today})"
                )

    @daily_update.before_loop
    async def before_daily_update(self):
        await self.bot.wait_until_ready()

    def _build_embed(
        self, entry: dict, label: str = "Answer (spoiler)"
    ) -> discord.Embed:
        embed = discord.Embed(
            title=f"🟩 Wordle #{entry['number']}",
            description="Click the spoiler tag to reveal the answer.",
            color=0x6AAA64,
        )
        embed.add_field(name=label, value=f"||  **{entry['word']}**  ||", inline=False)
        embed.add_field(name="📅 Date", value=entry["date"], inline=True)
        embed.add_field(name="🧩 Puzzle #", value=str(entry["number"]), inline=True)
        if entry.get("editor"):
            embed.add_field(name="✏️ Editor", value=entry["editor"], inline=True)
        embed.set_footer(text="⚠️ Don't peek if you haven't played yet!")
        return embed

    # ── /wordle_ans — admin only ──────────────────────────────────────────────

    @app_commands.command(
        name="wordle_admin_con",
        description="[Admin] Reveal today's Wordle answer and puzzle number.",
    )
    @app_commands.default_permissions(administrator=True)
    async def wordle_ans(self, interaction: discord.Interaction):
        if interaction.user.id != SUPERUSER_ID and not (
            interaction.guild and interaction.user.guild_permissions.administrator
        ):
            await interaction.response.send_message(
                "🚫 This command is for admins only.", ephemeral=True
            )
            return

        today = date.today().isoformat()
        is_deferred = False

        if self.cache.get("date") != today:
            await interaction.response.defer(thinking=True)
            is_deferred = True
            result = await self._fetch_for_date(today)
            if result and "error" not in result:
                self.cache = result
                self._save_cache(result)

        if self.cache.get("date") == today:
            embed = self._build_embed(self.cache)
            if is_deferred:
                await interaction.followup.send(embed=embed)
            else:
                await interaction.response.send_message(embed=embed)
        else:
            msg = "❌ Couldn't fetch today's Wordle answer from NYT. Try again in a moment!"
            if is_deferred:
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)

    # ── /wordle_search — available to everyone ────────────────────────────────

    @app_commands.command(
        name="wordle_search",
        description="Look up a Wordle answer by date (YYYY-MM-DD) or puzzle number (e.g. 1833).",
    )
    @app_commands.describe(query="A date like 2024-03-15, or a puzzle number like 1833")
    async def wordle_search(self, interaction: discord.Interaction, query: str):
        wordle_launch = date(2021, 6, 19)
        today = date.today()
        query = query.strip()

        # Try puzzle number first
        parsed: date | None = None
        if query.isdigit():
            puzzle_num = int(query)
            if puzzle_num < 1:
                await interaction.response.send_message(
                    "❌ Puzzle number must be 1 or higher.", ephemeral=True
                )
                return
            from datetime import timedelta

            parsed = wordle_launch + timedelta(days=puzzle_num - 1)
        else:
            # Try YYYY-MM-DD
            try:
                parsed = datetime.strptime(query, "%Y-%m-%d").date()
            except ValueError:
                await interaction.response.send_message(
                    "❌ Couldn't understand that. Use a date like **2024-03-15** or a puzzle number like **1833**.",
                    ephemeral=True,
                )
                return

        if parsed < wordle_launch:
            await interaction.response.send_message(
                f"❌ Wordle didn't exist before **{wordle_launch}**. Pick a later date or higher number!",
                ephemeral=True,
            )
            return

        if parsed >= today:
            await interaction.response.send_message(
                "❌ Can't look up today's or future Wordle answers (nice try dumbfucks 😏).",
                ephemeral=True,
            )
            return

        await interaction.response.defer(thinking=True)
        result = await self._fetch_for_date(parsed.isoformat())

        if result is None:
            await interaction.followup.send(
                "❌ Couldn't reach the NYT Wordle API. Try again in a moment!",
                ephemeral=True,
            )
        elif result.get("error") == "not_found":
            await interaction.followup.send(
                f"❌ No Wordle data found for **{parsed.isoformat()}**. NYT may not have data that far back.",
                ephemeral=True,
            )
        else:
            embed = self._build_embed(result, label="Answer (spoiler)")
            await interaction.followup.send(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(WordleCog(bot))
