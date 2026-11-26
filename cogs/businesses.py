import discord
from discord import app_commands
from discord.ext import commands, tasks
import json
import os
import random
from datetime import datetime, timedelta, timezone


def parse_dt(value: str) -> datetime:
    """Parse an ISO timestamp and return a naive UTC datetime.

    Stored timestamps may be naive (datetime.utcnow) or offset-aware
    (e.g. written by the web layer). Normalising to naive UTC lets us
    safely subtract from datetime.utcnow() without a TypeError.
    """
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt

# ══════════════════════════════════════════════════════════════════════════════
#  💼  PCM BUSINESS EMPIRE  —  businesses.py
#  9 industry categories, 2–3 tier progression each, restock mechanic.
#  Based on Business Empire: RichMan categories.
# ══════════════════════════════════════════════════════════════════════════════

BUSINESSES_FILE = "businesses.json"
ECONOMY_FILE    = "economy.json"
SUPERUSER_ID    = 823861966664892417

try:
    from cogs.garage import get_user_perks
except Exception:
    def get_user_perks(user_id: int) -> dict:
        return {}

# ──────────────────────────────────────────────────────────────────────────────
#  BUSINESS CATALOGUE
#  Each key is the command-friendly ID the player types.
#  Fields:
#    setup_cost    — one-time purchase price (💎)
#    income_per_hour — 💎 earned per hour while stocked
#    collect_hours — how often income can be collected (caps accumulation)
#    restock_cost  — 💎 to refuel
#    restock_hours — how long one restock lasts
#    upgrade_to    — next tier key (None = max tier)
#    category      — industry group label
#    tier          — 1/2/3 within the industry
# ──────────────────────────────────────────────────────────────────────────────
BUSINESSES = {

    # ══════════════════════════════════════════
    # 1. RETAIL STORES
    # ══════════════════════════════════════════
    "clothing_store": {
        "name": "Clothing Store",
        "emoji": "👗",
        "tier": 1,
        "category": "Retail Stores",
        "desc": "Fast fashion. Faster profits.",
        "setup_cost":    20_000,
        "income_per_hour":   400,
        "collect_hours":       6,
        "restock_cost":    2_000,
        "restock_hours":      24,
        "upgrade_to": "supermarket",
    },
    "supermarket": {
        "name": "Supermarket",
        "emoji": "🛒",
        "tier": 2,
        "category": "Retail Stores",
        "desc": "Essentials, snacks, and overpriced water.",
        "setup_cost":   100_000,
        "income_per_hour": 1_500,
        "collect_hours":       8,
        "restock_cost":   12_000,
        "restock_hours":      36,
        "upgrade_to": "jewelry_store",
    },
    "jewelry_store": {
        "name": "Jewelry Store",
        "emoji": "💍",
        "tier": 3,
        "category": "Retail Stores",
        "desc": "Diamonds, gold, and bougie customers.",
        "setup_cost":   450_000,
        "income_per_hour": 5_500,
        "collect_hours":      12,
        "restock_cost":   50_000,
        "restock_hours":      48,
        "upgrade_to": None,
    },

    # ══════════════════════════════════════════
    # 2. REAL ESTATE & CONSTRUCTION
    # ══════════════════════════════════════════
    "real_estate_agency": {
        "name": "Real Estate Agency",
        "emoji": "🏠",
        "tier": 1,
        "category": "Real Estate & Construction",
        "desc": "Buy low, sell high, take 3%.",
        "setup_cost":    50_000,
        "income_per_hour":   900,
        "collect_hours":       8,
        "restock_cost":    6_000,
        "restock_hours":      36,
        "upgrade_to": "construction_company",
    },
    "construction_company": {
        "name": "Construction Company",
        "emoji": "🏗️",
        "tier": 2,
        "category": "Real Estate & Construction",
        "desc": "Builds skyscrapers. Prints money.",
        "setup_cost":   350_000,
        "income_per_hour": 7_000,
        "collect_hours":      16,
        "restock_cost":   60_000,
        "restock_hours":      72,
        "upgrade_to": None,
    },

    # ══════════════════════════════════════════
    # 3. SERVICES & FINANCE
    # ══════════════════════════════════════════
    "bank": {
        "name": "Bank",
        "emoji": "🏦",
        "tier": 1,
        "category": "Services & Finance",
        "desc": "Set loan rates. Print money. Legally.",
        "setup_cost":   200_000,
        "income_per_hour": 4_000,
        "collect_hours":      12,
        "restock_cost":   25_000,
        "restock_hours":      48,
        "upgrade_to": "holding_company",
    },
    "holding_company": {
        "name": "Holding Company",
        "emoji": "🏛️",
        "tier": 2,
        "category": "Services & Finance",
        "desc": "The highest tier of corporate management. You own everything.",
        "setup_cost": 1_500_000,
        "income_per_hour": 30_000,
        "collect_hours":       24,
        "restock_cost":  150_000,
        "restock_hours":       72,
        "upgrade_to": None,
    },

    # ══════════════════════════════════════════
    # 4. RESTAURANTS & HOSPITALITY
    # ══════════════════════════════════════════
    "coffee_shop": {
        "name": "Coffee Shop",
        "emoji": "☕",
        "tier": 1,
        "category": "Restaurants & Hospitality",
        "desc": "7 dollar lattes. Infinite customer loyalty.",
        "setup_cost":    12_000,
        "income_per_hour":   280,
        "collect_hours":       4,
        "restock_cost":    1_200,
        "restock_hours":      24,
        "upgrade_to": "restaurant",
    },
    "restaurant": {
        "name": "Restaurant",
        "emoji": "🍽️",
        "tier": 2,
        "category": "Restaurants & Hospitality",
        "desc": "Michelin star pending. Profits confirmed.",
        "setup_cost":    80_000,
        "income_per_hour": 1_800,
        "collect_hours":       8,
        "restock_cost":   10_000,
        "restock_hours":      36,
        "upgrade_to": "nightclub",
    },
    "nightclub": {
        "name": "Nightclub",
        "emoji": "🎶",
        "tier": 3,
        "category": "Restaurants & Hospitality",
        "desc": "Cover charge, overpriced drinks. Everyone pays.",
        "setup_cost":   350_000,
        "income_per_hour": 7_500,
        "collect_hours":      12,
        "restock_cost":   45_000,
        "restock_hours":      48,
        "upgrade_to": None,
    },

    # ══════════════════════════════════════════
    # 5. TRANSPORTATION & LOGISTICS
    # ══════════════════════════════════════════
    "taxi_company": {
        "name": "Taxi Company",
        "emoji": "🚕",
        "tier": 1,
        "category": "Transportation & Logistics",
        "desc": "24/7 operation. The city never sleeps.",
        "setup_cost":    30_000,
        "income_per_hour":   600,
        "collect_hours":       6,
        "restock_cost":    3_500,
        "restock_hours":      24,
        "upgrade_to": "logistics_company",
    },
    "logistics_company": {
        "name": "Logistics Company",
        "emoji": "🚚",
        "tier": 2,
        "category": "Transportation & Logistics",
        "desc": "Fleets, warehouses, contracts. Big scale.",
        "setup_cost":   250_000,
        "income_per_hour": 5_000,
        "collect_hours":      12,
        "restock_cost":   35_000,
        "restock_hours":      60,
        "upgrade_to": None,
    },

    # ══════════════════════════════════════════
    # 6. ENTERTAINMENT & SPORTS
    # ══════════════════════════════════════════
    "football_club": {
        "name": "Football Club",
        "emoji": "⚽",
        "tier": 1,
        "category": "Entertainment & Sports",
        "desc": "Buy players. Win trophies. Bankrupt eventually.",
        "setup_cost":   120_000,
        "income_per_hour": 2_200,
        "collect_hours":      10,
        "restock_cost":   20_000,
        "restock_hours":      48,
        "upgrade_to": "basketball_club",
    },
    "basketball_club": {
        "name": "Basketball Club",
        "emoji": "🏀",
        "tier": 2,
        "category": "Entertainment & Sports",
        "desc": "Sneaker deals and TV rights money.",
        "setup_cost":   400_000,
        "income_per_hour": 7_000,
        "collect_hours":      12,
        "restock_cost":   55_000,
        "restock_hours":      60,
        "upgrade_to": "hockey_club",
    },
    "hockey_club": {
        "name": "Hockey Club",
        "emoji": "🏒",
        "tier": 3,
        "category": "Entertainment & Sports",
        "desc": "Arena packed. Merchandise flying. Cups incoming.",
        "setup_cost":   900_000,
        "income_per_hour": 15_000,
        "collect_hours":      16,
        "restock_cost":  100_000,
        "restock_hours":      72,
        "upgrade_to": None,
    },

    # ══════════════════════════════════════════
    # 7. TECH & AUTOMOTIVE
    # ══════════════════════════════════════════
    "it_company": {
        "name": "IT Company",
        "emoji": "💻",
        "tier": 1,
        "category": "Tech & Automotive",
        "desc": "Develops software. Sells subscriptions. Scales infinitely.",
        "setup_cost":    60_000,
        "income_per_hour": 1_200,
        "collect_hours":       8,
        "restock_cost":    8_000,
        "restock_hours":      48,
        "upgrade_to": "car_dealership",
    },
    "car_dealership": {
        "name": "Car Dealership",
        "emoji": "🏎️",
        "tier": 2,
        "category": "Tech & Automotive",
        "desc": "Buy, repair, flip. Commission stacks.",
        "setup_cost":   300_000,
        "income_per_hour": 6_000,
        "collect_hours":      12,
        "restock_cost":   40_000,
        "restock_hours":      60,
        "upgrade_to": None,
    },

    # ══════════════════════════════════════════
    # 8. ENERGY
    # ══════════════════════════════════════════
    "gas_station": {
        "name": "Gas Station",
        "emoji": "⛽",
        "tier": 1,
        "category": "Energy",
        "desc": "Everyone needs fuel. You own the pump.",
        "setup_cost":    25_000,
        "income_per_hour":   550,
        "collect_hours":       6,
        "restock_cost":    3_000,
        "restock_hours":      24,
        "upgrade_to": "oil_company",
    },
    "oil_company": {
        "name": "Oil & Gas Company",
        "emoji": "🛢️",
        "tier": 2,
        "category": "Energy",
        "desc": "Drill. Refine. Export. Repeat.",
        "setup_cost":   800_000,
        "income_per_hour": 18_000,
        "collect_hours":      24,
        "restock_cost":  120_000,
        "restock_hours":      72,
        "upgrade_to": None,
    },

    # ══════════════════════════════════════════
    # 9. INVESTMENTS & MARKETS
    # ══════════════════════════════════════════
    "stock_portfolio": {
        "name": "Stock Portfolio",
        "emoji": "📈",
        "tier": 1,
        "category": "Investments & Markets",
        "desc": "Diversified holdings. Dividends every cycle.",
        "setup_cost":    40_000,
        "income_per_hour":   800,
        "collect_hours":       8,
        "restock_cost":    5_000,
        "restock_hours":      48,
        "upgrade_to": "crypto_exchange",
    },
    "crypto_exchange": {
        "name": "Crypto Exchange",
        "emoji": "₿",
        "tier": 2,
        "category": "Investments & Markets",
        "desc": "High volatility. Higher returns. Sometimes.",
        "setup_cost":   500_000,
        "income_per_hour": 12_000,
        "collect_hours":      12,
        "restock_cost":   70_000,
        "restock_hours":      48,
        "upgrade_to": None,
    },
}

