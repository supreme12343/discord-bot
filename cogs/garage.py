import discord
from discord import app_commands
from discord.ext import commands
import json
import os
from datetime import datetime

# ══════════════════════════════════════════════════════════════════════════════
#  🚗  PCM GARAGE  —  garage.py
#  Drop into /cogs/. Buy cars, yachts, jets and helicopters.
#  Flex assets — each grants a passive perk that applies across other cogs.
# ══════════════════════════════════════════════════════════════════════════════

GARAGE_FILE  = "garage.json"
ECONOMY_FILE = "economy.json"
SUPERUSER_ID = 823861966664892417

# ──────────────────────────────────────────────────────────────────────────────
#  ASSET CATALOGUE
#  perk: human-readable description of what it does
#  perk_type: machine-readable key other cogs can check
#  perk_value: the numeric bonus/multiplier
# ──────────────────────────────────────────────────────────────────────────────
ASSETS = {
    # ── CARS ──
    "beater": {
        "name": "2003 Civic (Beater)",
        "emoji": "🚗",
        "category": "Cars",
        "tier": 1,
        "desc": "Gets you there. Barely.",
        "price": 8_000,
        "resale": 0.50,
        "perk": "No perk. It's a beater.",
        "perk_type": None,
        "perk_value": 0,
    },
    "sports_car": {
        "name": "Sports Car",
        "emoji": "🏎️",
        "category": "Cars",
        "tier": 2,
        "desc": "Goes fast. Makes the neighbours stare.",
        "price": 75_000,
        "resale": 0.60,
        "perk": "-1h on all business collect cooldowns.",
        "perk_type": "biz_cooldown_reduction",
        "perk_value": 1,
    },
    "supercar": {
        "name": "Supercar",
        "emoji": "🚀",
        "category": "Cars",
        "tier": 3,
        "desc": "Lambo but we're not allowed to say that for legal reasons.",
        "price": 400_000,
        "resale": 0.65,
        "perk": "-2h on all business collect cooldowns + +5% property income.",
        "perk_type": "biz_cooldown_reduction_2",
        "perk_value": 2,
    },

    # ── BIKES ──
    "motorcycle": {
        "name": "Street Motorcycle",
        "emoji": "🏍️",
        "category": "Bikes",
        "tier": 1,
        "desc": "Wind in your hair. Death wish optional.",
        "price": 15_000,
        "resale": 0.55,
        "perk": "+200 💎 bonus on every /collectrent.",
        "perk_type": "property_collect_bonus",
        "perk_value": 200,
    },
    "superbike": {
        "name": "Superbike",
        "emoji": "💨",
        "category": "Bikes",
        "tier": 2,
        "desc": "Street illegal. Server legal.",
        "price": 60_000,
        "resale": 0.60,
        "perk": "+750 💎 bonus on every /collectrent.",
        "perk_type": "property_collect_bonus",
        "perk_value": 750,
    },

    # ── YACHTS ──
    "speedboat": {
        "name": "Speedboat",
        "emoji": "⛵",
        "category": "Water",
        "tier": 1,
        "desc": "Weekend vibes. Lake ready.",
        "price": 50_000,
        "resale": 0.55,
        "perk": "+500 💎 bonus on every /collectbiz.",
        "perk_type": "biz_collect_bonus",
        "perk_value": 500,
    },
    "yacht": {
        "name": "Luxury Yacht",
        "emoji": "🛥️",
        "category": "Water",
        "tier": 2,
        "desc": "Floating penthouse. Dock parties included.",
        "price": 500_000,
        "resale": 0.65,
        "perk": "+5,000 💎 bonus on every /collectbiz + access to exclusive stocks.",
        "perk_type": "biz_collect_bonus",
        "perk_value": 5_000,
    },
    "superyacht": {
        "name": "Superyacht",
        "emoji": "🚢",
        "category": "Water",
        "tier": 3,
        "desc": "It's not a yacht. It's a city that floats.",
        "price": 3_000_000,
        "resale": 0.70,
        "perk": "+20,000 💎 bonus on every collection (property + biz).",
        "perk_type": "all_collect_bonus",
        "perk_value": 20_000,
    },

    # ── AIR ──
    "helicopter": {
        "name": "Helicopter",
        "emoji": "🚁",
        "category": "Air",
        "tier": 1,
        "desc": "Skip traffic. Impress everyone.",
        "price": 250_000,
        "resale": 0.60,
        "perk": "+10% income on all properties.",
        "perk_type": "property_income_mult",
        "perk_value": 0.10,
    },
    "private_jet": {
        "name": "Private Jet",
        "emoji": "✈️",
        "category": "Air",
        "tier": 2,
        "desc": "No TSA. No delays. Just vibes.",
        "price": 1_500_000,
        "resale": 0.65,
        "perk": "+15% income on all businesses + properties.",
        "perk_type": "all_income_mult",
        "perk_value": 0.15,
    },
    "space_rocket": {
        "name": "Space Rocket",
        "emoji": "🛸",
        "category": "Air",
        "tier": 3,
        "desc": "You've officially lost the plot. Respect.",
        "price": 10_000_000,
        "resale": 0.50,
        "perk": "+25% all income + +50,000 💎 bonus every collection.",
        "perk_type": "godmode",
        "perk_value": 0.25,
    },

    # ── MISC FLEX ──
    "gold_chain": {
        "name": "Gold Chain",
        "emoji": "📿",
        "category": "Flex",
        "tier": 1,
        "desc": "Heavy. Tacky. Required.",
        "price": 5_000,
        "resale": 0.40,
        "perk": "+100 💎 on every balance check. Purely cosmetic really.",
        "perk_type": "cosmetic",
        "perk_value": 0,
    },
    "diamond_watch": {
        "name": "Diamond Watch",
        "emoji": "⌚",
        "category": "Flex",
        "tier": 2,
        "desc": "You know what time it is. Rich o'clock.",
        "price": 150_000,
        "resale": 0.55,
        "perk": "+2,000 💎 daily passive drop (auto-credited every 24h).",
        "perk_type": "daily_bonus",
        "perk_value": 2_000,
    },
    "crown": {
        "name": "Solid Gold Crown",
        "emoji": "👑",
        "category": "Flex",
        "tier": 3,
        "desc": "There is no tier above this. You win.",
        "price": 5_000_000,
        "resale": 0.50,
        "perk": "+10,000 💎 daily drop + shown as Crown holder on /empire.",
        "perk_type": "daily_bonus",
        "perk_value": 10_000,
    },
}

