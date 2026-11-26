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
#  🏠  PCM REAL ESTATE  —  realestate.py
#  Drop into /cogs/. Passive income properties. Collect every few hours.
# ══════════════════════════════════════════════════════════════════════════════

PROPERTIES_FILE = "properties.json"
ECONOMY_FILE    = "economy.json"
SUPERUSER_ID    = 823861966664892417

# ──────────────────────────────────────────────────────────────────────────────
#  PROPERTY CATALOGUE
#  Each tier is a separate purchasable entry. Higher tier = more income,
#  higher cost, longer cooldown.
#  income_per_hour: 💎 earned per hour
#  collect_hours:   how long before you can collect again
#  upkeep:          cost deducted on each collection (maintenance)
# ──────────────────────────────────────────────────────────────────────────────
PROPERTIES = {
    # ── RESIDENTIAL ──
    "shack": {
        "name": "Rundown Shack",
        "emoji": "🛖",
        "tier": 1,
        "category": "Residential",
        "desc": "Barely standing but it earns.",
        "price": 5_000,
        "income_per_hour": 120,
        "collect_hours": 4,
        "upkeep": 50,
        "upgrade_to": "apartment",
    },
    "apartment": {
        "name": "City Apartment",
        "emoji": "🏢",
        "tier": 2,
        "category": "Residential",
        "desc": "Solid rental income. Mid vibes.",
        "price": 25_000,
        "income_per_hour": 500,
        "collect_hours": 6,
        "upkeep": 200,
        "upgrade_to": "mansion",
    },
    "mansion": {
        "name": "Suburban Mansion",
        "emoji": "🏡",
        "tier": 3,
        "category": "Residential",
        "desc": "The neighbours are jealous.",
        "price": 120_000,
        "income_per_hour": 2_000,
        "collect_hours": 8,
        "upkeep": 800,
        "upgrade_to": "penthouse",
    },
    "penthouse": {
        "name": "Luxury Penthouse",
        "emoji": "🌆",
        "tier": 4,
        "category": "Residential",
        "desc": "Top floor. Views unmatched. Ego inflated.",
        "price": 500_000,
        "income_per_hour": 7_500,
        "collect_hours": 12,
        "upkeep": 3_000,
        "upgrade_to": None,
    },

    # ── COMMERCIAL ──
    "kiosk": {
        "name": "Street Kiosk",
        "emoji": "🏪",
        "tier": 1,
        "category": "Commercial",
        "desc": "Sells snacks. Surprisingly profitable.",
        "price": 8_000,
        "income_per_hour": 200,
        "collect_hours": 4,
        "upkeep": 80,
        "upgrade_to": "shopfront",
    },
    "shopfront": {
        "name": "Retail Shopfront",
        "emoji": "🏬",
        "tier": 2,
        "category": "Commercial",
        "desc": "Prime location. High foot traffic.",
        "price": 50_000,
        "income_per_hour": 900,
        "collect_hours": 6,
        "upkeep": 350,
        "upgrade_to": "office_tower",
    },
    "office_tower": {
        "name": "Office Tower",
        "emoji": "🏙️",
        "tier": 3,
        "category": "Commercial",
        "desc": "Corporate tenants pay on time. Usually.",
        "price": 300_000,
        "income_per_hour": 4_500,
        "collect_hours": 10,
        "upkeep": 1_800,
        "upgrade_to": None,
    },

    # ── INDUSTRIAL ──
    "warehouse": {
        "name": "Storage Warehouse",
        "emoji": "🏭",
        "tier": 1,
        "category": "Industrial",
        "desc": "Rent it out. Don't ask what they store.",
        "price": 15_000,
        "income_per_hour": 350,
        "collect_hours": 6,
        "upkeep": 150,
        "upgrade_to": "factory",
    },
    "factory": {
        "name": "Production Factory",
        "emoji": "⚙️",
        "tier": 2,
        "category": "Industrial",
        "desc": "Automated. Profitable. Loud.",
        "price": 180_000,
        "income_per_hour": 3_500,
        "collect_hours": 12,
        "upkeep": 1_400,
        "upgrade_to": None,
    },

    # ── LUXURY ──
    "island": {
        "name": "Private Island",
        "emoji": "🏝️",
        "tier": 5,
        "category": "Luxury",
        "desc": "The flex is the point.",
        "price": 2_000_000,
        "income_per_hour": 25_000,
        "collect_hours": 24,
        "upkeep": 10_000,
        "upgrade_to": None,
    },
}