# ──────────────────────────────────────────────────────────────────────────────
#  RANDOM BUSINESS EVENTS
# ──────────────────────────────────────────────────────────────────────────────
BUSINESS_EVENTS = [
    # (headline, target_key_or_category, flat_effect)
    ("👗 Fashion week surge! Clothing stores rake in an extra **5,000 💎**.",       "clothing_store",        5_000),
    ("🛒 Supermarket supply chain issue — owners pay **8,000 💎** in losses.",      "supermarket",          -8_000),
    ("💍 Jewelry heist foiled. Jewelry store owners get **10,000 💎** insurance.",  "jewelry_store",        10_000),
    ("🏗️ Construction boom! Construction companies earn a **20,000 💎** bonus.",   "construction_company", 20_000),
    ("🏦 Interest rate hike! Bank owners collect an extra **15,000 💎**.",          "bank",                 15_000),
    ("☕ Coffee trend goes viral. Coffee shop owners earn **3,000 💎** extra.",      "coffee_shop",           3_000),
    ("🎶 City festival — nightclub owners pocket **25,000 💎**.",                   "nightclub",            25_000),
    ("🚕 Taxi strike. Taxi company owners lose **4,000 💎** in downtime.",          "taxi_company",         -4_000),
    ("⚽ Football club wins the league! Owners earn **30,000 💎** in bonuses.",     "football_club",        30_000),
    ("💻 IT company lands a government contract. **12,000 💎** bonus.",             "it_company",           12_000),
    ("⛽ Oil prices spike! Gas station & oil owners earn **20,000 💎** extra.",     "Energy",               20_000),
    ("📈 Bull market! Stock portfolio owners get **8,000 💎** in dividends.",       "stock_portfolio",       8_000),
    ("₿ Crypto crash! Exchange owners lose **15,000 💎** in liquidity.",           "crypto_exchange",      -15_000),
    ("🏀 Blockbuster trade deal. Basketball club owners get **20,000 💎**.",        "basketball_club",      20_000),
    ("🚚 Logistics contract secured. Logistics owners earn **10,000 💎**.",         "logistics_company",    10_000),
]

