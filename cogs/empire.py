import discord
from discord import app_commands
from discord.ext import commands, tasks
import json
import os
from datetime import datetime, timedelta, timezone


def parse_dt(value: str) -> datetime:
    """Parse an ISO timestamp and return a naive UTC datetime."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt

# ══════════════════════════════════════════════════════════════════════════════
#  👑  PCM EMPIRE  —  empire.py
#  Drop into /cogs/. Central hub for the business empire system.
#  Shows full net worth breakdown, leaderboard, daily bonus, empire rank.
# ══════════════════════════════════════════════════════════════════════════════

ECONOMY_FILE    = "economy.json"
PROPERTIES_FILE = "properties.json"
BUSINESSES_FILE = "businesses.json"
GARAGE_FILE     = "garage.json"
PORTFOLIO_FILE  = "portfolios.json"
STOCKS_FILE     = "stocks.json"
SUPERUSER_ID    = 823861966664892417

# ──────────────────────────────────────────────────────────────────────────────
#  EMPIRE RANKS  — based on total net worth
# ──────────────────────────────────────────────────────────────────────────────
RANKS = [
    (0,           "🪨 Broke",           "You owe the streets."),
    (10_000,      "🌱 Hustler",         "You're getting started."),
    (50_000,      "💼 Small Timer",     "Some assets, some clout."),
    (200_000,     "📈 Investor",        "You know what you're doing."),
    (500_000,     "🏙️ Mogul",           "The city knows your name."),
    (1_000_000,   "💎 Millionaire",     "Seven figures. No cap."),
    (5_000_000,   "🏆 Tycoon",         "Empire building in progress."),
    (10_000_000,  "👑 Kingpin",         "You run this."),
    (50_000_000,  "🌍 Oligarch",        "Nations fear your balance."),
    (100_000_000, "🚀 PCM God",         "There is no ceiling left."),
]

DAILY_BASE = 1_000   # base daily bonus for everyone

# ──────────────────────────────────────────────────────────────────────────────
#  FILE HELPERS  (kept local to avoid circular imports)
# ──────────────────────────────────────────────────────────────────────────────
def _jload(path: str, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default

def _jsave(path: str, data):
    with open(path, "w") as f:
        json.dump(data, f, indent=4)

def get_balance(user_id: int) -> int:
    return _jload(ECONOMY_FILE, {}).get(str(user_id), {}).get("balance", 0)

def update_balance(user_id: int, delta: int):
    data = _jload(ECONOMY_FILE, {})
    uid  = str(user_id)
    if uid not in data:
        data[uid] = {"balance": 0}
    data[uid]["balance"] = max(0, data[uid].get("balance", 0) + delta)
    _jsave(ECONOMY_FILE, data)

def save_username(user_id: int, username: str):
    data = _jload(ECONOMY_FILE, {})
    uid  = str(user_id)
    if uid not in data:
        data[uid] = {"balance": 0}
    data[uid]["username"] = username
    _jsave(ECONOMY_FILE, data)

def get_rank(net_worth: int) -> tuple:
    rank = RANKS[0]
    for threshold, title, subtitle in RANKS:
        if net_worth >= threshold:
            rank = (threshold, title, subtitle)
    return rank

def calc_property_value(user_id: int) -> int:
    from cogs.realestate import PROPERTIES, get_user_properties
    props = get_user_properties(user_id)
    return sum(PROPERTIES.get(e["type"], {}).get("price", 0) for e in props)

def calc_business_value(user_id: int) -> int:
    from cogs.businesses import BUSINESSES, get_user_businesses
    bizs = get_user_businesses(user_id)
    return sum(int(BUSINESSES.get(e["type"], {}).get("setup_cost", 0) * 0.5) for e in bizs)

def calc_garage_value(user_id: int) -> int:
    from cogs.garage import ASSETS, get_user_garage
    garage = get_user_garage(user_id)
    return sum(int(ASSETS.get(e.get("asset_key", ""), {}).get("price", 0) *
                   ASSETS.get(e.get("asset_key", ""), {}).get("resale", 0.5))
               for e in garage)

def calc_stock_value(user_id: int) -> int:
    stocks = _jload(STOCKS_FILE, {})
    ports  = _jload(PORTFOLIO_FILE, {})
    port   = ports.get(str(user_id), {})
    return int(sum(stocks.get(sym, {}).get("price", 0) * h["shares"] for sym, h in port.items()))

def calc_net_worth(user_id: int) -> dict:
    cash     = get_balance(user_id)
    stocks   = calc_stock_value(user_id)
    try:
        props    = calc_property_value(user_id)
    except Exception:
        props = 0
    try:
        bizs     = calc_business_value(user_id)
    except Exception:
        bizs = 0
    try:
        garage   = calc_garage_value(user_id)
    except Exception:
        garage = 0
    total = cash + stocks + props + bizs + garage
    return {
        "cash": cash,
        "stocks": stocks,
        "properties": props,
        "businesses": bizs,
        "garage": garage,
        "total": total,
    }

def get_daily_bonus(user_id: int) -> int:
    """Base daily + bonuses from assets (diamond_watch, crown, etc.)"""
    try:
        from cogs.garage import ASSETS, get_user_garage
        garage = get_user_garage(user_id)
        bonus  = 0
        for entry in garage:
            a = ASSETS.get(entry.get("asset_key", ""), {})
            if a.get("perk_type") == "daily_bonus":
                bonus += a.get("perk_value", 0)
        return DAILY_BASE + bonus
    except Exception:
        return DAILY_BASE


# ══════════════════════════════════════════════════════════════════════════════
#  COG
# ══════════════════════════════════════════════════════════════════════════════
class Empire(commands.Cog):
    def __init__(self, client: commands.Bot):
        self.client = client
        self.daily_reset_loop.start()

    def cog_unload(self):
        self.daily_reset_loop.cancel()

    # ─────────────────────────────────────────────
    #  BACKGROUND TASK — daily bonuses via crown/watch
    #  These are credited automatically via /daily,
    #  but the loop also DMs crown holders as a ping.
    # ─────────────────────────────────────────────
    @tasks.loop(hours=24)
    async def daily_reset_loop(self):
        """Clears all daily claim flags so everyone can /daily again."""
        economy = _jload(ECONOMY_FILE, {})
        for uid in economy:
            economy[uid].pop("daily_claimed_at", None)
        _jsave(ECONOMY_FILE, economy)

    @daily_reset_loop.before_loop
    async def before_daily_reset(self):
        await self.client.wait_until_ready()

    # ─────────────────────────────────────────────
    #  ERROR HANDLER
    # ─────────────────────────────────────────────
    async def cog_app_command_error(self, interaction: discord.Interaction, error: app_commands.AppCommandError):
        msg = f"❌ Error: `{error}`"
        if isinstance(error, app_commands.CommandOnCooldown):
            msg = f"⏳ Cooldown! Try again in **{error.retry_after:.0f}s**."
        if interaction.response.is_done():
            await interaction.followup.send(msg, ephemeral=True)
        else:
            await interaction.response.send_message(msg, ephemeral=True)

    # ══════════════════════════════════════════════
    #  /empire  — full net worth overview
    # ══════════════════════════════════════════════
    @app_commands.command(name="empire", description="View your full business empire and net worth breakdown.")
    async def empire_cmd(self, interaction: discord.Interaction, member: discord.Member = None):
        await interaction.response.defer()
        target = member or interaction.user
        nw     = calc_net_worth(target.id)
        total  = nw["total"]
        _, rank_title, rank_sub = get_rank(total)

        # Find next rank
        next_rank = None
        for threshold, title, sub in RANKS:
            if threshold > total:
                next_rank = (threshold, title)
                break

        # Check for crown
        try:
            from cogs.garage import get_user_garage, ASSETS
            garage    = get_user_garage(target.id)
            has_crown = any(e.get("asset_key") == "crown" for e in garage)
        except Exception:
            has_crown = False

        crown_str = " 👑 **CROWN HOLDER**" if has_crown else ""

        embed = discord.Embed(
            title=f"{rank_title}  {target.display_name}'s Empire{crown_str}",
            description=f"*{rank_sub}*",
            color=discord.Color.from_rgb(201, 162, 93),
            timestamp=datetime.utcnow()
        )

        # Net worth bar
        bar_total = max(total, 1)
        def pct_bar(val, label, emoji):
            pct = int(val / bar_total * 10)
            bar = "█" * pct + "░" * (10 - pct)
            return f"{emoji} **{label}**: `{bar}` {val:,} 💎"

        embed.add_field(
            name="💰 Net Worth Breakdown",
            value=(
                f"{pct_bar(nw['cash'],       'Cash',       '💵')}\n"
                f"{pct_bar(nw['stocks'],     'Stocks',     '📈')}\n"
                f"{pct_bar(nw['properties'], 'Real Estate','🏠')}\n"
                f"{pct_bar(nw['businesses'], 'Businesses', '💼')}\n"
                f"{pct_bar(nw['garage'],     'Assets',     '🚗')}"
            ),
            inline=False
        )
        embed.add_field(name="🏦 Total Net Worth", value=f"**{total:,} 💎**",   inline=True)
        embed.add_field(name="🎖️ Empire Rank",      value=rank_title,            inline=True)

        if next_rank:
            needed = next_rank[0] - total
            embed.add_field(
                name="📊 Next Rank",
                value=f"{next_rank[1]} — need **{needed:,} 💎** more",
                inline=True
            )

        embed.set_footer(text="Use /daily to claim your daily bonus · /mybiz /myproperties /mygarage for details")
        await interaction.followup.send(embed=embed)

    # ══════════════════════════════════════════════
    #  /empireleaders  — richest empires
    # ══════════════════════════════════════════════
    @app_commands.command(name="empireleaders", description="Top 10 richest empires by total net worth.")
    async def empireleaders(self, interaction: discord.Interaction):
        await interaction.response.defer()
        economy = _jload(ECONOMY_FILE, {})

        rankings = []
        for uid, data in economy.items():
            if not data.get("username"):
                continue
            nw = calc_net_worth(int(uid))
            rankings.append((uid, data.get("username", f"User {uid[-4:]}"), nw["total"]))

        rankings.sort(key=lambda x: x[2], reverse=True)
        top = rankings[:10]

        medals = ["🥇", "🥈", "🥉"] + ["🏅"] * 7
        lines  = []
        for i, (uid, name, worth) in enumerate(top):
            _, rank_title, _ = get_rank(worth)
            lines.append(f"{medals[i]} **{name}** — {rank_title} — `{worth:,} 💎`")

        embed = discord.Embed(
            title="👑  PCM Empire Leaderboard — Top Net Worth",
            description="\n".join(lines) if lines else "No empires yet. Get to work.",
            color=discord.Color.gold()
        )
        embed.set_footer(text="Net worth = cash + stocks + real estate + businesses + assets")
        await interaction.followup.send(embed=embed)

    # ══════════════════════════════════════════════
    #  /daily  — daily bonus claim
    # ══════════════════════════════════════════════
    @app_commands.command(name="daily_emp", description="Claim your daily 💎 bonus. Resets every 24 hours.")
    @app_commands.checks.cooldown(1, 5, key=lambda i: i.user.id)
    async def daily(self, interaction: discord.Interaction):
        economy = _jload(ECONOMY_FILE, {})
        uid     = str(interaction.user.id)
        data    = economy.get(uid, {"balance": 0})

        last_claim = data.get("daily_claimed_at")
        if last_claim:
            last_dt  = parse_dt(last_claim)
            next_dt  = last_dt + timedelta(hours=24)
            if datetime.utcnow() < next_dt:
                remaining = next_dt - datetime.utcnow()
                h = int(remaining.total_seconds() // 3600)
                m = int((remaining.total_seconds() % 3600) // 60)
                return await interaction.response.send_message(
                    f"⏳ Already claimed today! Come back in **{h}h {m}m**.", ephemeral=True)

        bonus = get_daily_bonus(interaction.user.id)

        # Streak tracking
        streak = data.get("daily_streak", 0)
        if last_claim:
            hours_since = (datetime.utcnow() - parse_dt(last_claim)).total_seconds() / 3600
            streak = streak + 1 if hours_since < 48 else 1
        else:
            streak = 1

        streak_bonus = min(streak * 100, 2_000)  # +100 per day, max 2k
        total_bonus  = bonus + streak_bonus

        data["balance"]          = data.get("balance", 0) + total_bonus
        data["daily_claimed_at"] = datetime.utcnow().isoformat()
        data["daily_streak"]     = streak
        data["username"]         = interaction.user.display_name
        economy[uid]             = data
        _jsave(ECONOMY_FILE, economy)

        embed = discord.Embed(
            title="🎁  Daily Bonus Claimed!",
            color=discord.Color.gold()
        )
        embed.add_field(name="💎 Base Daily",    value=f"+{bonus:,} 💎",         inline=True)
        embed.add_field(name="🔥 Streak Bonus",  value=f"+{streak_bonus:,} 💎",  inline=True)
        embed.add_field(name="🎯 Total Claimed", value=f"+{total_bonus:,} 💎",   inline=True)
        embed.add_field(name="🔥 Current Streak",value=f"{streak} day{'s' if streak != 1 else ''}", inline=True)
        embed.add_field(name="💼 New Balance",   value=f"{data['balance']:,} 💎", inline=True)
        embed.set_footer(text="Come back tomorrow for more! Streak gives +100 💎/day (max +2,000).")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /networth  — quick net worth check
    # ══════════════════════════════════════════════
    @app_commands.command(name="networth", description="Quick net worth check for yourself or another member.")
    async def networth(self, interaction: discord.Interaction, member: discord.Member = None):
        await interaction.response.defer()
        target = member or interaction.user
        nw     = calc_net_worth(target.id)
        _, rank_title, _ = get_rank(nw["total"])

        embed = discord.Embed(
            title=f"💎  {target.display_name}'s Net Worth",
            color=discord.Color.from_rgb(201, 162, 93)
        )
        embed.add_field(name="💵 Cash",         value=f"{nw['cash']:,} 💎",        inline=True)
        embed.add_field(name="📈 Stocks",        value=f"{nw['stocks']:,} 💎",       inline=True)
        embed.add_field(name="🏠 Real Estate",   value=f"{nw['properties']:,} 💎",   inline=True)
        embed.add_field(name="💼 Businesses",    value=f"{nw['businesses']:,} 💎",   inline=True)
        embed.add_field(name="🚗 Assets",        value=f"{nw['garage']:,} 💎",       inline=True)
        embed.add_field(name="🏦 TOTAL",         value=f"**{nw['total']:,} 💎**",    inline=True)
        embed.add_field(name="🎖️ Empire Rank",   value=rank_title,                   inline=False)
        embed.set_footer(text="Use /empire for a detailed breakdown with progress bars.")
        await interaction.followup.send(embed=embed)

    # ══════════════════════════════════════════════
    #  /givemoney  — admin: give money to a user
    # ══════════════════════════════════════════════
    @app_commands.command(name="givemoney", description="[Admin] Give 💎 to a server member.")
    @app_commands.describe(member="Who to give money to", amount="Amount of 💎 to give")
    async def givemoney(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        if interaction.user.id != SUPERUSER_ID and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        if amount <= 0:
            return await interaction.response.send_message("❌ Amount must be positive.", ephemeral=True)

        update_balance(member.id, amount)
        save_username(member.id, member.display_name)
        new_bal = get_balance(member.id)

        embed = discord.Embed(
            title="💰  Money Given",
            description=f"Gave **{amount:,} 💎** to {member.mention}.",
            color=discord.Color.green()
        )
        embed.add_field(name="💎 Their New Balance", value=f"{new_bal:,} 💎", inline=True)
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /resetempire  — admin: wipe a user's everything
    # ══════════════════════════════════════════════
    @app_commands.command(name="resetempire", description="[Admin] Wipe a user's entire empire.")
    @app_commands.describe(member="Member to reset")
    async def resetempire(self, interaction: discord.Interaction, member: discord.Member):
        if interaction.user.id != SUPERUSER_ID and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)

        uid = str(member.id)
        for path, default in [
            (ECONOMY_FILE, {}),
            (PROPERTIES_FILE, {}),
            (BUSINESSES_FILE, {}),
            (GARAGE_FILE, {}),
            (PORTFOLIO_FILE, {}),
        ]:
            data = _jload(path, default)
            data.pop(uid, None)
            _jsave(path, data)

        await interaction.response.send_message(
            f"🗑️ {member.mention}'s empire has been wiped.", ephemeral=True)


# ══════════════════════════════════════════════════════════════════════════════
#  SETUP
# ══════════════════════════════════════════════════════════════════════════════
async def setup(client):
    await client.add_cog(Empire(client))