# ──────────────────────────────────────────────────────────────────────────────
#  FILE HELPERS
# ──────────────────────────────────────────────────────────────────────────────
def load_properties() -> dict:
    if not os.path.exists(PROPERTIES_FILE):
        return {}
    try:
        with open(PROPERTIES_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_properties(data: dict):
    with open(PROPERTIES_FILE, "w") as f:
        json.dump(data, f, indent=4)

def load_economy() -> dict:
    if not os.path.exists(ECONOMY_FILE):
        return {}
    try:
        with open(ECONOMY_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_economy(data: dict):
    with open(ECONOMY_FILE, "w") as f:
        json.dump(data, f, indent=4)

def get_balance(user_id: int) -> int:
    return load_economy().get(str(user_id), {}).get("balance", 0)

def update_balance(user_id: int, delta: int):
    data = load_economy()
    uid  = str(user_id)
    if uid not in data:
        data[uid] = {"balance": 0}
    data[uid]["balance"] = data[uid].get("balance", 0) + delta
    save_economy(data)

def save_username(user_id: int, username: str):
    data = load_economy()
    uid  = str(user_id)
    if uid not in data:
        data[uid] = {"balance": 0}
    data[uid]["username"] = username
    save_economy(data)

def get_user_properties(user_id: int) -> list:
    return load_properties().get(str(user_id), [])

def save_user_properties(user_id: int, props: list):
    data = load_properties()
    data[str(user_id)] = props
    save_properties(data)

def calc_pending(prop_entry: dict) -> int:
    """How much 💎 has accumulated since last collection."""
    p_def        = PROPERTIES[prop_entry["type"]]
    last         = parse_dt(prop_entry["last_collected"])
    hours_passed = (datetime.utcnow() - last).total_seconds() / 3600
    cap_hours    = p_def["collect_hours"]  # income caps at this many hours
    capped       = min(hours_passed, cap_hours)
    gross        = int(capped * p_def["income_per_hour"])
    upkeep       = int(capped * (p_def["upkeep"] / p_def["collect_hours"]))
    return max(0, gross - upkeep)

def fmt_dur(hours: float) -> str:
    h = int(hours)
    m = int((hours - h) * 60)
    if h == 0:
        return f"{m}m"
    return f"{h}h {m}m" if m else f"{h}h"


# ══════════════════════════════════════════════════════════════════════════════
#  COG
# ══════════════════════════════════════════════════════════════════════════════
class RealEstate(commands.Cog):
    def __init__(self, client: commands.Bot):
        self.client = client
        self.income_loop.start()

    def cog_unload(self):
        self.income_loop.cancel()

    # ─────────────────────────────────────────────
    #  BACKGROUND TASK — auto-collect when cap hit
    #  (optional safety net; players still /collect manually)
    # ─────────────────────────────────────────────
    @tasks.loop(minutes=30)
    async def income_loop(self):
        """Nothing auto-pays — income just accumulates until /recollect."""
        pass  # income is pull-based; this loop is a hook for future push events

    @income_loop.before_loop
    async def before_income_loop(self):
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
    #  /properties  — browse the catalogue
    # ══════════════════════════════════════════════
    @app_commands.command(name="properties", description="Browse all available properties to buy.")
    async def properties_cmd(self, interaction: discord.Interaction):
        bal = get_balance(interaction.user.id)
        owned_types = {p["type"] for p in get_user_properties(interaction.user.id)}

        categories = {}
        for key, p in PROPERTIES.items():
            cat = p["category"]
            if cat not in categories:
                categories[cat] = []
            categories[cat].append((key, p))

        embed = discord.Embed(
            title="🏠  PCM Real Estate Catalogue",
            description=f"Your balance: **{bal:,} 💎**\nBuy with `/buyproperty <name>`",
            color=discord.Color.from_rgb(201, 162, 93)
        )

        for cat, items in categories.items():
            lines = []
            for key, p in items:
                owned = "✅ " if key in owned_types else ""
                can_afford = "💸" if bal >= p["price"] else "🔒"
                lines.append(
                    f"{owned}{p['emoji']} **{p['name']}** (`{key}`) {can_afford}\n"
                    f"  Price: `{p['price']:,} 💎` · Income: `{p['income_per_hour']:,}/hr` · "
                    f"Collect every: `{p['collect_hours']}h`\n"
                    f"  *{p['desc']}*"
                )
            embed.add_field(name=f"━━ {cat} ━━", value="\n".join(lines), inline=False)

        embed.set_footer(text="✅ = already owned  🔒 = can't afford yet  💸 = you can afford")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /buyproperty
    # ══════════════════════════════════════════════
    @app_commands.command(name="buyproperty", description="Buy a property from the catalogue.")
    @app_commands.describe(property_key="Property name e.g. shack, apartment, mansion")
    @app_commands.checks.cooldown(1, 5, key=lambda i: i.user.id)
    async def buyproperty(self, interaction: discord.Interaction, property_key: str):
        key = property_key.lower().strip()
        if key not in PROPERTIES:
            valid = ", ".join(f"`{k}`" for k in PROPERTIES)
            return await interaction.response.send_message(
                f"❌ Unknown property `{key}`.\nValid options: {valid}", ephemeral=True)

        p   = PROPERTIES[key]
        bal = get_balance(interaction.user.id)
        if bal < p["price"]:
            return await interaction.response.send_message(
                f"❌ You need **{p['price']:,} 💎** but only have **{bal:,} 💎**.", ephemeral=True)

        props = get_user_properties(interaction.user.id)
        owned_types = {prop["type"] for prop in props}
        if key in owned_types:
            return await interaction.response.send_message(
                f"❌ You already own a **{p['name']}**. Sell it first with `/sellproperty {key}`.", ephemeral=True)

        # Purchase
        update_balance(interaction.user.id, -p["price"])
        save_username(interaction.user.id, interaction.user.display_name)
        props.append({
            "type": key,
            "purchased_at": datetime.utcnow().isoformat(),
            "last_collected": datetime.utcnow().isoformat(),
        })
        save_user_properties(interaction.user.id, props)

        new_bal = get_balance(interaction.user.id)
        embed = discord.Embed(
            title=f"🏠  Property Purchased!",
            description=f"You now own **{p['emoji']} {p['name']}**!",
            color=discord.Color.green()
        )
        embed.add_field(name="💸 Cost",           value=f"{p['price']:,} 💎",          inline=True)
        embed.add_field(name="💎 Balance Left",   value=f"{new_bal:,} 💎",             inline=True)
        embed.add_field(name="📈 Income Rate",    value=f"{p['income_per_hour']:,}/hr", inline=True)
        embed.add_field(name="⏰ Collect Every",  value=f"{p['collect_hours']}h",       inline=True)
        embed.add_field(name="🔧 Upkeep/Collect", value=f"{p['upkeep']:,} 💎",          inline=True)
        embed.set_footer(text=f"Use /collectrent to claim your income.")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /myproperties
    # ══════════════════════════════════════════════
    @app_commands.command(name="myproperties", description="View your property portfolio and pending income.")
    async def myproperties(self, interaction: discord.Interaction, member: discord.Member = None):
        target = member or interaction.user
        props  = get_user_properties(target.id)

        if not props:
            return await interaction.response.send_message(
                embed=discord.Embed(
                    description=f"🏚️ {target.display_name} owns no properties. Use `/buyproperty` to invest.",
                    color=discord.Color.greyple()
                )
            )

        total_pending   = 0
        total_per_hour  = 0
        total_value     = 0
        lines           = []

        for entry in props:
            key     = entry["type"]
            p       = PROPERTIES.get(key)
            if not p:
                continue
            pending  = calc_pending(entry)
            last     = parse_dt(entry["last_collected"])
            hours_left = max(0, p["collect_hours"] - (datetime.utcnow() - last).total_seconds() / 3600)
            ready    = hours_left <= 0
            total_pending  += pending
            total_per_hour += p["income_per_hour"]
            total_value    += p["price"]

            status = "🟢 **READY**" if ready else f"⏳ `{fmt_dur(hours_left)}` left"
            lines.append(
                f"{p['emoji']} **{p['name']}** — {status}\n"
                f"  Pending: `{pending:,} 💎` · Rate: `{p['income_per_hour']:,}/hr`"
            )

        embed = discord.Embed(
            title=f"🏠  {target.display_name}'s Property Empire",
            description="\n".join(lines),
            color=discord.Color.from_rgb(201, 162, 93)
        )
        embed.add_field(name="💰 Total Pending",   value=f"{total_pending:,} 💎",   inline=True)
        embed.add_field(name="📈 Total Rate",       value=f"{total_per_hour:,}/hr",  inline=True)
        embed.add_field(name="🏦 Portfolio Value",  value=f"{total_value:,} 💎",    inline=True)
        embed.set_footer(text="Use /collectrent to claim all pending income at once.")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /collectrent
    # ══════════════════════════════════════════════
    @app_commands.command(name="collectrent", description="Collect pending income from all your properties.")
    @app_commands.checks.cooldown(1, 10, key=lambda i: i.user.id)
    async def collectrent(self, interaction: discord.Interaction):
        props = get_user_properties(interaction.user.id)
        if not props:
            return await interaction.response.send_message(
                "❌ You don't own any properties.", ephemeral=True)

        total_earned = 0
        lines        = []
        any_ready    = False

        for entry in props:
            key = entry["type"]
            p   = PROPERTIES.get(key)
            if not p:
                continue
            last       = parse_dt(entry["last_collected"])
            hours_left = max(0, p["collect_hours"] - (datetime.utcnow() - last).total_seconds() / 3600)
            if hours_left > 0:
                lines.append(f"{p['emoji']} **{p['name']}** — ⏳ {fmt_dur(hours_left)} remaining")
                continue

            earned = calc_pending(entry)
            entry["last_collected"] = datetime.utcnow().isoformat()
            total_earned += earned
            any_ready = True
            lines.append(f"{p['emoji']} **{p['name']}** — collected `+{earned:,} 💎`")

        if not any_ready:
            return await interaction.response.send_message(
                embed=discord.Embed(
                    description="⏳ None of your properties are ready to collect yet.\n" + "\n".join(lines),
                    color=discord.Color.greyple()
                ), ephemeral=True)

        save_user_properties(interaction.user.id, props)
        update_balance(interaction.user.id, total_earned)
        save_username(interaction.user.id, interaction.user.display_name)
        new_bal = get_balance(interaction.user.id)

        embed = discord.Embed(
            title="💰  Rent Collected!",
            description="\n".join(lines),
            color=discord.Color.green()
        )
        embed.add_field(name="💎 Total Earned",  value=f"+{total_earned:,} 💎", inline=True)
        embed.add_field(name="💼 New Balance",   value=f"{new_bal:,} 💎",       inline=True)
        embed.set_footer(text="Income keeps accumulating — collect again when ready.")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /sellproperty
    # ══════════════════════════════════════════════
    @app_commands.command(name="sellproperty", description="Sell a property (get 60% of purchase price back).")
    @app_commands.describe(property_key="Property key e.g. shack, mansion")
    @app_commands.checks.cooldown(1, 5, key=lambda i: i.user.id)
    async def sellproperty(self, interaction: discord.Interaction, property_key: str):
        key   = property_key.lower().strip()
        props = get_user_properties(interaction.user.id)
        match = next((e for e in props if e["type"] == key), None)

        if not match:
            return await interaction.response.send_message(
                f"❌ You don't own a **{key}**. Check `/myproperties`.", ephemeral=True)

        p        = PROPERTIES[key]
        sell_val = int(p["price"] * 0.60)

        # Collect any pending first
        pending = calc_pending(match)
        props.remove(match)
        save_user_properties(interaction.user.id, props)
        update_balance(interaction.user.id, sell_val + pending)
        save_username(interaction.user.id, interaction.user.display_name)

        embed = discord.Embed(
            title=f"🏚️  Property Sold",
            description=f"Sold **{p['emoji']} {p['name']}** for `{sell_val:,} 💎` + `{pending:,} 💎` pending rent.",
            color=discord.Color.orange()
        )
        embed.add_field(name="💎 Total Received", value=f"{sell_val + pending:,} 💎", inline=True)
        embed.add_field(name="📉 Sale Price",     value=f"60% of {p['price']:,} 💎",  inline=True)
        embed.set_footer(text="Properties sell at 60% of purchase price.")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /upgradeproperty  — sell old + buy next tier
    # ══════════════════════════════════════════════
    @app_commands.command(name="upgradeproperty", description="Upgrade a property to the next tier.")
    @app_commands.describe(property_key="Current property key e.g. shack → upgrades to apartment")
    @app_commands.checks.cooldown(1, 5, key=lambda i: i.user.id)
    async def upgradeproperty(self, interaction: discord.Interaction, property_key: str):
        key   = property_key.lower().strip()
        props = get_user_properties(interaction.user.id)
        match = next((e for e in props if e["type"] == key), None)

        if not match:
            return await interaction.response.send_message(
                f"❌ You don't own a **{key}**.", ephemeral=True)

        p          = PROPERTIES[key]
        next_key   = p.get("upgrade_to")
        if not next_key:
            return await interaction.response.send_message(
                f"❌ **{p['name']}** is already max tier.", ephemeral=True)

        next_p    = PROPERTIES[next_key]
        sell_val  = int(p["price"] * 0.60)
        pending   = calc_pending(match)
        net_cost  = next_p["price"] - sell_val - pending
        bal       = get_balance(interaction.user.id)

        if bal < net_cost:
            return await interaction.response.send_message(
                f"❌ Upgrade costs **{net_cost:,} 💎** net (after selling current). "
                f"You have **{bal:,} 💎**.", ephemeral=True)

        # Remove old, add new
        props.remove(match)
        if next_key in {e["type"] for e in props}:
            return await interaction.response.send_message(
                f"❌ You already own a **{next_p['name']}**.", ephemeral=True)

        props.append({
            "type": next_key,
            "purchased_at": datetime.utcnow().isoformat(),
            "last_collected": datetime.utcnow().isoformat(),
        })
        save_user_properties(interaction.user.id, props)
        update_balance(interaction.user.id, -net_cost)
        save_username(interaction.user.id, interaction.user.display_name)

        embed = discord.Embed(
            title="⬆️  Property Upgraded!",
            description=f"{p['emoji']} **{p['name']}** → {next_p['emoji']} **{next_p['name']}**",
            color=discord.Color.green()
        )
        embed.add_field(name="💸 Net Cost",        value=f"{net_cost:,} 💎",               inline=True)
        embed.add_field(name="📈 New Income Rate", value=f"{next_p['income_per_hour']:,}/hr", inline=True)
        embed.add_field(name="💎 Balance Left",    value=f"{get_balance(interaction.user.id):,} 💎", inline=True)
        await interaction.response.send_message(embed=embed)


# ══════════════════════════════════════════════════════════════════════════════
#  SETUP
# ══════════════════════════════════════════════════════════════════════════════
async def setup(client):
    await client.add_cog(RealEstate(client))