# ──────────────────────────────────────────────────────────────────────────────
#  FILE HELPERS
# ──────────────────────────────────────────────────────────────────────────────
def load_businesses() -> dict:
    if not os.path.exists(BUSINESSES_FILE):
        return {}
    try:
        with open(BUSINESSES_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_businesses(data: dict):
    with open(BUSINESSES_FILE, "w") as f:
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

def get_user_businesses(user_id: int) -> list:
    return load_businesses().get(str(user_id), [])

def save_user_businesses(user_id: int, biz_list: list):
    data = load_businesses()
    data[str(user_id)] = biz_list
    save_businesses(data)

def is_stocked(entry: dict) -> bool:
    su = entry.get("stocked_until")
    if not su:
        return False
    return datetime.utcnow() < parse_dt(su)

def get_collect_hours(b_def: dict, perks: dict) -> float:
    """Apply garage cooldown-reduction perks to a business's collect_hours."""
    reduction = 0
    reduction += perks.get("biz_cooldown_reduction", 0)
    reduction += perks.get("biz_cooldown_reduction_2", 0)
    return max(1, b_def["collect_hours"] - reduction)

def get_income_multiplier(perks: dict) -> float:
    """Apply garage income-multiplier perks (e.g. supercar +5%, all_income_mult)."""
    mult = 1.0
    mult += perks.get("all_income_mult", 0)
    return mult

def calc_pending(entry: dict, perks: dict = None) -> int:
    perks         = perks or {}
    b_def         = BUSINESSES[entry["type"]]
    last          = parse_dt(entry["last_collected"])
    stocked_until = entry.get("stocked_until")
    if not stocked_until:
        return 0
    stock_end  = parse_dt(stocked_until)
    earn_until = min(datetime.utcnow(), stock_end)
    if earn_until <= last:
        return 0
    hours      = (earn_until - last).total_seconds() / 3600
    cap_hours  = get_collect_hours(b_def, perks)
    capped     = min(hours, cap_hours)
    rate       = b_def["income_per_hour"] * get_income_multiplier(perks)
    return int(capped * rate)

def fmt_dur(hours: float) -> str:
    h = int(hours)
    m = int((hours - h) * 60)
    if h == 0:
        return f"{m}m"
    return f"{h}h {m}m" if m else f"{h}h"


# ══════════════════════════════════════════════════════════════════════════════
#  WEB API HELPERS (for Flask /biz/* endpoints — used by business.html)
#  Mirror the Discord slash command logic, return plain dicts instead of embeds.
# ══════════════════════════════════════════════════════════════════════════════

def web_get_state(user_id: int) -> dict:
    """Full snapshot for the web dashboard: catalogue + owned businesses + balance."""
    perks    = get_user_perks(user_id)
    biz_list = get_user_businesses(user_id)
    owned    = []
    for entry in biz_list:
        key = entry["type"]
        b   = BUSINESSES.get(key)
        if not b:
            continue
        stocked    = is_stocked(entry)
        last       = parse_dt(entry["last_collected"])
        cap_hours  = get_collect_hours(b, perks)
        hours_left = max(0, cap_hours - (datetime.utcnow() - last).total_seconds() / 3600)
        pending    = calc_pending(entry, perks)
        rate       = int(b["income_per_hour"] * get_income_multiplier(perks))
        stock_left = 0
        if stocked:
            su = parse_dt(entry["stocked_until"])
            stock_left = max(0, (su - datetime.utcnow()).total_seconds() / 3600)
        owned.append({
            "type": key,
            "stocked": stocked,
            "stock_hours_left": round(stock_left, 2),
            "collect_hours_left": round(hours_left, 2),
            "ready": hours_left <= 0,
            "pending": pending,
            "rate_per_hour": rate,
            "collect_hours": cap_hours,
            "started_at": entry["started_at"],
        })
    return {
        "catalogue": BUSINESSES,
        "owned": owned,
        "balance": get_balance(user_id),
        "perks": perks,
    }

def web_start_business(user_id: int, username: str, key: str) -> dict:
    key = key.lower().strip()
    if key not in BUSINESSES:
        return {"ok": False, "error": f"Unknown business '{key}'."}

    b   = BUSINESSES[key]
    bal = get_balance(user_id)
    if bal < b["setup_cost"]:
        return {"ok": False, "error": f"{b['name']} costs {b['setup_cost']:,} 💎. You have {bal:,} 💎."}

    biz_list = get_user_businesses(user_id)
    if any(e["type"] == key for e in biz_list):
        return {"ok": False, "error": f"You already own a {b['name']}. Only one per type."}

    has_restock = (bal - b["setup_cost"]) >= b["restock_cost"]
    total_cost  = b["setup_cost"] + (b["restock_cost"] if has_restock else 0)
    stocked_until = (
        (datetime.utcnow() + timedelta(hours=b["restock_hours"])).isoformat()
        if has_restock else None
    )

    update_balance(user_id, -total_cost)
    save_username(user_id, username)
    biz_list.append({
        "type": key,
        "started_at": datetime.utcnow().isoformat(),
        "last_collected": datetime.utcnow().isoformat(),
        "stocked_until": stocked_until,
    })
    save_user_businesses(user_id, biz_list)

    return {
        "ok": True,
        "message": f"{b['emoji']} {b['name']} opened for business!",
        "stocked": has_restock,
        "balance": get_balance(user_id),
    }

def web_restock_business(user_id: int, username: str, key: str) -> dict:
    key      = key.lower().strip()
    biz_list = get_user_businesses(user_id)
    entry    = next((e for e in biz_list if e["type"] == key), None)
    if not entry:
        return {"ok": False, "error": f"You don't own a {key}."}

    b   = BUSINESSES[key]
    bal = get_balance(user_id)
    if bal < b["restock_cost"]:
        return {"ok": False, "error": f"Restock costs {b['restock_cost']:,} 💎. You have {bal:,} 💎."}

    now = datetime.utcnow()
    current_end = entry.get("stocked_until")
    if current_end and parse_dt(current_end) > now:
        new_end = parse_dt(current_end) + timedelta(hours=b["restock_hours"])
    else:
        new_end = now + timedelta(hours=b["restock_hours"])

    entry["stocked_until"] = new_end.isoformat()
    update_balance(user_id, -b["restock_cost"])
    save_username(user_id, username)
    save_user_businesses(user_id, biz_list)

    return {
        "ok": True,
        "message": f"⛽ {b['name']} restocked until {new_end.strftime('%d %b %H:%M UTC')}.",
        "balance": get_balance(user_id),
    }

def web_collect_businesses(user_id: int, username: str) -> dict:
    biz_list = get_user_businesses(user_id)
    if not biz_list:
        return {"ok": False, "error": "You don't own any businesses yet."}

    perks        = get_user_perks(user_id)
    total_earned = 0
    results      = []
    any_ready    = False

    for entry in biz_list:
        key = entry["type"]
        b   = BUSINESSES.get(key)
        if not b:
            continue

        stocked    = is_stocked(entry)
        last       = parse_dt(entry["last_collected"])
        cap_hours  = get_collect_hours(b, perks)
        hours_left = max(0, cap_hours - (datetime.utcnow() - last).total_seconds() / 3600)
        pending    = calc_pending(entry, perks)

        if not stocked and pending == 0:
            results.append({"type": key, "status": "out_of_stock", "amount": 0})
            continue
        if hours_left > 0:
            results.append({"type": key, "status": "waiting", "amount": 0, "hours_left": round(hours_left, 2)})
            continue

        entry["last_collected"] = datetime.utcnow().isoformat()
        total_earned += pending
        any_ready = True
        results.append({"type": key, "status": "collected", "amount": pending, "stocked": stocked})

    bonus = 0
    if any_ready:
        bonus += perks.get("biz_collect_bonus", 0)
        bonus += perks.get("all_collect_bonus", 0)
        if bonus:
            total_earned += bonus

    if not any_ready:
        return {"ok": False, "error": "Nothing ready to collect yet.", "results": results}

    save_user_businesses(user_id, biz_list)
    update_balance(user_id, total_earned)
    save_username(user_id, username)

    return {
        "ok": True,
        "total_earned": total_earned,
        "bonus": bonus,
        "results": results,
        "balance": get_balance(user_id),
    }

def web_upgrade_business(user_id: int, username: str, key: str) -> dict:
    key      = key.lower().strip()
    biz_list = get_user_businesses(user_id)
    entry    = next((e for e in biz_list if e["type"] == key), None)
    if not entry:
        return {"ok": False, "error": f"You don't own a {key}."}

    b        = BUSINESSES[key]
    next_key = b.get("upgrade_to")
    if not next_key:
        return {"ok": False, "error": f"{b['name']} is already top tier in its industry."}

    next_b   = BUSINESSES[next_key]
    perks    = get_user_perks(user_id)
    pending  = calc_pending(entry, perks)
    sell_val = int(b["setup_cost"] * 0.55)
    net_cost = next_b["setup_cost"] + next_b["restock_cost"] - sell_val - pending
    bal      = get_balance(user_id)

    if bal < net_cost:
        return {"ok": False, "error": f"Upgrade costs {net_cost:,} 💎 net. You have {bal:,} 💎."}
    if any(e["type"] == next_key for e in biz_list):
        return {"ok": False, "error": f"You already own a {next_b['name']}."}

    biz_list.remove(entry)
    biz_list.append({
        "type": next_key,
        "started_at": datetime.utcnow().isoformat(),
        "last_collected": datetime.utcnow().isoformat(),
        "stocked_until": (datetime.utcnow() + timedelta(hours=next_b["restock_hours"])).isoformat(),
    })
    save_user_businesses(user_id, biz_list)
    update_balance(user_id, -net_cost)
    save_username(user_id, username)

    return {
        "ok": True,
        "message": f"⬆️ {b['name']} → {next_b['name']}",
        "net_cost": net_cost,
        "balance": get_balance(user_id),
    }

def web_close_business(user_id: int, username: str, key: str) -> dict:
    key      = key.lower().strip()
    biz_list = get_user_businesses(user_id)
    entry    = next((e for e in biz_list if e["type"] == key), None)
    if not entry:
        return {"ok": False, "error": f"You don't own a {key}."}

    b        = BUSINESSES[key]
    perks    = get_user_perks(user_id)
    pending  = calc_pending(entry, perks)
    sell_val = int(b["setup_cost"] * 0.55)

    biz_list.remove(entry)
    save_user_businesses(user_id, biz_list)
    update_balance(user_id, sell_val + pending)
    save_username(user_id, username)

    return {
        "ok": True,
        "message": f"🏚️ {b['name']} closed. Received {sell_val + pending:,} 💎.",
        "received": sell_val + pending,
        "balance": get_balance(user_id),
    }


# ══════════════════════════════════════════════════════════════════════════════
#  COG
# ══════════════════════════════════════════════════════════════════════════════
class Businesses(commands.Cog):
    def __init__(self, client: commands.Bot):
        self.client = client
        self._event_tick = 0
        self.biz_event_loop.start()

    def cog_unload(self):
        self.biz_event_loop.cancel()

    # ─────────────────────────────────────────────
    #  BACKGROUND TASK — random events every ~2 hrs
    # ─────────────────────────────────────────────
    @tasks.loop(minutes=60)
    async def biz_event_loop(self):
        self._event_tick += 1
        if self._event_tick % 2 != 0:
            return
        if random.random() > 0.45:
            return

        event          = random.choice(BUSINESS_EVENTS)
        headline, target, effect = event
        biz_data       = load_businesses()
        economy        = load_economy()

        for uid, biz_list in biz_data.items():
            for entry in biz_list:
                btype = entry["type"]
                b     = BUSINESSES.get(btype, {})
                hit   = (btype == target or b.get("category") == target)
                if hit:
                    if uid not in economy:
                        economy[uid] = {"balance": 0}
                    economy[uid]["balance"] = max(0, economy[uid].get("balance", 0) + effect)

        save_economy(economy)

    @biz_event_loop.before_loop
    async def before_loop(self):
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

# ══════════════════════════════════════════════════════════════════════════════
#  SETUP
# ══════════════════════════════════════════════════════════════════════════════
async def setup(client):
    await client.add_cog(Businesses(client))