# ──────────────────────────────────────────────────────────────────────────────
#  FILE HELPERS
# ──────────────────────────────────────────────────────────────────────────────
def load_garage() -> dict:
    if not os.path.exists(GARAGE_FILE):
        return {}
    try:
        with open(GARAGE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_garage(data: dict):
    with open(GARAGE_FILE, "w") as f:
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
    data[uid]["balance"] = max(0, data[uid].get("balance", 0) + delta)
    save_economy(data)

def save_username(user_id: int, username: str):
    data = load_economy()
    uid  = str(user_id)
    if uid not in data:
        data[uid] = {"balance": 0}
    data[uid]["username"] = username
    save_economy(data)

def get_user_garage(user_id: int) -> list:
    return load_garage().get(str(user_id), [])

def save_user_garage(user_id: int, items: list):
    data = load_garage()
    data[str(user_id)] = items
    save_garage(data)

# ──────────────────────────────────────────────────────────────────────────────
#  CUSTOM ASSETS (added/edited from the web admin panel)
#  Stored separately so the built-in catalogue stays intact, then merged on top.
# ──────────────────────────────────────────────────────────────────────────────
CUSTOM_FILE = "garage_custom.json"

def load_custom_assets() -> dict:
    if not os.path.exists(CUSTOM_FILE):
        return {}
    try:
        with open(CUSTOM_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_custom_assets(data: dict):
    with open(CUSTOM_FILE, "w") as f:
        json.dump(data, f, indent=4)

def get_catalogue() -> dict:
    """Built-in ASSETS merged with (and overridden by) admin custom assets."""
    merged = dict(ASSETS)
    for key, a in load_custom_assets().items():
        merged[key] = a
    return merged

def _asset(key: str) -> dict:
    return get_catalogue().get(key)

def get_user_perks(user_id: int) -> dict:
    """Returns a dict of all active perk_types → highest value for that user."""
    items   = get_user_garage(user_id)
    cat     = get_catalogue()
    perks   = {}
    for entry in items:
        key = entry.get("asset_key")
        a   = cat.get(key, {})
        pt  = a.get("perk_type")
        pv  = a.get("perk_value", 0)
        if pt and (pt not in perks or pv > perks[pt]):
            perks[pt] = pv
    return perks


# ══════════════════════════════════════════════════════════════════════════════
#  WEB LAYER  (used by the Flask /garage dashboard in main.py)
# ══════════════════════════════════════════════════════════════════════════════
def web_get_state(user_id: int) -> dict:
    """Catalogue + a user's owned assets, balance and active perks."""
    cat   = get_catalogue()
    owned_keys = {e["asset_key"] for e in get_user_garage(user_id)}
    owned = []
    for entry in get_user_garage(user_id):
        key = entry.get("asset_key")
        a   = cat.get(key)
        if not a:
            continue
        owned.append({
            "key": key,
            "resale_value": int(a["price"] * a.get("resale", 0.5)),
            "purchased_at": entry.get("purchased_at"),
        })
    return {
        "ok": True,
        "catalogue": cat,
        "owned": owned,
        "owned_keys": list(owned_keys),
        "balance": get_balance(user_id),
        "perks": get_user_perks(user_id),
    }

def web_buy_asset(user_id: int, username: str, key: str) -> dict:
    key = (key or "").lower().strip()
    cat = get_catalogue()
    a   = cat.get(key)
    if not a:
        return {"ok": False, "error": "Unknown asset."}
    bal = get_balance(user_id)
    if bal < a["price"]:
        return {"ok": False, "error": f"Need {a['price']:,} 💎, you have {bal:,} 💎."}
    garage = get_user_garage(user_id)
    if any(e["asset_key"] == key for e in garage):
        return {"ok": False, "error": f"You already own a {a['name']}."}
    update_balance(user_id, -a["price"])
    save_username(user_id, username)
    garage.append({"asset_key": key, "purchased_at": datetime.utcnow().isoformat()})
    save_user_garage(user_id, garage)
    return {"ok": True, "key": key, "name": a["name"], "price": a["price"],
            "balance": get_balance(user_id), "perk": a.get("perk", "")}

def web_sell_asset(user_id: int, username: str, key: str) -> dict:
    key    = (key or "").lower().strip()
    cat    = get_catalogue()
    a      = cat.get(key)
    if not a:
        return {"ok": False, "error": "Unknown asset."}
    garage = get_user_garage(user_id)
    entry  = next((e for e in garage if e["asset_key"] == key), None)
    if not entry:
        return {"ok": False, "error": f"You don't own a {a['name']}."}
    sell_val = int(a["price"] * a.get("resale", 0.5))
    garage.remove(entry)
    save_user_garage(user_id, garage)
    update_balance(user_id, sell_val)
    save_username(user_id, username)
    return {"ok": True, "key": key, "name": a["name"], "received": sell_val,
            "balance": get_balance(user_id)}

def web_admin_save_asset(asset: dict) -> dict:
    """Create or edit a custom asset. Persists to garage_custom.json."""
    key = (asset.get("key") or "").lower().strip().replace(" ", "_")
    if not key:
        return {"ok": False, "error": "Asset key is required."}
    try:
        price = int(asset.get("price", 0))
        resale = float(asset.get("resale", 0.5))
        tier = int(asset.get("tier", 1))
        perk_value = float(asset.get("perk_value", 0))
    except (TypeError, ValueError):
        return {"ok": False, "error": "Price, resale, tier and perk_value must be numbers."}
    if price <= 0:
        return {"ok": False, "error": "Price must be positive."}
    resale = max(0.0, min(1.0, resale))
    record = {
        "name": asset.get("name", key.title()),
        "emoji": asset.get("emoji", "🚗"),
        "category": asset.get("category", "Cars"),
        "tier": tier,
        "desc": asset.get("desc", ""),
        "price": price,
        "resale": resale,
        "perk": asset.get("perk", "No perk."),
        "perk_type": asset.get("perk_type") or None,
        "perk_value": perk_value,
        "image_url": asset.get("image_url", ""),
    }
    custom = load_custom_assets()
    custom[key] = record
    save_custom_assets(custom)
    return {"ok": True, "key": key, "asset": record}

def web_admin_delete_asset(key: str) -> dict:
    key = (key or "").lower().strip()
    custom = load_custom_assets()
    if key in custom:
        custom.pop(key)
        save_custom_assets(custom)
        return {"ok": True, "key": key}
    if key in ASSETS:
        return {"ok": False, "error": "Built-in assets cannot be deleted (only custom ones)."}
    return {"ok": False, "error": "Unknown asset."}


# ══════════════════════════════════════════════════════════════════════════════
#  COG
# ══════════════════════════════════════════════════════════════════════════════
class Garage(commands.Cog):
    def __init__(self, client: commands.Bot):
        self.client = client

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
    #  /carshop  — browse catalogue
    # ══════════════════════════════════════════════
    @app_commands.command(name="carshop", description="Browse all vehicles and luxury assets available.")
    async def carshop(self, interaction: discord.Interaction):
        bal   = get_balance(interaction.user.id)
        owned = {e["asset_key"] for e in get_user_garage(interaction.user.id)}
        catalogue = get_catalogue()

        categories = {}
        for key, a in catalogue.items():
            cat = a["category"]
            if cat not in categories:
                categories[cat] = []
            categories[cat].append((key, a))

        embed = discord.Embed(
            title="🚗  PCM Garage & Luxury Shop",
            description=f"Your balance: **{bal:,} 💎**\nBuy with `/buyasset <name>`",
            color=discord.Color.from_rgb(255, 200, 50)
        )
        for cat, items in categories.items():
            lines = []
            for key, a in items:
                tag = "✅ " if key in owned else ("💸 " if bal >= a["price"] else "🔒 ")
                lines.append(
                    f"{tag}{a['emoji']} **{a['name']}** (`{key}`)\n"
                    f"  Price: `{a['price']:,} 💎` · Resale: `{int(a['resale']*100)}%`\n"
                    f"  🎯 Perk: *{a['perk']}*"
                )
            embed.add_field(name=f"━━ {cat} ━━", value="\n".join(lines), inline=False)

        embed.set_footer(text="✅ owned  💸 can afford  🔒 need more 💎 · Perks stack!")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /buyasset
    # ══════════════════════════════════════════════
    @app_commands.command(name="buyasset", description="Buy a vehicle or luxury asset.")
    @app_commands.describe(asset_key="Asset name e.g. sports_car, yacht, private_jet")
    @app_commands.checks.cooldown(1, 5, key=lambda i: i.user.id)
    async def buyasset(self, interaction: discord.Interaction, asset_key: str):
        key = asset_key.lower().strip()
        catalogue = get_catalogue()
        if key not in catalogue:
            valid = ", ".join(f"`{k}`" for k in catalogue)
            return await interaction.response.send_message(
                f"❌ Unknown asset `{key}`.\nValid: {valid}", ephemeral=True)

        a   = catalogue[key]
        bal = get_balance(interaction.user.id)
        if bal < a["price"]:
            return await interaction.response.send_message(
                f"❌ Need **{a['price']:,} 💎**, you have **{bal:,} 💎**.", ephemeral=True)

        garage = get_user_garage(interaction.user.id)
        if any(e["asset_key"] == key for e in garage):
            return await interaction.response.send_message(
                f"❌ You already own a **{a['name']}**.", ephemeral=True)

        update_balance(interaction.user.id, -a["price"])
        save_username(interaction.user.id, interaction.user.display_name)
        garage.append({
            "asset_key": key,
            "purchased_at": datetime.utcnow().isoformat(),
        })
        save_user_garage(interaction.user.id, garage)

        embed = discord.Embed(
            title=f"{a['emoji']}  Purchased!",
            description=f"You now own a **{a['name']}**.",
            color=discord.Color.green()
        )
        embed.add_field(name="💸 Price Paid",   value=f"{a['price']:,} 💎",                      inline=True)
        embed.add_field(name="💎 Balance Left", value=f"{get_balance(interaction.user.id):,} 💎", inline=True)
        embed.add_field(name="🎯 Perk Unlocked", value=a["perk"],                                  inline=False)
        embed.set_footer(text="View your collection with /mygarage")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /mygarage
    # ══════════════════════════════════════════════
    @app_commands.command(name="mygarage", description="View your vehicle and asset collection.")
    async def mygarage(self, interaction: discord.Interaction, member: discord.Member = None):
        target = member or interaction.user
        garage = get_user_garage(target.id)

        if not garage:
            return await interaction.response.send_message(
                embed=discord.Embed(
                    description=f"🚗 {target.display_name} owns nothing. Use `/buyasset` to flex.",
                    color=discord.Color.greyple()
                )
            )

        total_value = 0
        lines       = []
        catalogue   = get_catalogue()
        for entry in garage:
            key = entry.get("asset_key")
            a   = catalogue.get(key)
            if not a:
                continue
            resale_val  = int(a["price"] * a["resale"])
            total_value += a["price"]
            lines.append(
                f"{a['emoji']} **{a['name']}** — Resale: `{resale_val:,} 💎`\n"
                f"  🎯 *{a['perk']}*"
            )

        embed = discord.Embed(
            title=f"🚗  {target.display_name}'s Garage",
            description="\n".join(lines),
            color=discord.Color.from_rgb(255, 200, 50)
        )
        embed.add_field(name="🏦 Collection Value", value=f"{total_value:,} 💎", inline=True)
        embed.set_footer(text="Perks are automatically applied across your empire.")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /sellasset
    # ══════════════════════════════════════════════
    @app_commands.command(name="sellasset", description="Sell a vehicle or asset.")
    @app_commands.describe(asset_key="Asset key to sell e.g. sports_car")
    @app_commands.checks.cooldown(1, 5, key=lambda i: i.user.id)
    async def sellasset(self, interaction: discord.Interaction, asset_key: str):
        key    = asset_key.lower().strip()
        garage = get_user_garage(interaction.user.id)
        entry  = next((e for e in garage if e["asset_key"] == key), None)

        if not entry:
            return await interaction.response.send_message(
                f"❌ You don't own a **{key}**.", ephemeral=True)

        a         = get_catalogue()[key]
        sell_val  = int(a["price"] * a["resale"])
        garage.remove(entry)
        save_user_garage(interaction.user.id, garage)
        update_balance(interaction.user.id, sell_val)
        save_username(interaction.user.id, interaction.user.display_name)

        embed = discord.Embed(
            title=f"💸  {a['name']} Sold",
            description=f"Sold for `{sell_val:,} 💎` ({int(a['resale']*100)}% resale).",
            color=discord.Color.orange()
        )
        embed.add_field(name="💎 Received",     value=f"{sell_val:,} 💎",                       inline=True)
        embed.add_field(name="💼 New Balance",  value=f"{get_balance(interaction.user.id):,} 💎", inline=True)
        embed.add_field(name="⚠️ Perk Lost",    value=f"*{a['perk']}*",                          inline=False)
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /myperks  — show active bonuses
    # ══════════════════════════════════════════════
    @app_commands.command(name="myperks", description="View all active perks from your assets.")
    async def myperks(self, interaction: discord.Interaction, member: discord.Member = None):
        target = member or interaction.user
        garage = get_user_garage(target.id)

        if not garage:
            return await interaction.response.send_message(
                embed=discord.Embed(
                    description=f"🎯 {target.display_name} has no assets — no perks active.",
                    color=discord.Color.greyple()
                )
            )

        lines = []
        catalogue = get_catalogue()
        for entry in garage:
            key = entry.get("asset_key")
            a   = catalogue.get(key)
            if not a or not a.get("perk_type"):
                continue
            lines.append(f"{a['emoji']} **{a['name']}** → {a['perk']}")

        if not lines:
            lines = ["No active perks. Buy assets with actual perks!"]

        embed = discord.Embed(
            title=f"🎯  {target.display_name}'s Active Perks",
            description="\n".join(lines),
            color=discord.Color.purple()
        )
        embed.set_footer(text="Perks apply automatically. Stack more for bigger bonuses.")
        await interaction.response.send_message(embed=embed)


# ══════════════════════════════════════════════════════════════════════════════
#  SETUP
# ══════════════════════════════════════════════════════════════════════════════
async def setup(client):
    await client.add_cog(Garage(client))
