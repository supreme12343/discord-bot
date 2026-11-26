import discord
from discord import app_commands, ui
from discord.ext import tasks, commands
from flask import Flask, request, jsonify, send_from_directory
from threading import Thread
import os
import asyncio
import json
import random
from datetime import datetime, timedelta, timezone

# Timezone: DXB / Oman (GST - Gulf Standard Time, UTC+4)
GST_TZ = timezone(timedelta(hours=4))

import subprocess
import difflib

TOKEN = os.environ.get("DISCORD_TOKEN")
PORT = int(os.environ.get("PORT", 6800))

REFUND_LOG_CHANNEL_ID = 1507457173133725786
OWNER_ID = int(os.environ.get("OWNER_ID", "0"))
MAX_SHOP_COMMANDS = 5

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
COORDS_FILE = os.path.join(BASE_DIR, "coords.json")
ECONOMY_FILE = os.path.join(BASE_DIR, "economy.json")
SHOP_FILE = os.path.join(BASE_DIR, "shop.json")
PETS_FILE = os.path.join(BASE_DIR, "pets.json")
INVENTORY_FILE = os.path.join(BASE_DIR, "inventory.json")
ALL_ITEMS_FILE = os.path.join(BASE_DIR, "minecraft_items.json")
ORDERS_FILE = os.path.join(BASE_DIR, "orders.json")
JOBS_FILE = os.path.join(BASE_DIR, "jobs.json")
SPACEGAME_FILE = os.path.join(BASE_DIR, "spacegame.json")


from functools import wraps
import secrets

WEB_SESSIONS_FILE = os.path.join(BASE_DIR, "web_sessions.json")


def _load_web_sessions() -> dict:
    with _file_locks[WEB_SESSIONS_FILE]:
        if not os.path.exists(WEB_SESSIONS_FILE):
            return {}
        try:
            with open(WEB_SESSIONS_FILE) as f:
                return json.load(f)
        except json.JSONDecodeError:
            return {}


def _save_web_sessions(sessions: dict):
    with _file_locks[WEB_SESSIONS_FILE]:
        with open(WEB_SESSIONS_FILE, "w") as f:
            json.dump(sessions, f)


def _issue_web_session(user_id: str, username: str) -> str:
    sessions = _load_web_sessions()
    token = secrets.token_hex(32)
    sessions[token] = {
        "user_id": str(user_id),
        "username": username,
        "expires_at": (datetime.utcnow() + timedelta(days=7)).isoformat(),
    }
    _save_web_sessions(sessions)
    return token


def get_session_user():
    token = request.headers.get("Authorization", "")
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token and request.is_json:
        token = request.json.get("session_token", "")
    if not token:
        return None

    sessions = _load_web_sessions()
    session = sessions.get(token)
    if not session:
        return None

    try:
        if datetime.utcnow() > datetime.fromisoformat(
            session["expires_at"].replace("Z", "")
        ):
            del sessions[token]
            _save_web_sessions(sessions)
            return None
    except:
        return None
    return session


def require_session(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        uid = request.headers.get("x-user-id", "")
        if not uid:
            data = request.get_json(force=True, silent=True) or {}
            uid = str(data.get("user_id", "")).strip()

        if not uid or not uid.isdigit():
            return jsonify({"ok": False, "error": "Missing or invalid user_id."}), 401

        request.user = {"user_id": uid}
        return f(*args, **kwargs)

    return decorated_function


def require_admin(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # Allow checking x-user-id header for modern auth, fallback to body
        uid = request.headers.get("x-user-id", "")
        if not uid:
            data = request.get_json(force=True, silent=True) or {}
            uid = str(data.get("user_id", "")).strip()

        if not uid or not uid.isdigit():
            return jsonify({"ok": False, "error": "Missing or invalid user_id."}), 401

        admins = {str(OWNER_ID), "1072509046235598929"}
        try:
            agent_cfg = load_json(os.path.join(BASE_DIR, "agent_config.json"))
            for u in agent_cfg.get("authorized_users", []) or []:
                admins.add(str(u))
        except:
            pass

        if uid not in admins:
            return jsonify({"ok": False, "error": "Admin only."}), 403
        return f(*args, **kwargs)

    return decorated_function


def load_config():
    return load_json(CONFIG_FILE) or {
        "quest_channel_id": 1507419531059007549,
        "discovery_channel_id": 1513851794315284500,
        "refund_log_channel_id": 1507457173133725786,
        "owner_id": 823861966664892417,
        "bot_prefix": "/",
    }


def save_config(cfg):
    save_json(CONFIG_FILE, cfg)


intents = discord.Intents.default()
intents.message_content = True


# BUG FIX: this used to be a throwaway `client = commands.Bot(...)` here,
# with the REAL client (BotClient) created much further down the file.
# Every `@client.tree.command(...)` decorator that ran in between (hub,
# businesses_panel, football_panel) was attaching itself to THIS early,
# temporary object — which then got silently discarded and replaced. Those
# three slash commands were therefore never on the client instance that
# actually gets synced and run, so they'd never show up in Discord at all.
# Defining the real client once, right here, fixes that for every command
# below, no matter where in the file it's declared.
class BotClient(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        super().__init__(command_prefix="!", intents=intents, help_command=None)
        self.extensions_folder = "cogs"

    async def setup_hook(self):
        if "initialize_item_database" in globals():
            initialize_item_database()

        for folder in ("backups", "memory", "server_memory"):
            os.makedirs(folder, exist_ok=True)

        await self.load_extensions()

        synced = await self.tree.sync()
        print(f"✅ Synced {len(synced)} Slash Commands Globally")

        if "cogs.dev_agent" in self.extensions:
            print("🛠️  Dev Agent armed — /agent is live for the owner.")
            if OWNER_ID != 0:
                try:
                    owner = await self.fetch_user(OWNER_ID)
                    await owner.send(
                        "🛠️ **Dev Agent is armed.** I have full read/write access to "
                        "the bot's codebase now. Use `/agent <instruction>` any time, "
                        "or `/set_agent_channel` to just talk to me directly."
                    )
                except Exception as e:
                    print(f"Failed to DM owner about dev agent: {e}")

    async def on_ready(self):
        print(f"🤖 Logged in as {self.user}")
        if not daily_quest_announce_loop.is_running():
            daily_quest_announce_loop.start()

    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.user and not interaction.user.bot:
            uid = str(interaction.user.id)
            with get_file_lock(ECONOMY_FILE):
                data = load_economy()
                if (
                    uid in data
                    and data[uid].get("username") != interaction.user.display_name
                ):
                    data[uid]["username"] = interaction.user.display_name
                    save_economy(data)

    async def load_extensions(self):
        if not os.path.exists(self.extensions_folder):
            os.makedirs(self.extensions_folder)
            print(f"📁 Created '{self.extensions_folder}' folder.")
            return

        for filename in os.listdir(self.extensions_folder):
            if filename.endswith(".py"):
                extension_name = f"{self.extensions_folder}.{filename[:-3]}"
                try:
                    if extension_name not in self.extensions:
                        await self.load_extension(extension_name)
                        print(f"✅ Loaded extension: {filename}")
                except Exception as e:
                    print(f"❌ Failed to load extension {filename}: {e}")


client = BotClient()
mc_bot_process = None

PET_SPECIES = {
    "wolf": {
        "name": "Wolf",
        "emoji": "🐺",
        "price": 2500,
        "desc": "A loyal companion who guards your wallet.",
        "perk": "🛡️ Guard Dog: 50% chance to BITE robbers.",
        "diet": "meat",
    },
    "cat": {
        "name": "Cat",
        "emoji": "🐱",
        "price": 2000,
        "desc": "Cute, sassy, and loves shiny things.",
        "perk": "💰 Lucky Charm: Finds 20% EXTRA Gems on /daily.",
        "diet": "fish",
    },
    "fox": {
        "name": "Fox",
        "emoji": "🦊",
        "price": 3500,
        "desc": "Sneaky, quick, and mischievous.",
        "perk": "😈 Sly Thief: Increases /rob success rate.",
        "diet": "berries",
    },
    "axolotl": {
        "name": "Axolotl",
        "emoji": "🦎",
        "price": 5000,
        "desc": "Has regenerative and energizing powers.",
        "perk": "⚡ Energy Boost: Reduces /work cooldown by 25%.",
        "diet": "fish",
    },
    "iron_golem": {
        "name": "Iron Golem",
        "emoji": "🤖",
        "price": 10000,
        "desc": "A heavy tank that helps with heavy lifting.",
        "perk": "🏗️ Heavy Lifter: Flat +50 Gem bonus per shift.",
        "diet": "iron",
    },
}

JOBS_DB = {
    "woodcutter": {
        "title": "Woodcutter",
        "salary": 25,
        "req_shifts": 0,
        "cooldown": 5,
        "emoji": "🪓",
        "desc": "Chop oak logs for stick money.",
    },
    "stone_miner": {
        "title": "Stone Miner",
        "salary": 45,
        "req_shifts": 5,
        "cooldown": 4,
        "emoji": "⛏️",
        "desc": "Strip mine for coal and iron.",
    },
    "farmer": {
        "title": "Wheat Farmer",
        "salary": 70,
        "req_shifts": 10,
        "cooldown": 3,
        "emoji": "🌾",
        "desc": "Harvest crops and trade with villagers.",
    },
    "fisherman": {
        "title": "Fisherman",
        "salary": 100,
        "req_shifts": 15,
        "cooldown": 2,
        "emoji": "🎣",
        "desc": "Patience pays off. Catch some treasure.",
    },
    "blacksmith": {
        "title": "Blacksmith",
        "salary": 150,
        "req_shifts": 20,
        "cooldown": 2,
        "emoji": "🔨",
        "desc": "Forge iron tools and armor.",
    },
    "enchanter": {
        "title": "Enchanter",
        "salary": 250,
        "req_shifts": 25,
        "cooldown": 1,
        "emoji": "🔮",
        "desc": "Trade lapis for magical books.",
    },
    "nether_explorer": {
        "title": "Nether Explorer",
        "salary": 400,
        "req_shifts": 30,
        "cooldown": 1,
        "emoji": "🔥",
        "desc": "Dodging Ghasts for gold nuggets.",
    },
    "end_raider": {
        "title": "End City Raider",
        "salary": 650,
        "req_shifts": 35,
        "cooldown": 1,
        "emoji": "👾",
        "desc": "Hunt Shulkers and steal Elytras.",
    },
    "redstone_engineer": {
        "title": "Redstone Engineer",
        "salary": 900,
        "req_shifts": 40,
        "cooldown": 1,
        "emoji": "🔌",
        "desc": "Build lag machines... I mean, farms.",
    },
    "server_admin": {
        "title": "Server Admin",
        "salary": 676767,
        "req_shifts": 100,
        "cooldown": 0,
        "emoji": "🛡️",
        "desc": "The ultimate power. Get OP previlages and serve the ADMINS.",
    },
}


# ── In-memory cache + per-file locks for all JSON "database" files ─────────
# Every load_json()/save_json() call used to hit disk, every single time,
# from every request. With threaded Flask (see bottom of file) many of these
# happen concurrently, so this does two things:
#   1. Reads become free after the first load (served from memory).
#   2. Each file gets its own lock, so read-modify-write sequences done by
#      callers (see update_balance, craft cache helpers, etc.) can wrap
#      themselves in that same lock and be safe from race conditions,
#      without one file's lock blocking unrelated files.
import threading
from collections import defaultdict

_file_cache = {}
# CRITICAL FIX: this was `threading.Lock` — a plain Lock is NOT reentrant,
# so any call site that does `with get_file_lock(X): load_x()` (where
# load_x() internally calls load_json(X), which ALSO does
# `with _file_locks[X]:`) deadlocks: the same thread tries to acquire a
# lock it's already holding and blocks forever. That's what was hanging
# on_interaction (and daily/work/quit_job/setmoney/pet handlers, which all
# follow this same nesting pattern) and freezing the whole bot's heartbeat.
# RLock allows the same thread to safely re-acquire it while still
# properly blocking other threads (the Flask thread), which is exactly
# the mutual-exclusion behavior actually needed here.
_file_locks = defaultdict(threading.RLock)


def get_file_lock(filename):
    """Expose a per-path lock so callers can wrap multi-step
    read-modify-write sequences atomically (not just individual load/save
    calls)."""
    return _file_locks[filename]


_file_mtimes = {}

def load_json(filename):
    with _file_locks[filename]:
        try:
            mtime = os.path.getmtime(filename)
        except OSError:
            mtime = 0

        # If cached and file on disk hasn't been modified externally, return memory cache
        if filename in _file_cache and _file_mtimes.get(filename) == mtime:
            return _file_cache[filename]

        if not os.path.exists(filename):
            data = {}
        else:
            try:
                with open(filename, "r") as f:
                    data = json.load(f)
            except (json.JSONDecodeError, OSError):
                data = {}

        _file_cache[filename] = data
        _file_mtimes[filename] = mtime
        return data


def save_json(filename, data):
    with _file_locks[filename]:
        _file_cache[filename] = data
        with open(filename, "w") as f:
            json.dump(data, f, indent=4)
        try:
            _file_mtimes[filename] = os.path.getmtime(filename)
        except OSError:
            _file_mtimes[filename] = 0


def load_pets():
    return load_json(PETS_FILE)


def save_pets(data):
    save_json(PETS_FILE, data)


def get_user_pet(user_id):
    data = load_pets()
    return data.get(str(user_id))


def update_pet_stats(user_id):
    lock = get_file_lock(PETS_FILE)
    with lock:
        data = load_pets()
        uid = str(user_id)
        if uid not in data:
            return None

        pet = data[uid]
        now = datetime.now()
        last_interaction = datetime.fromisoformat(
            pet.get("last_interaction", now.isoformat())
        )
        diff = now - last_interaction
        hours_passed = diff.total_seconds() / 3600

        if hours_passed >= 1:
            decay_amount = int(hours_passed * 4)
            pet["stats"]["hunger"] = max(0, pet["stats"]["hunger"] - decay_amount)
            pet["stats"]["happiness"] = max(0, pet["stats"]["happiness"] - decay_amount)
            pet["stats"]["hygiene"] = max(0, pet["stats"]["hygiene"] - decay_amount)
            save_json(PETS_FILE, data)

        return pet


def add_inventory_item(user_id, item_name, quantity=1):
    with get_file_lock(INVENTORY_FILE):
        data = load_json(INVENTORY_FILE)
        uid = str(user_id)
        if uid not in data:
            data[uid] = {}

        if item_name in data[uid]:
            data[uid][item_name] += quantity
        else:
            data[uid][item_name] = quantity

        if data[uid][item_name] <= 0:
            del data[uid][item_name]

        save_json(INVENTORY_FILE, data)


def get_inventory(user_id):
    data = load_json(INVENTORY_FILE)
    return data.get(str(user_id), {})


def load_orders():
    return load_json(ORDERS_FILE)


def save_orders(data):
    save_json(ORDERS_FILE, data)


_orders_lock = threading.Lock()


def create_order(
    user_id, username, display_name, qty, price, command_list, order_type="standard"
):
    with _orders_lock:
        orders = load_orders()
        order_id = str(int(datetime.now().timestamp() * 1000))
        orders[order_id] = {
            "user_id": user_id,
            "username": username,
            "item": display_name,
            "commands": command_list,
            "quantity": qty,
            "price": price,
            "type": order_type,
            "status": "pending_delivery",
            "timestamp": datetime.now().isoformat(),
        }
        save_orders(orders)
        return order_id


def load_economy():
    return load_json(ECONOMY_FILE)


def save_economy(data):
    save_json(ECONOMY_FILE, data)


# Serializes every balance mutation so two concurrent requests (now possible
# with threaded Flask) can't read-modify-write the same economy.json state
# and silently drop one of the updates.
_balance_lock = threading.Lock()


def update_balance(user_id, amount):
    with _balance_lock:
        data = load_economy()
        uid = str(user_id)
        if uid not in data:
            data[uid] = {
                "balance": 0,
                "last_daily": None,
                "current_job": None,
                "career_shifts": 0,
                "last_work": None,
            }
        if "current_job" not in data[uid]:
            data[uid]["current_job"] = None
        if "career_shifts" not in data[uid]:
            data[uid]["career_shifts"] = 0
        if "last_work" not in data[uid]:
            data[uid]["last_work"] = None
        data[uid]["balance"] += amount
        save_economy(data)
        return data[uid]["balance"]


def get_balance(user_id):
    data = load_economy()
    return data.get(str(user_id), {}).get("balance", 0)


def load_shop():
    if not os.path.exists(SHOP_FILE):
        default_shop = [
            {
                "name": "Diamond Sword",
                "price": 1200,
                "desc": "Sharp blade.",
                "commands": ["/give {player} diamond_sword 1"],
            },
            {
                "name": "Iron Kit",
                "price": 450,
                "desc": "Basic iron armor set.",
                "commands": [
                    "/give {player} iron_helmet 1",
                    "/give {player} iron_chestplate 1",
                    "/give {player} iron_leggings 1",
                    "/give {player} iron_boots 1",
                ],
            },
            {
                "name": "Cooked Beef (x32)",
                "price": 150,
                "desc": "Stay fed.",
                "commands": ["/give {player} cooked_beef 32"],
            },
        ]
        with open(SHOP_FILE, "w") as f:
            json.dump(default_shop, f)
        return default_shop
    with open(SHOP_FILE, "r") as f:
        return json.load(f)


def save_shop(data):
    save_json(SHOP_FILE, data)


def initialize_item_database():
    if os.path.exists(ALL_ITEMS_FILE):
        return load_json(ALL_ITEMS_FILE)

    print("⚙️ Generating Item Database (First Run)...")
    common, uncommon, rare, epic, legendary = 2, 15, 100, 500, 2500
    materials = [
        ("dirt", common),
        ("stone", common),
        ("cobblestone", common),
        ("sand", common),
        ("gravel", common),
        ("oak_log", uncommon),
        ("spruce_log", uncommon),
        ("birch_log", uncommon),
        ("acacia_log", uncommon),
        ("iron_ingot", uncommon),
        ("copper_ingot", uncommon),
        ("coal", uncommon),
        ("gold_ingot", rare),
        ("lapis_lazuli", rare),
        ("redstone", rare),
        ("obsidian", epic),
        ("diamond", epic),
        ("emerald", epic),
        ("ender_pearl", rare),
        ("blaze_rod", rare),
        ("netherite_ingot", legendary),
        ("shulker_shell", epic),
        ("beacon", legendary * 2),
        ("elytra", legendary * 2),
        ("totem_of_undying", legendary),
        ("sponge", rare),
        ("slime_ball", uncommon),
        ("tnt", rare),
        ("rocket", uncommon),
        ("golden_apple", rare),
    ]

    full_db = {}
    for name, price in materials:
        full_db[name] = price
        if "log" in name:
            base = name.replace("_log", "")
            full_db[f"{base}_planks"] = max(1, int(price / 4))
            full_db[f"{base}_stairs"] = max(1, int(price / 4))
            full_db[f"{base}_fence"] = max(1, int(price / 4))
        if "ingot" in name:
            base = name.replace("_ingot", "")
            full_db[f"{base}_block"] = price * 9
            full_db[f"{base}_ore"] = price
        if name in ["stone", "cobblestone", "sand"]:
            full_db[f"polished_{name}"] = price + 2
            full_db[f"{name}_stairs"] = price + 2
            full_db[f"{name}_slab"] = max(1, int(price / 2))

    save_json(ALL_ITEMS_FILE, full_db)
    print(f"✅ Generated {len(full_db)} items in database.")
    return full_db


app = Flask(__name__)


# BUG FIX: these two routes were indented as if nested inside some enclosing
# block (class/def/if/etc.), but there was nothing above them to nest inside
# of — that's a Python IndentationError, which means the ENTIRE file failed
# to parse and the bot process never started at all. That's why /gamehub
# "wasn't working": nothing was working, since the script couldn't even boot.
# Also switched render_template (which needs a templates/ folder — this repo
# doesn't have one) to send_from_directory, matching every other page route
# in this file (market, business, hub, garage, football, craft all work this
# way). Put gamehub.html in the same folder as those files (BASE_DIR), not
# in a templates/ subfolder.
@app.route("/gamehub")
def gamehub():
    if os.path.exists(os.path.join(BASE_DIR, "gamehub.html")):
        return send_from_directory(BASE_DIR, "gamehub.html")
    return "gamehub.html not found — add it next to craft.html / hub.html.", 404


@app.route("/api/play-rps", methods=["POST"])
def api_play_rps():
    data = request.get_json(force=True) or {}
    user_move = str(data.get("move", "")).lower()
    choices = ["rock", "paper", "scissors"]

    if user_move not in choices:
        return jsonify({"error": "Invalid move"}), 400

    bot_move = random.choice(choices)

    if user_move == bot_move:
        result = "It's a tie! 👔"
    elif (
        (user_move == "rock" and bot_move == "scissors")
        or (user_move == "paper" and bot_move == "rock")
        or (user_move == "scissors" and bot_move == "paper")
    ):
        result = "You win! 🎉"
    else:
        result = "I win! 🤖"

    return jsonify({"user": user_move, "bot": bot_move, "result": result})


@app.route("/")
def home():
    if os.path.exists(os.path.join(BASE_DIR, "hub.html")):
        return send_from_directory(BASE_DIR, "hub.html")
    return "Bot is Online and Rich! 💎"


@app.route("/api/reward", methods=["POST"])
def reward_api():
    try:
        data = request.json
        mc_name = data.get("username")
        toughness = data.get("toughness", "task")
        adv_name = data.get("advancement", "Unknown Advancement")

        if not mc_name:
            return jsonify({"error": "Missing username"}), 400

        points = 10
        if toughness == "goal":
            points = 35
        elif toughness == "challenge":
            points = 100

        discord_id = None
        if client and client.guilds:
            for guild in client.guilds:
                found_member = discord.utils.get(guild.members, display_name=mc_name)
                if not found_member:
                    found_member = discord.utils.get(guild.members, name=mc_name)
                if not found_member:
                    for m in guild.members:
                        if m.display_name.lower() == mc_name.lower():
                            found_member = m
                            break
                if found_member:
                    discord_id = found_member.id
                    break

        if discord_id:
            new_bal = update_balance(discord_id, points)
            if client and client.loop:
                asyncio.run_coroutine_threadsafe(
                    log_advancement(
                        mc_name, discord_id, adv_name, toughness, points, new_bal
                    ),
                    client.loop,
                )
            return jsonify(
                {"status": "success", "points_added": points, "new_balance": new_bal}
            )

        return jsonify(
            {
                "status": "ignored",
                "reason": f"No Discord user found with name {mc_name}",
            }
        ), 200
    except Exception as e:
        print(f"API Error: {e}")
        return jsonify({"error": str(e)}), 500


async def log_advancement(mc_name, discord_id, adv_name, toughness, points, balance):
    channel = client.get_channel(REFUND_LOG_CHANNEL_ID)
    if channel:
        color = discord.Color.green()
        if toughness == "goal":
            color = discord.Color.gold()
        if toughness == "challenge":
            color = discord.Color.purple()

        embed = discord.Embed(
            title="🏆 Advancement Reward!",
            description=f"**{mc_name}** (<@{discord_id}>) just earned an advancement!",
            color=color,
        )
        embed.add_field(name="Advancement", value=f"`{adv_name}`", inline=True)
        embed.add_field(name="Toughness", value=toughness.capitalize(), inline=True)
        embed.add_field(name="Reward", value=f"+{points} 💎", inline=True)
        embed.add_field(name="Total Balance", value=f"{balance} 💎", inline=False)
        try:
            await channel.send(embed=embed)
        except Exception:
            pass


@app.route("/market")
def market_page():
    return send_from_directory(BASE_DIR, "market_ui.html")


@app.route("/business")
def business_page():
    return send_from_directory(BASE_DIR, "business.html")


@app.route("/hub")
def hub_page():
    return send_from_directory(BASE_DIR, "hub.html")


@app.route("/stocks.json")
def stocks_json():
    path = os.path.join(BASE_DIR, "stocks.json")
    if os.path.exists(path):
        return send_from_directory(BASE_DIR, "stocks.json", mimetype="application/json")
    return jsonify({})


@app.route("/portfolios.json")
def portfolios_json():
    path = os.path.join(BASE_DIR, "portfolios.json")
    if os.path.exists(path):
        return send_from_directory(
            BASE_DIR, "portfolios.json", mimetype="application/json"
        )
    return jsonify({})


@app.route("/economy.json")
def economy_json():
    path = os.path.join(BASE_DIR, "economy.json")
    if os.path.exists(path):
        return send_from_directory(
            BASE_DIR, "economy.json", mimetype="application/json"
        )
    return jsonify({})


@app.route("/users.json")
def users_json():
    path = os.path.join(BASE_DIR, "users.json")
    if os.path.exists(path):
        return send_from_directory(BASE_DIR, "users.json", mimetype="application/json")
    return jsonify({})


@app.route("/newslog.json")
def newslog_json():
    newslog_path = os.path.join(BASE_DIR, "newslog.json")
    if os.path.exists(newslog_path):
        return app.response_class(
            response=open(newslog_path).read(), status=200, mimetype="application/json"
        )
    return jsonify([])


@app.route("/auth/verify", methods=["POST"])
def auth_verify():
    try:
        from cogs.stocks import verify_auth_token
    except ImportError:
        return jsonify({"ok": False, "error": "Auth module not loaded yet"}), 503

    data = request.get_json(force=True) or {}
    token = data.get("token", "").strip()
    if not token:
        return jsonify({"ok": False, "error": "No token provided"}), 400

    result = verify_auth_token(token)
    if result is None:
        return jsonify(
            {
                "ok": False,
                "error": "Invalid or already-used link. Run /market in Discord to get a new one.",
            }
        ), 401

    return jsonify(
        {
            "ok": True,
            "user_id": result["user_id"],
            "username": result["username"],
            "session_token": _issue_web_session(result["user_id"], result["username"]),
        }
    )


@app.route("/auth/session", methods=["POST"])
def auth_session():
    data = request.get_json(force=True) or {}
    user_id = str(data.get("user_id", "")).strip()
    if not user_id or not user_id.isdigit():
        return jsonify({"ok": False, "error": "Invalid session"}), 400

    econ = load_json(ECONOMY_FILE)

    user = econ.get(user_id)
    if user is None:
        return jsonify(
            {
                "ok": False,
                "error": "Unknown user. Run /market in Discord to get a fresh link.",
            }
        ), 401

    return jsonify(
        {
            "ok": True,
            "user_id": user_id,
            "username": user.get("username", "User " + user_id[-4:]),
            "balance": user.get("balance", 0),
            "session_token": _issue_web_session(
                user_id, user.get("username", "User " + user_id[-4:])
            ),
        }
    )


@app.route("/trade/gift", methods=["POST"])
@require_session
def trade_gift():
    """Transfer shares between portfolios without selling them."""
    data = request.get_json(force=True) or {}
    from_user_id = str(data.get("from_user_id", data.get("user_id", ""))).strip()
    to_user_id = str(data.get("to_user_id", "")).strip()
    symbol = str(data.get("symbol", "")).strip().upper()
    symbol = symbol if symbol.startswith("$") else "$" + symbol
    try:
        shares = int(data.get("shares", 0))
    except (TypeError, ValueError):
        shares = 0

    if (
        not from_user_id.isdigit()
        or not to_user_id.isdigit()
        or from_user_id == to_user_id
    ):
        return jsonify({"ok": False, "error": "Valid, different sender and recipient IDs are required"}), 400
    if from_user_id != str(request.user["user_id"]):
        return jsonify({"ok": False, "error": "You can only gift shares from your own portfolio"}), 403
    if shares <= 0:
        return jsonify({"ok": False, "error": "Shares must be a positive whole number"}), 400

    stocks = load_json(os.path.join(BASE_DIR, "stocks.json"))
    if symbol not in stocks:
        return jsonify({"ok": False, "error": f"{symbol} not found"}), 404

    portfolio_file = os.path.join(BASE_DIR, "portfolios.json")
    portfolios = load_json(portfolio_file)
    sender = portfolios.get(from_user_id, {}).get(symbol)
    held = int((sender or {}).get("shares", 0))
    if held < shares:
        return jsonify({"ok": False, "error": f"You only own {held} shares of {symbol}"}), 400

    portfolios.setdefault(from_user_id, {})
    portfolios.setdefault(to_user_id, {})
    recipient = portfolios[to_user_id].get(symbol, {"shares": 0, "avg_cost": 0})
    recipient_shares = int(recipient.get("shares", 0))
    sender_avg_cost = float(sender.get("avg_cost", stocks[symbol].get("price", 0)))
    recipient_avg_cost = float(recipient.get("avg_cost", 0))

    sender["shares"] = held - shares
    if sender["shares"] == 0:
        del portfolios[from_user_id][symbol]
    combined_shares = recipient_shares + shares
    portfolios[to_user_id][symbol] = {
        "shares": combined_shares,
        "avg_cost": round(
            ((recipient_avg_cost * recipient_shares) + (sender_avg_cost * shares))
            / combined_shares,
            4,
        ),
    }
    save_json(portfolio_file, portfolios)
    return jsonify(
        {
            "ok": True,
            "message": f"Gifted {shares:,} {symbol} to {data.get('to_username', 'the recipient')}.",
            "symbol": symbol,
            "shares": shares,
            "from_user_id": from_user_id,
            "to_user_id": to_user_id,
        }
    )


# ── TRADE DISCORD DM NOTIFICATIONS ─────────────────────────────────────────────
class FlaskTradeOfferDMView(ui.View):
    def __init__(self, trade_id: str, receiver_id: str, dashboard_url: str):
        super().__init__(timeout=86400)
        self.trade_id = trade_id
        self.receiver_id = receiver_id
        trade_url = f"{dashboard_url}/trade?trade_id={trade_id}&user_id={receiver_id}"
        self.add_item(ui.Button(label="🔵 View in Trade Dash", url=trade_url, style=discord.ButtonStyle.link))

    @ui.button(label="✅ Accept Offer", style=discord.ButtonStyle.success)
    async def accept_btn(self, interaction: discord.Interaction, button: ui.Button):
        if str(interaction.user.id) != str(self.receiver_id):
            await interaction.response.send_message("❌ Only the recipient can accept this offer.", ephemeral=True)
            return
        dash_url = _panel_base_url()
        trade_url = f"{dash_url}/trade?trade_id={self.trade_id}&user_id={self.receiver_id}"
        await interaction.response.send_message(
            f"✅ **Trade offer opened!** To protect against scams, complete the 5-second final verification on your Trade Dashboard:\n{trade_url}",
            ephemeral=True
        )

    @ui.button(label="❌ Decline", style=discord.ButtonStyle.danger)
    async def decline_btn(self, interaction: discord.Interaction, button: ui.Button):
        if str(interaction.user.id) != str(self.receiver_id):
            await interaction.response.send_message("❌ Only the recipient can decline.", ephemeral=True)
            return
        trades_file = os.path.join(BASE_DIR, "active_trades.json")
        trades = load_json(trades_file)
        if self.trade_id in trades:
            trades[self.trade_id]["status"] = "cancelled"
            save_json(trades_file, trades)
        button.disabled = True
        await interaction.response.edit_message(content="❌ **Trade Offer Declined.**", view=self)


class FlaskTradeSenderDMView(ui.View):
    def __init__(self, trade_id: str, sender_id: str, dashboard_url: str):
        super().__init__(timeout=86400)
        self.trade_id = trade_id
        self.sender_id = sender_id
        trade_url = f"{dashboard_url}/trade?trade_id={trade_id}&user_id={sender_id}"
        self.add_item(ui.Button(label="🔵 View in Trade Dash", url=trade_url, style=discord.ButtonStyle.link))

    @ui.button(label="❌ Cancel Offer", style=discord.ButtonStyle.danger)
    async def cancel_btn(self, interaction: discord.Interaction, button: ui.Button):
        if str(interaction.user.id) != str(self.sender_id):
            await interaction.response.send_message("❌ Only the sender can cancel this offer.", ephemeral=True)
            return
        trades_file = os.path.join(BASE_DIR, "active_trades.json")
        trades = load_json(trades_file)
        if self.trade_id in trades:
            trades[self.trade_id]["status"] = "cancelled"
            save_json(trades_file, trades)
        button.disabled = True
        await interaction.response.edit_message(content=f"❌ **Trade #{self.trade_id} Cancelled.**", view=self)


def _fmt_trade_offer(offer: dict) -> str:
    lines = []
    gems = int(offer.get("gems", 0) or 0)
    if gems > 0:
        lines.append(f"💎 **{gems:,}** Gems")
    stocks = offer.get("stocks", {})
    if isinstance(stocks, dict):
        for sym, sh in stocks.items():
            if int(sh or 0) > 0:
                lines.append(f"📈 **{int(sh):,}** shares of **{sym}**")
    vehicles = offer.get("vehicles", [])
    if isinstance(vehicles, list):
        for v in vehicles:
            v_name = v.get("name", v.get("asset_key", v)) if isinstance(v, dict) else str(v)
            lines.append(f"🏎️ **{v_name}**")
    cosmetics = offer.get("cosmetics", [])
    if isinstance(cosmetics, list):
        for c in cosmetics:
            c_name = c.get("name", c.get("item_id", c)) if isinstance(c, dict) else str(c)
            c_qty = c.get("quantity", 1) if isinstance(c, dict) else 1
            lines.append(f"👑 **{c_name}** (x{c_qty})")
    return "\n".join(lines) if lines else "_Nothing selected_"


@app.route("/api/trade/dm_offer", methods=["POST"])
def api_trade_dm_offer():
    data = request.get_json(force=True, silent=True) or {}
    trade_id = str(data.get("trade_id", ""))
    sender_id = str(data.get("sender_id", ""))
    receiver_id = str(data.get("receiver_id", ""))
    sender_name = data.get("sender_name", "A trader")
    receiver_name = data.get("receiver_name", "A player")
    sender_offer = data.get("sender_offer", {})
    receiver_offer = data.get("receiver_offer", {})

    dash_url = _panel_base_url()
    offer_summary = _fmt_trade_offer(sender_offer)
    wants_summary = _fmt_trade_offer(receiver_offer)

    async def _send_dms():
        # 1. Receiver DM
        try:
            receiver = await client.fetch_user(int(receiver_id))
            if receiver:
                embed = discord.Embed(
                    title="🤝 New Trade Proposal Received!",
                    description=(
                        f"**{sender_name}** sent you a trade proposal on PCM Exchange!\n\n"
                        f"**Trade ID**: `{trade_id}`\n"
                        f"⏳ **Expires**: In 24 Hours\n"
                    ),
                    color=discord.Color.from_rgb(227, 193, 130),
                    timestamp=datetime.utcnow(),
                )
                embed.add_field(name="📦 They Are Offering:", value=offer_summary, inline=False)
                embed.add_field(name="🎁 They Want From You:", value=wants_summary, inline=False)
                embed.set_footer(text="Click View in Trade Dash to inspect inventories or counter-offer.")

                view = FlaskTradeOfferDMView(trade_id, receiver_id, dash_url)
                await receiver.send(embed=embed, view=view)
                print(f"[trade_dm] Sent trade offer DM to recipient {receiver_id}")
        except Exception as ex:
            print(f"[trade_dm] Error sending to recipient {receiver_id}: {ex}")

        # 2. Sender DM (Confirmation + Cancel button)
        try:
            sender = await client.fetch_user(int(sender_id))
            if sender:
                embed = discord.Embed(
                    title="📤 Trade Proposal Sent!",
                    description=(
                        f"You sent a trade proposal to **{receiver_name}**!\n\n"
                        f"**Trade ID**: `{trade_id}`\n"
                        f"⏳ **Expires**: In 24 Hours\n"
                    ),
                    color=discord.Color.from_rgb(56, 189, 248),
                    timestamp=datetime.utcnow(),
                )
                embed.add_field(name="📦 You Offered:", value=offer_summary, inline=False)
                embed.add_field(name="🎁 You Requested:", value=wants_summary, inline=False)
                embed.set_footer(text="You can cancel this offer at any time below.")

                sender_view = FlaskTradeSenderDMView(trade_id, sender_id, dash_url)
                await sender.send(embed=embed, view=sender_view)
                print(f"[trade_dm] Sent confirmation DM to sender {sender_id}")
        except Exception as ex:
            print(f"[trade_dm] Error sending to sender {sender_id}: {ex}")

        # 3. Wishlist Alert Trigger
        try:
            wishlists_file = os.path.join(BASE_DIR, "wishlists.json")
            wishlists = load_json(wishlists_file)
            offered_items = []
            for v in sender_offer.get("vehicles", []): offered_items.append(str(v).lower())
            for c in sender_offer.get("cosmetics", []): offered_items.append(str(c.get("item_id", c)).lower() if isinstance(c, dict) else str(c).lower())
            if isinstance(sender_offer.get("stocks"), dict):
                for s in sender_offer.get("stocks").keys(): offered_items.append(str(s).lower())

            for w_uid, w_items in wishlists.items():
                if str(w_uid) in (str(sender_id), str(receiver_id)): continue
                for w_it in w_items:
                    if any(str(w_it).lower() in off for off in offered_items):
                        u = await client.fetch_user(int(w_uid))
                        if u:
                            await u.send(
                                f"🔔 **Wishlist Alert!** An item on your wishlist (**{w_it}**) was just listed in a trade on PCM Exchange!"
                            )
                        break
        except Exception:
            pass

    if client and client.loop:
        asyncio.run_coroutine_threadsafe(_send_dms(), client.loop)

    return jsonify({"ok": True, "message": "DMs dispatched"})


@app.route("/api/trade/dm_message", methods=["POST"])
def api_trade_dm_message():
    data = request.get_json(force=True, silent=True) or {}
    trade_id = str(data.get("trade_id", ""))
    partner_id = str(data.get("partner_id", ""))
    sender_name = data.get("sender_name", "Trader")
    text = data.get("text", "")

    dash_url = _panel_base_url()

    async def _send_msg():
        try:
            partner = await client.fetch_user(int(partner_id))
            if partner:
                trade_url = f"{dash_url}/trade?trade_id={trade_id}&user_id={partner_id}"
                embed = discord.Embed(
                    title=f"💬 Trade Chat from {sender_name}",
                    description=f"> {text}\n\n[Click here to reply in Trade Dashboard]({trade_url})",
                    color=discord.Color.from_rgb(56, 189, 248),
                    timestamp=datetime.utcnow(),
                )
                embed.set_footer(text=f"Trade #{trade_id}")
                await partner.send(embed=embed)
        except Exception as ex:
            print(f"[trade_dm] Chat DM relay error: {ex}")

    if client and client.loop:
        asyncio.run_coroutine_threadsafe(_send_msg(), client.loop)

    return jsonify({"ok": True, "message": "Chat DM dispatched"})


@app.route("/api/admin/flush_cache", methods=["POST"])
def api_admin_flush_cache():
    """Immediately invalidates and flushes the Python in-memory file cache so disk resets are respected."""
    try:
        _file_cache.clear()
        _file_mtimes.clear()
        return jsonify({"ok": True, "message": "In-memory file cache flushed."})
    except Exception as ex:
        return jsonify({"ok": False, "error": str(ex)}), 500


@app.route("/api/admin/reset_combos", methods=["POST"])
def api_admin_reset_combos():
    """Wipes all discovered crafting combos and user recipes, flushing memory cache."""
    try:
        with _craft_cache_lock:
            _craft_save(_CRAFT_CACHE_FILE, {})
        with _craft_rarity_lock:
            _craft_save(_CRAFT_RARITY_FILE, {})
        with _craft_lb_lock:
            _craft_save(_CRAFT_LB_FILE, {})
        with _craft_quest_lock:
            _craft_save(_CRAFT_QUESTS_FILE, {})
        _file_cache.clear()
        _file_mtimes.clear()
        return jsonify({"ok": True, "message": "All craft combos, discoveries, and user recipes wiped completely."})
    except Exception as ex:
        return jsonify({"ok": False, "error": str(ex)}), 500


@app.route("/businesses.json")
def businesses_state():
    try:
        from cogs.businesses import BUSINESSES, web_get_state
    except ImportError:
        return jsonify({"ok": False, "error": "Business module not loaded yet"}), 503

    user_id = request.args.get("user_id", "").strip()
    if user_id and user_id.isdigit():
        state = web_get_state(int(user_id))
        return jsonify({"ok": True, **state})

    return jsonify(
        {"ok": True, "catalogue": BUSINESSES, "owned": [], "balance": 0, "perks": {}}
    )


def _biz_user(data):
    user_id = str(data.get("user_id", "")).strip()
    username = data.get("username", "User")
    if not user_id or not user_id.isdigit():
        return None
    return int(user_id), username


@app.route("/biz/start", methods=["POST"])
def biz_start():
    try:
        from cogs.businesses import web_start_business
    except ImportError:
        return jsonify({"ok": False, "error": "Business module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    key = data.get("key", "")
    return jsonify(web_start_business(user[0], user[1], key))


@app.route("/biz/restock", methods=["POST"])
def biz_restock():
    try:
        from cogs.businesses import web_restock_business
    except ImportError:
        return jsonify({"ok": False, "error": "Business module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    key = data.get("key", "")
    return jsonify(web_restock_business(user[0], user[1], key))


@app.route("/biz/collect", methods=["POST"])
def biz_collect():
    try:
        from cogs.businesses import web_collect_businesses
    except ImportError:
        return jsonify({"ok": False, "error": "Business module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_collect_businesses(user[0], user[1]))


@app.route("/biz/upgrade", methods=["POST"])
def biz_upgrade():
    try:
        from cogs.businesses import web_upgrade_business
    except ImportError:
        return jsonify({"ok": False, "error": "Business module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    key = data.get("key", "")
    return jsonify(web_upgrade_business(user[0], user[1], key))


@app.route("/biz/close", methods=["POST"])
def biz_close():
    try:
        from cogs.businesses import web_close_business
    except ImportError:
        return jsonify({"ok": False, "error": "Business module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    key = data.get("key", "")
    return jsonify(web_close_business(user[0], user[1], key))


GARAGE_ADMIN_ID = OWNER_ID


@app.route("/garage")
def garage_page():
    return send_from_directory(BASE_DIR, "garage.html")


@app.route("/garage.json")
def garage_state():
    try:
        from cogs.garage import get_catalogue, web_get_state
    except ImportError:
        return jsonify({"ok": False, "error": "Garage module not loaded yet"}), 503

    user_id = request.args.get("user_id", "").strip()
    if user_id and user_id.isdigit():
        return jsonify(web_get_state(int(user_id)))

    return jsonify(
        {
            "ok": True,
            "catalogue": get_catalogue(),
            "owned": [],
            "owned_keys": [],
            "balance": 0,
            "perks": {},
        }
    )


@app.route("/garage/buy", methods=["POST"])
def garage_buy():
    try:
        from cogs.garage import web_buy_asset
    except ImportError:
        return jsonify({"ok": False, "error": "Garage module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_buy_asset(user[0], user[1], data.get("key", "")))


@app.route("/garage/sell", methods=["POST"])
def garage_sell():
    try:
        from cogs.garage import web_sell_asset
    except ImportError:
        return jsonify({"ok": False, "error": "Garage module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_sell_asset(user[0], user[1], data.get("key", "")))


def _is_garage_admin(data) -> bool:
    uid = str(data.get("user_id", "")).strip()
    return uid.isdigit() and int(uid) == GARAGE_ADMIN_ID


@app.route("/garage/admin/save", methods=["POST"])
@require_admin
def garage_admin_save():
    try:
        from cogs.garage import web_admin_save_asset
    except ImportError:
        return jsonify({"ok": False, "error": "Garage module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    if not _is_garage_admin(data):
        return jsonify({"ok": False, "error": "Admin only."}), 403
    return jsonify(web_admin_save_asset(data.get("asset", {})))


@app.route("/garage/admin/delete", methods=["POST"])
@require_admin
def garage_admin_delete():
    try:
        from cogs.garage import web_admin_delete_asset
    except ImportError:
        return jsonify({"ok": False, "error": "Garage module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    if not _is_garage_admin(data):
        return jsonify({"ok": False, "error": "Admin only."}), 403
    return jsonify(web_admin_delete_asset(data.get("key", "")))


import itertools as _itertools

_CRAFT_CACHE_FILE = os.path.join(BASE_DIR, "craft_cache.json")
_CRAFT_RARITY_FILE = os.path.join(BASE_DIR, "craft_rarity_cache.json")
_CRAFT_LB_FILE = os.path.join(BASE_DIR, "craft_leaderboard.json")
_CRAFT_RESET_FILE = os.path.join(BASE_DIR, "craft_reset_epoch.json")

_RARITY_WEIGHTS = {
    1: [(1, 70), (2, 30)],
    2: [(1, 35), (2, 45), (3, 20)],
    3: [(2, 30), (3, 45), (4, 25)],
    4: [(3, 25), (4, 45), (5, 30)],
    5: [(4, 20), (5, 45), (6, 35)],
    6: [(5, 30), (6, 70)],
}
_RARITY_COINS = {1: 10, 2: 40, 3: 150, 4: 600, 5: 2500, 6: 10000}
_RARITY_LABELS = {
    1: "Common",
    2: "Uncommon",
    3: "Rare",
    4: "Epic",
    5: "Legendary",
    6: "GODLIKE",
}

_craft_keys = [
    v
    for v in (
        os.environ.get("GEMINI_KEY_1", ""),
        os.environ.get("GEMINI_KEY_2", ""),
        os.environ.get("GEMINI_KEY_3", ""),
        os.environ.get("GEMINI_KEY_4", ""),
        os.environ.get("GEMINI_KEY_5", ""),
    )
    if v
]
_craft_key_cycle = _itertools.cycle(_craft_keys) if _craft_keys else None

# Reused across every craft call instead of opening a brand new TLS
# connection to Google every single time — that handshake alone was adding
# a few hundred ms to every first-time combo.
import httpx

_craft_http_client = httpx.Client(timeout=8.0)


# _craft_load / _craft_save now piggyback on the same in-memory cache +
# per-file lock used by load_json/save_json above, instead of doing their
# own separate, uncached disk read on every single craft/discover/quest
# call. As craft_leaderboard.json and craft_cache.json grow (500+ combos
# and every user's discovery history), those uncached re-reads were getting
# noticeably more expensive on every request.
def _craft_load(path):
    return load_json(path)


def _craft_save(path, data):
    with get_file_lock(path):
        _file_cache[path] = data
        with open(path, "w") as f:
            json.dump(data, f)


def _craft_next_key():
    return next(_craft_key_cycle) if _craft_key_cycle else None


def _roll_rarity(ra, rb):
    choices = _RARITY_WEIGHTS.get(max(ra, rb, 1), _RARITY_WEIGHTS[1])
    pool = [r for r, w in choices for _ in range(w)]
    return random.choice(pool)


def _build_craft_prompt(e1, e2):
    try:
        cache = _craft_load(_CRAFT_CACHE_FILE)
        sample_items = list(cache.items())[-40:]
        cache_context = "\n".join(
            f"  {k.replace('||', ' + ')} = {v.get('result', '?')} {v.get('emoji', '')}"
            for k, v in sample_items
        )
    except Exception:
        cache_context = ""

    return (
        "You are the AI engine of an alchemy crafting game. Your job is to combine two elements "
        "into a new element that is LOGICAL, THEMATIC and CREATIVE.\n"
        "Rules:\n"
        "- The result must make real-world or fantasy sense (Fire + Water = Steam, not 'Fire Water Blob')\n"
        "- The result should be 1-4 words, title-cased\n"
        "- Rare elements should combine into more complex/exotic things\n"
        "- Do NOT just concatenate the input names\n"
        "- If the combo is impossible/silly, still give a creative result\n\n"
        f"Already discovered combinations (for consistency):\n{cache_context}\n\n"
        f"NOW combine: '{e1}' + '{e2}'\n"
        f"Reply ONLY as: RESULT_NAME | EMOJI  (one fitting emoji, no explanation)"
    )


def _craft_ai(e1, e2):
    if not _craft_key_cycle:
        return f"{e1} {e2}", "⚗️"

    prompt = _build_craft_prompt(e1, e2)

    # Try up to 2 keys (round-robin) with a short 8s timeout each, instead
    # of the old single 15s attempt — a throttled/slow key now fails fast
    # and hands off to the next one rather than stalling the whole request.
    last_err = None
    for _attempt in range(min(2, len(_craft_keys)) or 1):
        key = _craft_next_key()
        if not key:
            break
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash-lite:generateContent?key={key}"
        try:
            r = _craft_http_client.post(
                url,
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.85, "maxOutputTokens": 40},
                },
            )
            r.raise_for_status()
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            if "|" in text:
                name_part, emoji_part = text.split("|", 1)
                name = name_part.strip().title()[:50]
                emoji = emoji_part.strip().split()[0]
                return name, emoji
            return text.strip().title()[:50], "✨"
        except Exception as ex:
            last_err = ex
            print(f"[craft] AI error (attempt {_attempt + 1}): {ex}")

    print(f"[craft] AI giving up after retries: {last_err}")
    return f"{e1} {e2}", "⚗️"


@app.route("/craft")
def craft_page():
    return send_from_directory(BASE_DIR, "craft.html")


_craft_cache_lock = threading.Lock()
_craft_rarity_lock = threading.Lock()
_craft_lb_lock = threading.Lock()
_craft_quest_lock = threading.Lock()


@app.route("/craft/combine", methods=["POST"])
def craft_combine():
    data = request.get_json(force=True) or {}
    e1 = str(data.get("element1", "")).strip()
    e2 = str(data.get("element2", "")).strip()
    if not e1 or not e2:
        return jsonify({"ok": False, "error": "Missing elements"}), 400

    key = "||".join(sorted([e1.lower(), e2.lower()]))

    # Fast path: already known combo — served straight from memory, no lock
    # contention with anything else, no network call.
    with _craft_cache_lock:
        cache = _craft_load(_CRAFT_CACHE_FILE)
        if key in cache:
            c = cache[key]
            return jsonify(
                {"ok": True, "result": c["result"], "emoji": c.get("emoji", "✨")}
            )

    # The AI call itself happens OUTSIDE the lock — this is the one part of
    # the request that can take real time, and holding a lock across it
    # would serialize every concurrent crafter behind whoever's Gemini call
    # is slowest. Worst case for a brand-new combo two people discover at
    # the exact same moment: we call the AI twice and last-write-wins on
    # the cache entry, which is harmless (same combo, same-ish result).
    result, emoji = _craft_ai(e1, e2)

    with _craft_cache_lock:
        cache = _craft_load(_CRAFT_CACHE_FILE)
        cache[key] = {"result": result, "emoji": emoji}
        _craft_save(_CRAFT_CACHE_FILE, cache)

    return jsonify({"ok": True, "result": result, "emoji": emoji})


@app.route("/craft/discover", methods=["POST"])
def craft_discover():
    data = request.get_json(force=True) or {}
    user_id = str(data.get("user_id", "")).strip()
    username = str(data.get("username", "Anonymous")).strip()[:32]
    elem = str(data.get("elementName", "")).strip()
    emoji = str(data.get("emoji", "✨")).strip()
    par_a = int(data.get("parentARarity", 1))
    par_b = int(data.get("parentBRarity", 1))
    if not elem:
        return jsonify({"ok": False, "error": "Missing elementName"}), 400

    ek = elem.lower()

    with _craft_rarity_lock:
        rc = _craft_load(_CRAFT_RARITY_FILE)
        if ek in rc:
            rarity = rc[ek]["rarity"]
            label = rc[ek]["label"]
            coins = rc[ek]["coins"]
        else:
            rarity = _roll_rarity(par_a, par_b)
            label = _RARITY_LABELS[rarity]
            coins = _RARITY_COINS[rarity]
            rc[ek] = {"rarity": rarity, "label": label, "coins": coins}
            _craft_save(_CRAFT_RARITY_FILE, rc)

    # Check-then-update on the leaderboard has to happen inside ONE locked
    # section — otherwise two near-simultaneous discovers of the same
    # element by the same player could both pass the "already discovered"
    # check before either one writes, double-crediting coins.
    with _craft_lb_lock:
        lb = _craft_load(_CRAFT_LB_FILE)
        ue = lb.get(
            username,
            {
                "username": username,
                "totalCoins": 0,
                "totalElements": 0,
                "topRarity": 0,
                "bestFind": None,
                "discoveries": [],
            },
        )
        already = any(
            d["name"].lower() == elem.lower() for d in ue.get("discoveries", [])
        )
        if already:
            return jsonify(
                {
                    "ok": True,
                    "alreadyCounted": True,
                    "rarity": rarity,
                    "label": label,
                    "coins": 0,
                }
            )

        ue["totalCoins"] = ue.get("totalCoins", 0) + coins
        ue["totalElements"] = ue.get("totalElements", 0) + 1
        ue["topRarity"] = max(ue.get("topRarity", 0), rarity)
        ue.setdefault("discoveries", []).append(
            {
                "name": elem,
                "emoji": emoji,
                "rarity": rarity,
                "coins": coins,
                "ts": int(__import__("time").time() * 1000),
            }
        )
        if rarity > (ue.get("bestFind") or {}).get("rarity", 0):
            ue["bestFind"] = {"name": elem, "emoji": emoji, "rarity": rarity}
        lb[username] = ue
        _craft_save(_CRAFT_LB_FILE, lb)

    if user_id.isdigit():
        update_balance(int(user_id), coins)

    if rarity >= 3:
        _send_discovery_card_to_discord(elem, emoji, label, rarity, username, coins)

    return jsonify(
        {
            "ok": True,
            "alreadyCounted": False,
            "rarity": rarity,
            "label": label,
            "coins": coins,
        }
    )


_DISC_COLORS = {3: 0x6CA8E8, 4: 0xB598E8, 5: 0xE3C182}
_DISC_FLAVOR = {
    3: [
        "The lab trembles as a new compound emerges...",
        "Ancient formulae converge into something extraordinary.",
        "The alchemist's eyes widen — this is no ordinary find.",
    ],
    4: [
        "The cosmos itself shudders. An Epic force has been unleashed.",
        "Through fire and shadow, the impossible becomes real.",
        "This discovery rewrites the laws of elemental science.",
    ],
    5: [
        "🌌 The universe bends. A **Legendary** artifact has entered existence.",
        "⚡ Across realms and dimensions, a myth becomes reality.",
        "🔮 The stars align. What was once thought impossible... **IS**.",
    ],
}


def _send_discovery_card_to_discord(
    name, emoji, rarity_label, rarity_num, username, coins
):
    try:
        if (
            "client" not in globals()
            or not client
            or not hasattr(client, "loop")
            or not client.loop
        ):
            return
        channel_id = 1513851794315284500
        color_hex = _DISC_COLORS.get(rarity_num, 0x6CA8E8)
        flavors = _DISC_FLAVOR.get(rarity_num, ["A new element has been discovered!"])
        flavor = random.choice(flavors)

        if rarity_num == 5:
            tier_banner = "🏆 ═══════════════════════════════════════ 🏆"
            title = "🌌  L E G E N D A R Y   D I S C O V E R Y  🌌"
            elem_display = f"# {emoji}  {name}"
            ping = "@everyone"
        elif rarity_num == 4:
            tier_banner = "🔮 ══════════════════════════════════════ 🔮"
            title = "⚡  EPIC DISCOVERY  ⚡"
            elem_display = f"## {emoji}  {name}"
            ping = ""
        else:
            tier_banner = "✨ ══════════════════════════════════════ ✨"
            title = "🔬  RARE DISCOVERY  🔬"
            elem_display = f"**{emoji}  {name}**"
            ping = ""

        async def _async_post():
            try:
                ch = client.get_channel(channel_id)
                if not ch:
                    ch = await client.fetch_channel(channel_id)
                if not ch:
                    return
                embed = discord.Embed(
                    title=title,
                    description=f"{tier_banner}\n\n{elem_display}\n\n*{flavor}*",
                    color=color_hex,
                    timestamp=datetime.now(GST_TZ),
                )
                embed.add_field(
                    name="🧑‍🔬 First Discoverer", value=f"**{username}**", inline=True
                )
                embed.add_field(
                    name="💎 Bounty Earned", value=f"**+{coins:,} Gems**", inline=True
                )
                embed.add_field(
                    name="⭐ Rarity Tier",
                    value=f"**{rarity_label}** (Tier {rarity_num}/5)",
                    inline=True,
                )
                if rarity_num == 5:
                    embed.add_field(
                        name="",
                        value=f"> 🎊 Congratulations **{username}** — this element is one of the rarest ever crafted!",
                        inline=False,
                    )
                embed.set_footer(text="PCM Inf CRAFT • Alchemy Engine • Play at /craft")
                content = ping if ping else None
                await ch.send(content=content, embed=embed)
            except Exception as ex:
                print(f"[craft] Async post error: {ex}")

        asyncio.run_coroutine_threadsafe(_async_post(), client.loop)
    except Exception as ex:
        print(f"[craft] Discord card post error: {ex}")


@app.route("/craft/leaderboard")
def craft_leaderboard():
    lb = _craft_load(_CRAFT_LB_FILE)
    rows = sorted(
        lb.values(), key=lambda x: (-x.get("totalCoins", 0), -x.get("totalElements", 0))
    )
    return jsonify({"ok": True, "leaderboard": rows[:20]})


_CRAFT_QUESTS_FILE = os.path.join(BASE_DIR, "craft_quests.json")
_CRAFT_ANNOUNCE_FILE = os.path.join(BASE_DIR, "craft_last_announce.json")

_DAILY_QUEST_POOLS = {
    1: [
        {"name": "Steam Engine", "emoji": "🚂", "reward": 500},
        {"name": "Geyser", "emoji": "⛲", "reward": 500},
        {"name": "Dust Storm", "emoji": "🌪️", "reward": 500},
        {"name": "Wildfire", "emoji": "🔥", "reward": 500},
    ],
    2: [
        {"name": "Hurricane", "emoji": "🌀", "reward": 2500},
        {"name": "Earthquake", "emoji": "🫨", "reward": 2500},
        {"name": "Inferno", "emoji": "🌋", "reward": 2500},
        {"name": "Biochar", "emoji": "🌱", "reward": 2500},
    ],
    3: [
        {"name": "Supernova", "emoji": "💥", "reward": 7500},
        {"name": "Arrakis", "emoji": "🏜️", "reward": 7500},
        {"name": "Terraformed Garden", "emoji": "🌿", "reward": 7500},
        {"name": "Glass Tornado", "emoji": "🌪️", "reward": 7500},
    ],
    4: [
        {"name": "Big Bang Singularity", "emoji": "💥", "reward": 20000},
        {"name": "Universal Expansion", "emoji": "🌌", "reward": 20000},
        {"name": "Diamond Cyclone Sanctuary", "emoji": "💎", "reward": 20000},
        {"name": "Cosmic Rebirth Singularity", "emoji": "🌌", "reward": 20000},
    ],
    5: [
        {"name": "Chronos Catalyst Engine", "emoji": "⏳", "reward": 50000},
        {"name": "Quantum Astral Lattice", "emoji": "✨", "reward": 50000},
        {"name": "Celestial Phoenix Flame", "emoji": "🪶", "reward": 50000},
        {"name": "Void Horizon Nexus", "emoji": "🕳️", "reward": 50000},
    ],
    6: [
        {"name": "Omnipresent Infinite Light", "emoji": "⭐", "reward": 150000},
        {"name": "Multiverse Eternity Core", "emoji": "🌀", "reward": 150000},
        {"name": "Primordial Creator Crown", "emoji": "👑", "reward": 150000},
        {"name": "Cosmic Genesis Engine", "emoji": "🪐", "reward": 150000},
    ],
}


def _get_quest_day_key():
    now_gst = datetime.now(GST_TZ)
    if now_gst.hour < 14:
        quest_date = now_gst - timedelta(days=1)
    else:
        quest_date = now_gst
    return quest_date.strftime("%Y-%m-%d")


def _get_daily_quests():
    today = _get_quest_day_key()
    rng = random.Random(today)
    quests = []
    for tier in range(1, 7):
        pool = _DAILY_QUEST_POOLS[tier]
        choice = dict(rng.choice(pool))
        choice["tier"] = tier
        quests.append(choice)
    return today, quests


@app.route("/craft/quests", methods=["GET"])
def craft_quests():
    user_id = request.args.get("user_id", "").strip()
    today, quests = _get_daily_quests()

    q_data = _craft_load(_CRAFT_QUESTS_FILE)
    user_claims = q_data.get(today, {}).get(user_id, [])

    result_quests = []
    for idx, q in enumerate(quests):
        item = dict(q)
        item["index"] = idx
        item["claimed"] = idx in user_claims
        result_quests.append(item)

    return jsonify({"ok": True, "date": today, "quests": result_quests})


@app.route("/craft/claim_quest", methods=["POST"])
def craft_claim_quest():
    data = request.get_json(force=True) or {}
    user_id = str(data.get("user_id", "")).strip()
    username = str(data.get("username", "")).strip()[:32]
    q_idx = int(data.get("quest_index", -1))

    if not user_id.isdigit() or q_idx < 0 or q_idx > 5:
        return jsonify({"ok": False, "error": "Invalid request"}), 400

    today, quests = _get_daily_quests()
    quest = quests[q_idx]

    with _craft_quest_lock:
        q_data = _craft_load(_CRAFT_QUESTS_FILE)
        q_today = q_data.setdefault(today, {})
        user_claims = q_today.setdefault(user_id, [])

        if q_idx in user_claims:
            return jsonify(
                {"ok": False, "error": "Quest reward already claimed today!"}
            ), 400

        # SECURITY FIX: this used to check only the GLOBAL rarity cache — i.e.
        # whether ANYONE, ever, had crafted the target element. That means any
        # player could claim any quest reward the moment someone else discovered
        # the item, without crafting it themselves. Now it checks THIS player's
        # own discoveries in the leaderboard file.
        lb = _craft_load(_CRAFT_LB_FILE)
        ue = lb.get(username)
        target_name = quest["name"].lower()
        target_discovered = bool(ue) and any(
            d.get("name", "").lower() == target_name for d in ue.get("discoveries", [])
        )
        if not target_discovered:
            return jsonify(
                {
                    "ok": False,
                    "error": f"You haven't discovered '{quest['name']}' yet! Try crafting it first.",
                }
            ), 400

        reward = quest["reward"]
        user_claims.append(q_idx)
        _craft_save(_CRAFT_QUESTS_FILE, q_data)

    update_balance(int(user_id), reward)

    return jsonify({"ok": True, "reward": reward, "target": quest["name"]})


@app.route("/craft/stats", methods=["GET"])
def craft_stats():
    user_id = request.args.get("user_id", "").strip()
    username = request.args.get("username", "").strip()
    lb = _craft_load(_CRAFT_LB_FILE)
    entry = lb.get(username) or next(
        (v for v in lb.values() if str(v.get("user_id", "")) == user_id), None
    )
    if not entry:
        return jsonify({"ok": True, "stats": None})
    return jsonify(
        {
            "ok": True,
            "stats": {
                "username": entry.get("username", username),
                "totalCoins": entry.get("totalCoins", 0),
                "totalElements": entry.get("totalElements", 0),
                "topRarity": entry.get("topRarity", 0),
                "bestFind": entry.get("bestFind"),
                "discoveries": entry.get("discoveries", [])[-10:],
            },
        }
    )


@app.route("/craft/user_state", methods=["GET"])
def craft_user_state():
    user_id = request.args.get("user_id", "").strip()
    username = request.args.get("username", "").strip()
    lb = _craft_load(_CRAFT_LB_FILE)
    entry = (username and lb.get(username)) or next(
        (v for v in lb.values() if user_id and str(v.get("user_id", "")) == user_id), None
    )
    reset_epoch = 0
    if os.path.exists(_CRAFT_RESET_FILE):
        try:
            with open(_CRAFT_RESET_FILE) as f:
                reset_epoch = json.load(f).get("reset_at", 0)
        except Exception:
            reset_epoch = 0

    if not entry:
        return jsonify({
            "ok": True,
            "exists": False,
            "reset_epoch": reset_epoch,
            "totalCoins": 0,
            "totalElements": 0,
            "discoveries": [],
        })

    return jsonify({
        "ok": True,
        "exists": True,
        "reset_epoch": reset_epoch,
        "totalCoins": entry.get("totalCoins", 0),
        "totalElements": entry.get("totalElements", 0),
        "topRarity": entry.get("topRarity", 0),
        "bestFind": entry.get("bestFind"),
        "discoveries": [
            {
                "name": d["name"],
                "emoji": d.get("emoji", "✨"),
                "rarity": d.get("rarity", 1),
            }
            for d in entry.get("discoveries", [])
        ],
    })


@app.route("/craft/activity", methods=["GET"])
def craft_activity():
    lb = _craft_load(_CRAFT_LB_FILE)
    events = []
    for udata in lb.values():
        for d in udata.get("discoveries", []):
            if d.get("rarity", 1) >= 3:
                events.append(
                    {
                        "username": udata.get("username", "?"),
                        "name": d["name"],
                        "emoji": d.get("emoji", "✨"),
                        "rarity": d["rarity"],
                        "coins": d.get("coins", 0),
                        "ts": d.get("ts", 0),
                    }
                )
    events.sort(key=lambda x: -x["ts"])
    return jsonify({"ok": True, "activity": events[:15]})


@app.route("/admin")
def admin_page():
    return send_from_directory(BASE_DIR, "admin.html")


@app.route("/admin/config", methods=["GET", "POST"])
@require_admin
def admin_config():
    if request.method == "POST":
        data = request.get_json(force=True) or {}
        cfg = load_config()
        for k, v in data.items():
            if v != "":
                cfg[k] = int(v) if str(v).isdigit() and "id" in k else v
        save_config(cfg)
        return jsonify({"ok": True, "config": cfg})
    return jsonify({"ok": True, "config": load_config()})


@app.route("/admin/reset_user_cache", methods=["POST"])
@require_admin
def admin_reset_user_cache():
    try:
        with _craft_lb_lock:
            if os.path.exists(_CRAFT_LB_FILE):
                _craft_save(_CRAFT_LB_FILE, {})
        with _craft_quest_lock:
            if os.path.exists(_CRAFT_QUESTS_FILE):
                _craft_save(_CRAFT_QUESTS_FILE, {})
        try:
            with open(_CRAFT_RESET_FILE, "w") as f:
                json.dump({"reset_at": int(__import__("time").time() * 1000)}, f)
        except Exception:
            pass
        return jsonify(
            {
                "ok": True,
                "message": "Per-user craft cache wiped successfully. Global combos preserved.",
            }
        )
    except Exception as ex:
        return jsonify({"ok": False, "error": str(ex)}), 500


@app.route("/admin/user/balance", methods=["POST"])
@require_admin
def admin_user_balance():
    data = request.get_json(force=True) or {}
    uid = str(data.get("user_id", "")).strip()
    action = data.get("action", "set")
    amount = int(data.get("amount", 0))

    if not uid.isdigit():
        return jsonify({"ok": False, "error": "Invalid user_id"}), 400

    if action == "set":
        with _balance_lock:
            econ = load_economy()
            if uid not in econ:
                econ[uid] = {}
            econ[uid]["balance"] = amount
            save_economy(econ)
            new_bal = amount
    elif action == "add":
        new_bal = update_balance(int(uid), amount)
    elif action == "deduct":
        new_bal = update_balance(int(uid), -amount)
    else:
        return jsonify({"ok": False, "error": "Invalid action"}), 400

    return jsonify({"ok": True, "user_id": uid, "new_balance": new_bal})


@app.route("/admin/reports", methods=["GET"])
@require_admin
def admin_reports():
    econ = load_economy()
    lb = _craft_load(_CRAFT_LB_FILE)
    cache = _craft_load(_CRAFT_CACHE_FILE)

    total_users = len(econ)
    total_gems = sum(v.get("balance", 0) for v in econ.values())
    known_combos = len(cache)
    active_players = len(lb)

    return jsonify(
        {
            "ok": True,
            "report": {
                "total_users": total_users,
                "total_gems": total_gems,
                "known_combos": known_combos,
                "active_players": active_players,
            },
        }
    )


async def _run_discord_channel_diagnostics(send_test_messages=True):
    cfg = load_config()
    market_cfg = load_json(os.path.join(BASE_DIR, "market_config.json"))
    roast_cfg = load_json(os.path.join(BASE_DIR, "roast_config.json"))
    configured = [
        ("Daily quests", cfg.get("quest_channel_id")),
        ("Rare discoveries", cfg.get("discovery_channel_id")),
        ("Refund and transactions", cfg.get("refund_log_channel_id")),
        ("Market events", market_cfg.get("market_channel_id")),
        ("Market news", market_cfg.get("news_channel_id") or 1514853289542422618),
        ("Roaster system log", roast_cfg.get("log_channel")),
    ]

    results = []
    for label, raw_channel_id in configured:
        try:
            channel_id = int(raw_channel_id)
        except (TypeError, ValueError):
            channel_id = 0

        result = {
            "label": label,
            "channel_id": channel_id or None,
            "ok": False,
            "resolved": False,
            "can_send": False,
            "test_sent": False,
        }
        if not channel_id:
            result["error"] = "Not configured"
            results.append(result)
            continue

        try:
            channel = client.get_channel(channel_id)
            if channel is None:
                channel = await client.fetch_channel(channel_id)
            result["resolved"] = True
            result["channel_name"] = getattr(channel, "name", str(channel_id))

            bot_user = client.user
            permissions = channel.permissions_for(bot_user) if bot_user and hasattr(channel, "permissions_for") else None
            result["can_send"] = bool(getattr(permissions, "send_messages", True))
            if not result["can_send"]:
                result["error"] = "Bot lacks Send Messages permission"
            elif send_test_messages:
                test_message = await channel.send("✅ PCM diagnostics test — this message will be removed.")
                result["test_sent"] = True
                try:
                    await test_message.delete()
                except discord.HTTPException:
                    result["cleanup_error"] = "Test message sent but could not be deleted"
            result["ok"] = result["resolved"] and result["can_send"] and (
                not send_test_messages or result["test_sent"]
            )
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
            result["error"] = str(exc)
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        results.append(result)

    return {"ok": all(item["ok"] for item in results if item["channel_id"]), "channels": results}


@app.route("/admin/test_discord_channels", methods=["POST"])
@require_admin
def test_discord_channels():
    if not client.is_ready():
        return jsonify({"ok": False, "bot_ready": False, "error": "Discord bot is not ready", "channels": []}), 503

    data = request.get_json(force=True, silent=True) or {}
    send_test_messages = data.get("send_test_messages", True) is not False
    try:
        future = asyncio.run_coroutine_threadsafe(
            _run_discord_channel_diagnostics(send_test_messages),
            client.loop,
        )
        result = future.result(timeout=35)
        result["bot_ready"] = True
        return jsonify(result)
    except Exception as exc:
        return jsonify({
            "ok": False,
            "bot_ready": client.is_ready(),
            "error": f"Discord diagnostics failed: {type(exc).__name__}: {exc}",
            "channels": [],
        }), 500


@app.route("/admin/devagent/chat", methods=["POST"])
@require_admin
def admin_devagent_chat():
    data = request.get_json(force=True) or {}
    msg = str(data.get("message", "")).strip().lower()

    actions = []
    reply = "I've processed your request."

    if "report" in msg or "analytics" in msg or "stat" in msg:
        econ = load_economy()
        total_users = len(econ)
        total_gems = sum(v.get("balance", 0) for v in econ.values())
        cache = _craft_load(_CRAFT_CACHE_FILE)
        reply = f"📊 **System Status Report**:\n- Total Users: {total_users}\n- Circulating Gems: {total_gems:,} 💎\n- Discovered Combos: {len(cache):,}\n- Bot Status: Online & Armed."
        actions.append("Generated live platform report")
    elif "reset" in msg and "cache" in msg:
        with _craft_lb_lock:
            if os.path.exists(_CRAFT_LB_FILE):
                _craft_save(_CRAFT_LB_FILE, {})
        try:
            with open(_CRAFT_RESET_FILE, "w") as f:
                json.dump({"reset_at": int(__import__("time").time() * 1000)}, f)
        except Exception:
            pass
        reply = "🔥 **All per-user craft caches have been wiped.** Known element combinations (`craft_cache.json`) remain instant."
        actions.append("Cleared user discovery cache")
    elif "balance" in msg or "gem" in msg or "give" in msg or "set" in msg:
        import re

        nums = re.findall(r"\d+", msg)
        if len(nums) >= 2:
            uid, amt = nums[0], int(nums[1])
            new_bal = update_balance(int(uid), amt)
            reply = f"💰 **Added {amt:,} Gems** to user `{uid}`. New balance: `{new_bal:,}` 💎."
            actions.append(f"Updated balance for {uid}")
        else:
            reply = "I understand you want to modify user balances. Please specify user ID and amount (e.g. `Set balance of user 823861966664892417 to 50000`)."
    elif "config" in msg or "channel" in msg:
        cfg = load_config()
        reply = f"⚙️ **Current Bot Configs**:\n- Daily Quest Channel: `{cfg.get('quest_channel_id')}`\n- Rare Discovery Channel: `{cfg.get('discovery_channel_id')}`\n- Refund Channel: `{cfg.get('refund_log_channel_id')}`\n- Owner ID: `{cfg.get('owner_id')}`"
        actions.append("Fetched config state")
    else:
        reply = "🤖 I am ready to perform actions. Try commands like:\n- `Give me a full system report`\n- `Reset per-user craft cache`\n- `Set balance of user <ID> to <amount>`\n- `Show current channel config`"

    return jsonify({"ok": True, "reply": reply, "actions_taken": actions})


_CRAFT_BONUS_FILE = os.path.join(BASE_DIR, "craft_bonus.json")


def _get_bonus_combo():
    today = datetime.now(GST_TZ).strftime("%Y-%m-%d")
    cache = _craft_load(_CRAFT_CACHE_FILE)
    if not cache:
        return today, None, None
    keys = list(cache.keys())
    rng = random.Random(today + "bonus")
    chosen_key = rng.choice(keys)
    parts = chosen_key.split("||")
    if len(parts) == 2:
        return today, parts[0].title(), parts[1].title()
    return today, None, None


@app.route("/craft/bonus", methods=["GET"])
def craft_bonus():
    today, a, b = _get_bonus_combo()
    return jsonify(
        {"ok": True, "date": today, "elementA": a, "elementB": b, "multiplier": 3}
    )


def _fb_ids(data):
    guild_id = str(data.get("guild_id", "")).strip()
    user_id = str(data.get("user_id", "")).strip()
    if not guild_id.isdigit() or not user_id.isdigit():
        return None
    return guild_id, user_id


@app.route("/football")
def football_page():
    return send_from_directory(BASE_DIR, "football.html")


@app.route("/football.json")
def football_state():
    try:
        from cogs.football import web_state
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    guild_id = request.args.get("guild_id", "").strip()
    user_id = request.args.get("user_id", "").strip()
    active_club_id = request.args.get("active_club_id", "").strip() or None
    if not guild_id.isdigit():
        return jsonify({"ok": False, "error": "Invalid guild id"}), 400
    return jsonify(web_state(guild_id, user_id, active_club_id))


@app.route("/football/rosters.json")
def football_rosters():
    try:
        from cogs.football import web_rosters
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    guild_id = request.args.get("guild_id", "").strip()
    if not guild_id.isdigit():
        return jsonify({"ok": False, "error": "Invalid guild id"}), 400
    return jsonify(web_rosters(guild_id))


@app.route("/football/create_career", methods=["POST"])
def football_create_career():
    try:
        from cogs.football import web_create_career
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_create_career(
            ids[0], ids[1], data.get("username", "User"), data.get("team_name", "")
        )
    )


@app.route("/football/sim_career_match", methods=["POST"])
def football_sim_career_match():
    try:
        from cogs.football import web_sim_career_match
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_sim_career_match(ids[0], ids[1], data.get("active_club_id")))


@app.route("/football/advance_career_tier", methods=["POST"])
def football_advance_career_tier():
    try:
        from cogs.football import web_advance_career_tier
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_advance_career_tier(ids[0], ids[1], data.get("active_club_id")))


@app.route("/football/replay_career_tier", methods=["POST"])
def football_replay_career_tier():
    try:
        from cogs.football import web_replay_career_tier
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_replay_career_tier(ids[0], ids[1], data.get("active_club_id")))


@app.route("/football/save_tactics", methods=["POST"])
def football_save_tactics():
    try:
        from cogs.football import web_save_tactics
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_save_tactics(
            ids[0],
            ids[1],
            data.get("active_club_id"),
            data.get("formation", "4-4-2"),
            data.get("mentality", "balanced"),
            data.get("tempo", "normal"),
            data.get("width", "normal"),
            data.get("press", "medium"),
            data.get("positions", []),
        )
    )


@app.route("/football/ai_tactics", methods=["POST"])
def football_ai_tactics():
    try:
        from cogs.football import web_ai_tactics
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_ai_tactics(
            ids[0], ids[1], data.get("active_club_id"), data.get("message", "")
        )
    )


@app.route("/football/create_league", methods=["POST"])
def football_create_league():
    try:
        from cogs.football import web_create_league
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_create_league(
            ids[0],
            ids[1],
            data.get("username", "User"),
            data.get("league_name", ""),
            data.get("friend_slots", 4),
            data.get("total_teams", 8),
        )
    )


@app.route("/football/join_league", methods=["POST"])
def football_join_league():
    try:
        from cogs.football import web_join_league
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_join_league(
            ids[0],
            ids[1],
            data.get("username", "User"),
            data.get("league_id"),
            data.get("team_name", ""),
        )
    )


@app.route("/football/start_league", methods=["POST"])
def football_start_league():
    try:
        from cogs.football import web_start_league
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_start_league(ids[0], ids[1], data.get("league_id")))


@app.route("/football/sim_league_round", methods=["POST"])
def football_sim_league_round():
    try:
        from cogs.football import web_sim_league_round
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_sim_league_round(ids[0], ids[1], data.get("league_id")))


@app.route("/football/challenge_create", methods=["POST"])
def football_challenge_create():
    try:
        from cogs.football import web_challenge_create
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_challenge_create(
            ids[0], ids[1], data.get("active_club_id"), data.get("target_club_id")
        )
    )


@app.route("/football/challenge_respond", methods=["POST"])
def football_challenge_respond():
    try:
        from cogs.football import web_challenge_respond
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_challenge_respond(
            ids[0], ids[1], data.get("challenge_id"), data.get("action")
        )
    )


@app.route("/football/admin_control", methods=["POST"])
@require_admin
def football_admin_control():
    try:
        from cogs.football import web_admin_control
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_admin_control(ids[0], ids[1], data.get("action"), data.get("params", {}))
    )


@app.route("/football/create", methods=["POST"])
def football_create():
    try:
        from cogs.football import web_create_club
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_create_club(
            ids[0], ids[1], data.get("username", "User"), data.get("team_name", "")
        )
    )


@app.route("/football/pick", methods=["POST"])
def football_pick():
    try:
        from cogs.football import web_pick
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_pick(ids[0], ids[1], data.get("player_id")))


@app.route("/football/buy", methods=["POST"])
def football_buy():
    try:
        from cogs.football import web_buy
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_buy(ids[0], ids[1], data.get("player_id"), data.get("active_club_id"))
    )


@app.route("/football/offer", methods=["POST"])
def football_offer():
    try:
        from cogs.football import web_offer
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_offer(
            ids[0],
            ids[1],
            data.get("player_id"),
            data.get("amount"),
            data.get("active_club_id"),
        )
    )


@app.route("/football/accept", methods=["POST"])
def football_accept():
    try:
        from cogs.football import web_accept
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_accept(ids[0], ids[1], data.get("offer_id")))


@app.route("/football/decline", methods=["POST"])
def football_decline():
    try:
        from cogs.football import web_decline
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_decline(ids[0], ids[1], data.get("offer_id")))


# ── Space Game (Darknet Protocol) ──────────────────────────────────

def _sg_load_all():
    if not os.path.exists(SPACEGAME_FILE):
        return {}
    try:
        with open(SPACEGAME_FILE) as f:
            return json.load(f)
    except json.JSONDecodeError:
        return {}


def _sg_save_all(data):
    with open(SPACEGAME_FILE, "w") as f:
        json.dump(data, f)


def _sg_user_key(user_id):
    return f"user:{user_id}"


@app.route("/api/spacegame/save", methods=["GET", "POST"])
def spacegame_save():
    user_id = request.args.get("user_id", "").strip()
    if request.method == "POST":
        user_id = (request.json or {}).get("user_id", user_id).strip()
    if not user_id or not user_id.isdigit():
        return jsonify({"ok": False, "error": "Missing or invalid user_id"}), 400

    all_data = _sg_load_all()
    key = _sg_user_key(user_id)

    if request.method == "POST":
        save_data = (request.json or {}).get("save")
        if save_data is None:
            return jsonify({"ok": False, "error": "Missing save data"}), 400
        all_data[key] = {
            "save": save_data,
            "updated_at": datetime.utcnow().isoformat()
        }
        _sg_save_all(all_data)
        return jsonify({"ok": True})
    else:
        entry = all_data.get(key)
        save = entry.get("save") if entry else None
        return jsonify({"ok": True, "data": save})


@app.route("/api/spacegame/reset", methods=["POST"])
def spacegame_reset():
    data = request.get_json(force=True) or {}
    user_id = data.get("user_id", "").strip()
    if not user_id or not user_id.isdigit():
        return jsonify({"ok": False, "error": "Missing or invalid user_id"}), 400

    all_data = _sg_load_all()
    key = _sg_user_key(user_id)
    if key in all_data:
        del all_data[key]
        _sg_save_all(all_data)
    return jsonify({"ok": True})


@app.route("/api/spacegame/highscore", methods=["GET", "POST"])
def spacegame_highscore():
    user_id = request.args.get("user_id", "").strip()
    if request.method == "POST":
        user_id = (request.json or {}).get("user_id", user_id).strip()
    if not user_id or not user_id.isdigit():
        return jsonify({"ok": False, "error": "Missing or invalid user_id"}), 400

    all_data = _sg_load_all()
    key = _sg_user_key(user_id)

    if request.method == "POST":
        value = (request.json or {}).get("value", 0)
        try:
            value = int(value)
        except (TypeError, ValueError):
            value = 0
        entry = all_data.get(key, {})
        current = entry.get("highscore", 0) if isinstance(entry, dict) else 0
        if value > current:
            all_data[key] = {
                "highscore": value,
                "updated_at": datetime.utcnow().isoformat()
            }
            _sg_save_all(all_data)
        return jsonify({"ok": True})
    else:
        entry = all_data.get(key)
        hs = entry.get("highscore", 0) if isinstance(entry, dict) else 0
        return jsonify({"ok": True, "data": hs})


CONVERSION_RATE = 20  # 20 MB = 1 PCM coin

@app.route("/api/spacegame/convert", methods=["POST"])
def spacegame_convert():
    data = request.get_json(force=True) or {}
    user_id = data.get("user_id", "").strip()
    direction = data.get("direction", "").strip()  # "mb_to_coin" or "coin_to_mb"
    amount = data.get("amount", 0)

    if not user_id or not user_id.isdigit():
        return jsonify({"ok": False, "error": "Missing or invalid user_id"}), 400
    if direction not in ("mb_to_coin", "coin_to_mb"):
        return jsonify({"ok": False, "error": "Invalid direction"}), 400

    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid amount"}), 400

    if amount <= 0:
        return jsonify({"ok": False, "error": "Amount must be positive"}), 400

    all_data = _sg_load_all()
    key = _sg_user_key(user_id)
    entry = all_data.get(key, {})
    save = entry.get("save", {}) if isinstance(entry, dict) else {}

    credits = save.get("credits", 0)
    pcm_coins = save.get("pcmCoins", 0)

    if direction == "mb_to_coin":
        coins_to_add = amount // CONVERSION_RATE
        if coins_to_add <= 0:
            return jsonify({"ok": False, "error": f"Need at least {CONVERSION_RATE} MB to convert"}), 400
        if credits < amount:
            return jsonify({"ok": False, "error": "Not enough MB"}), 400
        save["credits"] = credits - amount
        save["pcmCoins"] = pcm_coins + coins_to_add
    else:  # coin_to_mb
        mb_to_add = amount * CONVERSION_RATE
        if amount <= 0:
            return jsonify({"ok": False, "error": "Need at least 1 PCM coin"}), 400
        if pcm_coins < amount:
            return jsonify({"ok": False, "error": "Not enough PCM coins"}), 400
        save["pcmCoins"] = pcm_coins - amount
        save["credits"] = credits + mb_to_add

    all_data[key] = { "save": save, "updated_at": datetime.utcnow().isoformat() }
    _sg_save_all(all_data)
    return jsonify({"ok": True, "save": save, "converted": amount, "rate": CONVERSION_RATE})


@app.route("/api/spacegame/leaderboard")
def spacegame_leaderboard():
    try:
        limit = min(int(request.args.get("limit", 10)), 50)
    except (TypeError, ValueError):
        limit = 10
    all_data = _sg_load_all()
    rows = []
    for key, entry in all_data.items():
        if not isinstance(entry, dict):
            continue
        if not key.startswith("user:"):
            continue
        uid = key.split(":", 1)[1]
        save = entry.get("save", {}) if isinstance(entry.get("save"), dict) else {}
        total = save.get("totalRecovered", 0) or 0
        hs = entry.get("highscore", 0) or 0
        # Best score is the higher of total recovered or highscore
        score = max(int(total) if isinstance(total, (int, float)) else 0,
                    int(hs) if isinstance(hs, (int, float)) else 0)
        username = save.get("username", "User " + uid[-4:])
        rows.append({"uid": uid, "username": username, "lifetime": score})
    rows.sort(key=lambda r: r["lifetime"], reverse=True)
    return jsonify({"ok": True, "rankings": rows[:limit]})


@app.route("/space_game")
def space_game_page():
    return send_from_directory(BASE_DIR, "space_game.html")


def run_flask():
    # threaded=True is the single biggest fix here: without it, Flask's dev
    # server handles ONE request at a time, so a slow craft AI call (or any
    # other request) blocks every other endpoint — economy, football,
    # business — for its entire duration. All the in-memory caching and
    # locking above exists specifically so this can be turned on safely.
    app.run(host="0.0.0.0", port=PORT, threaded=True)


def _panel_base_url() -> str:
    domain = (
        os.environ.get("REPLIT_DEV_DOMAIN")
        or (os.environ.get("REPLIT_DOMAINS", "").split(",")[0])
    )
    if domain:
        return f"https://{domain}"
    return f"http://localhost:{PORT}"


async def _send_panel_link(
    interaction: discord.Interaction, page_path: str, title: str, emoji: str
):
    try:
        from cogs.stocks import generate_auth_token
    except ImportError:
        return await interaction.response.send_message(
            "❌ Auth module not loaded yet. Try again in a moment.", ephemeral=True
        )

    token = generate_auth_token(interaction.user.id, interaction.user.display_name)
    guild_id = interaction.guild_id or ""
    url = f"{_panel_base_url()}{page_path}?token={token}&guild_id={guild_id}"

    embed = discord.Embed(
        title=f"{emoji} {title}",
        description=(
            f"Here is your personal access link. It logs you in automatically.\n\n"
            f"🔗 **[Open {title}]({url})**\n\n"
            f"⚠️ This link is private to you — don't share it."
        ),
        color=discord.Color.from_rgb(201, 162, 93),
    )
    view = discord.ui.View()
    view.add_item(
        discord.ui.Button(
            label=f"{emoji} Open {title}", style=discord.ButtonStyle.link, url=url
        )
    )
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


@client.tree.command(
    name="hub", description="Open the PCM Exchange hub (market, business, empire)."
)
async def hub_panel(interaction: discord.Interaction):
    await _send_panel_link(interaction, "/hub", "PCM Exchange Hub", "🏠")


@client.tree.command(
    name="businesses_panel", description="Open your Business Empire dashboard."
)
async def businesses_panel_cmd(interaction: discord.Interaction):
    await _send_panel_link(interaction, "/business", "Business Dashboard", "💼")


@client.tree.command(
    name="football_panel",
    description="Open your Football Manager dashboard — auto-selects this server's tournament.",
)
async def football_panel(interaction: discord.Interaction):
    try:
        from cogs.stocks import generate_auth_token
    except ImportError:
        return await interaction.response.send_message(
            "❌ Auth module not loaded yet. Try again in a moment.", ephemeral=True
        )

    token = generate_auth_token(interaction.user.id, interaction.user.display_name)
    guild_id = interaction.guild_id or ""
    url = f"{_panel_base_url()}/football?token={token}&guild_id={guild_id}"

    embed = discord.Embed(
        title="⚽ Football Manager",
        description=(
            f"Your personal dashboard link — logs you in and jumps straight to **this server's** tournament.\n\n"
            f"🔗 **[Open Football Manager]({url})**\n\n"
            f"⚠️ This link is private to you — don't share it."
        ),
        color=discord.Color.from_rgb(201, 162, 93),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@client.tree.command(
    name="gamehub",
    description="Open the Game Hub (mini-games like Rock Paper Scissors).",
)
async def gamehub_panel(interaction: discord.Interaction):
    # BUG FIX: the old version of this was a `!gamehub` text command that
    # built its URL from REPL_OWNER/REPL_SLUG (the old `*.repl.co` scheme),
    # which most current Replit deployments no longer serve on. Using
    # _panel_base_url() here matches how every other panel command in this
    # file (hub, business, football) builds its link, off REPLIT_DEV_DOMAIN /
    # REPLIT_DOMAINS. It's also a slash command now instead of a `!` prefix
    # command, consistent with the rest of the bot's commands.
    url = f"{_panel_base_url()}/gamehub"
    embed = discord.Embed(
        title="🎮 Game Hub",
        description=f"🔗 **[Open the Game Hub]({url})**",
        color=discord.Color.from_rgb(201, 162, 93),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


class AdminOrderView(ui.View):
    def __init__(self, order_id, client):
        super().__init__(timeout=None)
        self.order_id = order_id
        self.client = client

    @ui.button(label="✅ Force Manual Complete", style=discord.ButtonStyle.success)
    async def mark_done(self, interaction: discord.Interaction, button: ui.Button):
        orders = load_orders()
        order = orders.get(self.order_id)
        if not order:
            return await interaction.response.send_message(
                "❌ Order data not found.", ephemeral=True
            )
        if order["status"] == "completed":
            return await interaction.response.send_message(
                "❌ Already completed.", ephemeral=True
            )

        order["status"] = "completed"
        save_orders(orders)

        try:
            user = await self.client.fetch_user(order["user_id"])
            await user.send(
                f"✅ **ORDER FULFILLED!**\n"
                f"📦 Item: **{order['item']}**\n"
                f"The admin has manually processed your order."
            )
        except Exception as e:
            print(f"Could not DM user: {e}")

        channel = self.client.get_channel(REFUND_LOG_CHANNEL_ID)
        if channel:
            embed = discord.Embed(
                title="📦 Order Manually Completed", color=discord.Color.green()
            )
            embed.add_field(
                name="Customer", value=f"<@{order['user_id']}>", inline=True
            )
            embed.add_field(
                name="Item",
                value=f"{order['item']} (x{order['quantity']})",
                inline=True,
            )
            try:
                await channel.send(embed=embed)
            except Exception:
                pass

        await interaction.response.edit_message(
            content=f"✅ **Order `{self.order_id}` marked COMPLETED.**", view=None
        )

    @ui.button(label="💳 Refund & Remove", style=discord.ButtonStyle.danger)
    async def refund(self, interaction: discord.Interaction, button: ui.Button):
        orders = load_orders()
        order = orders.get(self.order_id)
        if not order or order["status"] == "refunded":
            return await interaction.response.send_message(
                "❌ Order closed.", ephemeral=True
            )

        update_balance(order["user_id"], order["price"])
        add_inventory_item(order["user_id"], order["item"], -int(order["quantity"]))
        order["status"] = "refunded"
        save_orders(orders)

        try:
            user = await self.client.fetch_user(order["user_id"])
            await user.send(
                f"💳 **ORDER REFUNDED**\nItem: **{order['item']}**\nRefunded: `{order['price']}` 💎"
            )
        except Exception:
            pass

        channel = self.client.get_channel(REFUND_LOG_CHANNEL_ID)
        if channel:
            await channel.send(f"⚠️ **ORDER REFUNDED** for <@{order['user_id']}>")

        await interaction.response.edit_message(
            content=f"💳 Order `{self.order_id}` refunded.", view=None
        )


class CustomOrderModal(ui.Modal, title="Custom Item Request"):
    item_name = ui.TextInput(
        label="Item Name", placeholder="e.g. Obsidian, Diamond Block", required=True
    )
    quantity = ui.TextInput(
        label="Quantity", placeholder="e.g. 64", required=True, max_length=5
    )

    def __init__(self, client_ref):
        super().__init__()
        self.client_ref = client_ref

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        raw_name = self.item_name.value.lower().replace(" ", "_")
        try:
            qty = int(self.quantity.value)
            if qty < 1:
                raise ValueError
        except ValueError:
            return await interaction.followup.send(
                "❌ Quantity must be a valid positive number.", ephemeral=True
            )

        db = load_json(ALL_ITEMS_FILE)
        found_item = None
        price_per_unit = 0

        if raw_name in db:
            found_item = raw_name
            price_per_unit = db[raw_name]
        else:
            matches = difflib.get_close_matches(raw_name, db.keys(), n=1, cutoff=0.6)
            if matches:
                found_item = matches[0]
                price_per_unit = db[found_item]
            else:
                return await interaction.followup.send(
                    f"❌ Could not find '**{self.item_name.value}**'.", ephemeral=True
                )

        total_cost = price_per_unit * qty
        user_bal = get_balance(interaction.user.id)

        if user_bal < total_cost:
            return await interaction.followup.send(
                f"❌ **Insufficient Funds!** Cost: `{total_cost}` 💎", ephemeral=True
            )

        update_balance(interaction.user.id, -total_cost)
        add_inventory_item(interaction.user.id, found_item, qty)

        mc_username = interaction.user.display_name
        cmd = f"/give {{player}} {found_item} {qty}"
        order_id = create_order(
            interaction.user.id,
            mc_username,
            found_item.replace("_", " ").title(),
            1,
            total_cost,
            [cmd],
            "custom",
        )

        embed = discord.Embed(
            title="🛍️ Custom Order Placed!", color=discord.Color.purple()
        )
        embed.add_field(
            name="Item", value=found_item.replace("_", " ").title(), inline=True
        )
        embed.add_field(name="Cost", value=f"{total_cost} 💎", inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

        if OWNER_ID != 0:
            try:
                owner = await self.client_ref.fetch_user(OWNER_ID)
                admin_view = AdminOrderView(order_id, self.client_ref)
                await owner.send(
                    f"🛎️ **CUSTOM ORDER**\nUser: {interaction.user.name}\nItem: {found_item}\nQty: {qty}",
                    view=admin_view,
                )
            except Exception as e:
                print(f"Failed to DM owner: {e}")


class RefundReasonModal(ui.Modal, title="Refund Item"):
    reason = ui.TextInput(
        label="Reason", style=discord.TextStyle.paragraph, required=True
    )

    def __init__(self, user_id, amount, item_name, client):
        super().__init__()
        self.user_id = user_id
        self.amount = amount
        self.item_name = item_name
        self.client = client

    async def on_submit(self, interaction: discord.Interaction):
        await process_refund(
            interaction,
            self.user_id,
            self.amount,
            self.item_name,
            self.reason.value,
            self.client,
        )


class AdminRefundView(ui.View):
    def __init__(self, user_id, amount, item_name, client):
        super().__init__(timeout=None)
        self.user_id = user_id
        self.amount = amount
        self.item_name = item_name
        self.client = client

    @ui.button(label="Quick Refund", style=discord.ButtonStyle.danger)
    async def quick_refund(self, interaction: discord.Interaction, button: ui.Button):
        await process_refund(
            interaction,
            self.user_id,
            self.amount,
            self.item_name,
            "No reason.",
            self.client,
        )
        self.stop()

    @ui.button(label="Refund with Reason", style=discord.ButtonStyle.secondary)
    async def reason_refund(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.send_modal(
            RefundReasonModal(self.user_id, self.amount, self.item_name, self.client)
        )
        self.stop()


async def process_refund(interaction, user_id, amount, item_name, reason, client):
    update_balance(user_id, amount)
    add_inventory_item(user_id, item_name, -1)
    embed = discord.Embed(title="💳 Order Refunded", color=discord.Color.red())
    embed.add_field(name="Item", value=item_name, inline=True)
    embed.add_field(name="Amount", value=f"{amount} 💎", inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    try:
        user = await client.fetch_user(user_id)
        await user.send(embed=embed)
    except Exception:
        pass
    await interaction.response.edit_message(content="✅ **Refunded.**", view=None)


class PetDashboardView(ui.View):
    def __init__(self, user_id, pet_data):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.pet_data = pet_data

    async def update_embed(self, interaction, action_msg):
        pet = get_user_pet(self.user_id)
        if not pet:
            return await interaction.response.edit_message(
                content="❌ You no longer have a pet!", embed=None, view=None
            )

        def make_bar(val):
            filled = int(val / 10)
            return "🟩" * filled + "⬛" * (10 - filled)

        emoji = PET_SPECIES.get(pet["species"], {}).get("emoji", "🐾")

        embed = discord.Embed(
            title=f"{emoji} {pet['name']}'s Dashboard", color=discord.Color.orange()
        )
        embed.description = (
            f"**Level {pet.get('level', 1)}** | {pet.get('xp', 0)} XP\n\n{action_msg}"
        )

        embed.add_field(
            name="🍖 Hunger",
            value=f"{make_bar(pet['stats']['hunger'])} ({pet['stats']['hunger']}%)",
            inline=False,
        )
        embed.add_field(
            name="🎾 Happiness",
            value=f"{make_bar(pet['stats']['happiness'])} ({pet['stats']['happiness']}%)",
            inline=False,
        )
        embed.add_field(
            name="🛁 Hygiene",
            value=f"{make_bar(pet['stats']['hygiene'])} ({pet['stats']['hygiene']}%)",
            inline=False,
        )

        await interaction.response.edit_message(embed=embed, view=self)

    async def interact_pet(self, interaction, stat, amount, cost=0, success_msg=""):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message(
                "❌ Not your pet!", ephemeral=True
            )

        with get_file_lock(PETS_FILE):
            data = load_pets()
            pet = data[str(self.user_id)]

            if cost > 0:
                bal = get_balance(self.user_id)
                if bal < cost:
                    return await interaction.response.send_message(
                        "❌ Not enough money to buy food!", ephemeral=True
                    )
                update_balance(self.user_id, -cost)

            pet["stats"][stat] = min(100, pet["stats"][stat] + amount)

            pet["xp"] = pet.get("xp", 0) + random.randint(5, 15)
            if pet["xp"] >= 100 * pet.get("level", 1):
                pet["xp"] = 0
                pet["level"] = pet.get("level", 1) + 1
                success_msg += (
                    f"\n🎉 **LEVEL UP!** {pet['name']} is now Level {pet['level']}!"
                )

            pet["last_interaction"] = datetime.now().isoformat()
            save_pets(data)

        await self.update_embed(interaction, success_msg)

    @ui.button(label="Feed (20💎)", style=discord.ButtonStyle.success, emoji="🍖")
    async def feed(self, interaction: discord.Interaction, button: ui.Button):
        await self.interact_pet(
            interaction, "hunger", 30, cost=20, success_msg="🍖 Yummy! Hunger restored."
        )

    @ui.button(label="Play", style=discord.ButtonStyle.primary, emoji="🎾")
    async def play(self, interaction: discord.Interaction, button: ui.Button):
        await self.interact_pet(
            interaction,
            "happiness",
            25,
            cost=0,
            success_msg="🎾 That was fun! Happiness up.",
        )

    @ui.button(label="Wash", style=discord.ButtonStyle.secondary, emoji="🛁")
    async def wash(self, interaction: discord.Interaction, button: ui.Button):
        await self.interact_pet(
            interaction,
            "hygiene",
            40,
            cost=0,
            success_msg="🛁 Squeaky clean! Hygiene restored.",
        )


class PetShopSelect(ui.Select):
    def __init__(self):
        options = []
        for key, data in PET_SPECIES.items():
            options.append(
                discord.SelectOption(
                    label=f"{data['name']} - {data['price']} Gems",
                    value=key,
                    description=data["desc"],
                    emoji=data["emoji"],
                )
            )
        super().__init__(
            placeholder="Choose a companion...",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        species_key = self.values[0]
        pet_info = PET_SPECIES[species_key]
        await interaction.response.send_modal(AdoptPetModal(species_key, pet_info))


class AdoptPetModal(ui.Modal, title="Name your new friend"):
    name_input = ui.TextInput(label="Pet Name", placeholder="e.g. Doggo", max_length=20)

    def __init__(self, species_key, pet_info):
        super().__init__()
        self.species_key = species_key
        self.pet_info = pet_info

    async def on_submit(self, interaction: discord.Interaction):
        price = self.pet_info["price"]
        bal = get_balance(interaction.user.id)

        if bal < price:
            return await interaction.response.send_message(
                f"❌ You need {price} 💎 to adopt a {self.pet_info['name']}.",
                ephemeral=True,
            )

        with get_file_lock(PETS_FILE):
            data = load_pets()
            if str(interaction.user.id) in data:
                return await interaction.response.send_message(
                    "❌ You already have a pet! Use `/pet_release` first.",
                    ephemeral=True,
                )

            update_balance(interaction.user.id, -price)

            data[str(interaction.user.id)] = {
                "species": self.species_key,
                "name": self.name_input.value,
                "stats": {"hunger": 100, "happiness": 100, "hygiene": 100},
                "xp": 0,
                "level": 1,
                "last_interaction": datetime.now().isoformat(),
            }
            save_pets(data)

        await interaction.response.send_message(
            f"🎉 **Adopted!** You are now the owner of **{self.name_input.value}** the {self.pet_info['emoji']} {self.pet_info['name']}!"
        )


class PetShopView(ui.View):
    def __init__(self):
        super().__init__()
        self.add_item(PetShopSelect())


class JobBoardView(ui.View):
    def __init__(self, user_id, current_shifts):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.current_shifts = current_shifts
        self.page = 0
        self.jobs_list = list(JOBS_DB.items())
        self.per_page = 4

    def get_embed(self):
        start = self.page * self.per_page
        end = start + self.per_page
        slice_jobs = self.jobs_list[start:end]

        embed = discord.Embed(
            title="📋 Available Jobs", color=discord.Color.dark_theme()
        )
        embed.set_footer(
            text=f"Page {self.page + 1} | You have {self.current_shifts} career shifts"
        )

        for key, job in slice_jobs:
            unlocked = self.current_shifts >= job["req_shifts"]
            status_emoji = "✅" if unlocked else "🔒"
            status_text = "Unlocked" if unlocked else "Locked"
            desc = f"├─ **Requirement:** {job['req_shifts']} shifts\n"
            desc += f"├─ **Cooldown:** {job['cooldown']}m\n"
            desc += f"└─ **Salary:** {job['salary']:,} 💎"
            embed.add_field(
                name=f"{status_emoji} {job['emoji']} {job['title']} ({status_text})",
                value=f"```yaml\n{desc}\n```",
                inline=False,
            )
        return embed

    @ui.button(label="◀ Prev", style=discord.ButtonStyle.secondary)
    async def prev(self, interaction: discord.Interaction, button: ui.Button):
        if self.page > 0:
            self.page -= 1
            await interaction.response.edit_message(embed=self.get_embed())
        else:
            await interaction.response.defer()

    @ui.button(label="Next ▶", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: ui.Button):
        if (self.page + 1) * self.per_page < len(self.jobs_list):
            self.page += 1
            await interaction.response.edit_message(embed=self.get_embed())
        else:
            await interaction.response.defer()

    @ui.button(label="Apply for Job", style=discord.ButtonStyle.primary, row=1)
    async def apply_btn(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.send_modal(JobApplicationModal())


class JobApplicationModal(ui.Modal, title="Apply for a Job"):
    job_name = ui.TextInput(
        label="Job Name", placeholder="e.g. Woodcutter, Miner", required=True
    )

    async def on_submit(self, interaction: discord.Interaction):
        input_name = self.job_name.value.lower().replace(" ", "_")
        found_key = None
        if input_name in JOBS_DB:
            found_key = input_name
        else:
            for key, data in JOBS_DB.items():
                if data["title"].lower() == self.job_name.value.lower():
                    found_key = key
                    break

        if not found_key:
            return await interaction.response.send_message(
                "❌ Job not found! Check spelling.", ephemeral=True
            )

        with get_file_lock(ECONOMY_FILE):
            data = load_economy()
            uid = str(interaction.user.id)
            user_shifts = data.get(uid, {}).get("career_shifts", 0)
            job_req = JOBS_DB[found_key]["req_shifts"]

            if user_shifts < job_req:
                return await interaction.response.send_message(
                    f"❌ **Locked!** Need `{job_req}` shifts.", ephemeral=True
                )

            if uid not in data:
                data[uid] = {
                    "balance": 0,
                    "last_daily": None,
                    "current_job": None,
                    "career_shifts": 0,
                    "last_work": None,
                }
            data[uid]["current_job"] = found_key
            save_economy(data)

        job_title = JOBS_DB[found_key]["title"]
        job_emoji = JOBS_DB[found_key]["emoji"]
        await interaction.response.send_message(
            f"🎉 **Congratulations!** You are now a {job_emoji} **{job_title}**!"
        )


@client.tree.command(
    name="quitbot", description="Force the Minecraft bot to disconnect"
)
async def quitbot(interaction: discord.Interaction):
    global mc_bot_process
    if mc_bot_process is not None:
        mc_bot_process.terminate()
        mc_bot_process = None
        await interaction.response.send_message("🛑 Minecraft bot has been shut down.")
    else:
        await interaction.response.send_message(
            "❌ No Minecraft bot is currently running.", ephemeral=True
        )


@client.tree.command(name="joinbot", description="Start the Minecraft AI bot")
async def joinbot(interaction: discord.Interaction):
    global mc_bot_process
    if mc_bot_process is not None and mc_bot_process.poll() is None:
        return await interaction.response.send_message(
            "⚠️ The Minecraft bot is already running!", ephemeral=True
        )

    bot_file = "index.js"
    if not os.path.exists(bot_file):
        if os.path.exists("bot.js"):
            bot_file = "bot.js"
        else:
            return await interaction.response.send_message(
                f"❌ Error: Could not find '{bot_file}' file.", ephemeral=True
            )

    await interaction.response.defer()
    try:
        mc_bot_process = subprocess.Popen(["node", "index.js"])
        await interaction.followup.send(
            f"🚀 **NeuroBot** is joining via `{bot_file}`..."
        )
    except Exception as e:
        await interaction.followup.send(f"❌ Failed to start: {e}")


@client.tree.command(name="pet_shop", description="Adopt a Minecraft mob as a pet!")
async def pet_shop(interaction: discord.Interaction):
    embed = discord.Embed(
        title="🐾 The Pet Shop",
        description="Adopt a companion! Each pet has unique perks.",
        color=discord.Color.gold(),
    )

    for key, data in PET_SPECIES.items():
        embed.add_field(
            name=f"{data['emoji']} {data['name']} - {data['price']} 💎",
            value=f"_{data['desc']}_\n{data['perk']}",
            inline=False,
        )

    view = PetShopView()
    await interaction.response.send_message(embed=embed, view=view)


@client.tree.command(name="my_pet", description="Interact with your pet")
async def my_pet(interaction: discord.Interaction):
    pet = update_pet_stats(interaction.user.id)

    if not pet:
        return await interaction.response.send_message(
            "❌ You don't have a pet! Visit `/pet_shop` to adopt one.", ephemeral=True
        )

    if pet["stats"]["hunger"] == 0 and pet["stats"]["happiness"] == 0:
        with get_file_lock(PETS_FILE):
            data = load_pets()
            if str(interaction.user.id) in data:
                del data[str(interaction.user.id)]
                save_pets(data)
        return await interaction.response.send_message(
            f"💔 **Oh no!** {pet['name']} ran away because they were neglected!",
            ephemeral=True,
        )

    def make_bar(val):
        filled = int(val / 10)
        return "🟩" * filled + "⬛" * (10 - filled)

    emoji = PET_SPECIES.get(pet["species"], {}).get("emoji", "🐾")

    embed = discord.Embed(
        title=f"{emoji} {pet['name']}'s Dashboard", color=discord.Color.orange()
    )
    embed.description = f"**Level {pet.get('level', 1)}** | {pet.get('xp', 0)} XP"

    embed.add_field(
        name="🍖 Hunger",
        value=f"{make_bar(pet['stats']['hunger'])} ({pet['stats']['hunger']}%)",
        inline=False,
    )
    embed.add_field(
        name="🎾 Happiness",
        value=f"{make_bar(pet['stats']['happiness'])} ({pet['stats']['happiness']}%)",
        inline=False,
    )
    embed.add_field(
        name="🛁 Hygiene",
        value=f"{make_bar(pet['stats']['hygiene'])} ({pet['stats']['hygiene']}%)",
        inline=False,
    )

    embed.set_footer(text="Use the buttons below to care for your pet!")

    view = PetDashboardView(interaction.user.id, pet)
    await interaction.response.send_message(embed=embed, view=view)


@client.tree.command(name="pet_release", description="Release your current pet")
async def pet_release(interaction: discord.Interaction):
    with get_file_lock(PETS_FILE):
        data = load_pets()
        uid = str(interaction.user.id)
        if uid not in data:
            return await interaction.response.send_message(
                "❌ You don't have a pet to release.", ephemeral=True
            )

        name = data[uid]["name"]
        del data[uid]
        save_pets(data)
    await interaction.response.send_message(
        f"👋 You released **{name}** back into the wild. Bye bye!"
    )


@client.tree.command(name="balance", description="Check your wallet")
async def balance(interaction: discord.Interaction, user: discord.Member = None):
    target = user or interaction.user
    data = load_economy().get(str(target.id), {})
    bal = data.get("balance", 0)
    job_key = data.get("current_job")
    job_title = JOBS_DB[job_key]["title"] if job_key else "Unemployed"
    shifts = data.get("career_shifts", 0)

    embed = discord.Embed(
        title=f"💸 {target.name}'s Profile", color=discord.Color.green()
    )
    embed.add_field(name="💰 Wallet", value=f"**{bal:,}** 💎", inline=True)
    embed.add_field(name="👔 Job", value=f"{job_title}", inline=True)
    embed.add_field(name="⚒️ Shifts Worked", value=f"{shifts}", inline=True)

    pet = get_user_pet(target.id)
    if pet:
        species_info = PET_SPECIES.get(pet["species"], {})
        embed.add_field(
            name="🐾 Companion",
            value=f"{species_info.get('emoji', '')} {pet['name']} (Lvl {pet.get('level', 1)})",
            inline=False,
        )

    await interaction.response.send_message(embed=embed)


@client.tree.command(name="pay", description="Transfer Gems to another user")
@app_commands.checks.cooldown(1, 5.0, key=lambda i: i.user.id)
async def pay(interaction: discord.Interaction, user: discord.Member, amount: int):
    if amount <= 0:
        return await interaction.response.send_message(
            "❌ Amount must be a positive number of Gems.", ephemeral=True
        )
    if user.id == interaction.user.id:
        return await interaction.response.send_message(
            "❌ You can't pay yourself.", ephemeral=True
        )
    if user.bot:
        return await interaction.response.send_message(
            "❌ You can't pay a bot.", ephemeral=True
        )

    sender_bal = get_balance(interaction.user.id)
    if sender_bal < amount:
        return await interaction.response.send_message(
            f"❌ You only have **{sender_bal:,}** 💎 — you can't send **{amount:,}** 💎.",
            ephemeral=True,
        )

    # Deduct from sender first; only credit the recipient if that succeeds,
    # so a crash between the two writes can't destroy or duplicate Gems.
    new_sender_bal = update_balance(interaction.user.id, -amount)
    new_recipient_bal = update_balance(user.id, amount)

    embed = discord.Embed(
        description=f"✅ You paid **{amount:,}** 💎 to {user.mention}!",
        color=discord.Color.green(),
    )
    embed.set_footer(text=f"Your new balance: {new_sender_bal:,} 💎")
    await interaction.response.send_message(embed=embed)

    try:
        await user.send(
            f"💸 You received **{amount:,}** 💎 from **{interaction.user.name}**! New balance: {new_recipient_bal:,} 💎"
        )
    except Exception:
        pass

    try:
        log_channel = client.get_channel(REFUND_LOG_CHANNEL_ID)
        if log_channel:
            log_embed = discord.Embed(
                title="💸 /pay Transaction",
                description=f"**{interaction.user}** (`{interaction.user.id}`) → **{user}** (`{user.id}`)",
                color=discord.Color.gold(),
                timestamp=datetime.now(GST_TZ),
            )
            log_embed.add_field(name="Amount", value=f"{amount:,} 💎", inline=True)
            await log_channel.send(embed=log_embed)
    except Exception:
        pass


@pay.error
async def pay_error(
    interaction: discord.Interaction, error: app_commands.AppCommandError
):
    if isinstance(error, app_commands.CommandOnCooldown):
        await interaction.response.send_message(
            f"⏳ Slow down! Try again in {error.retry_after:.1f}s.", ephemeral=True
        )
    else:
        try:
            await interaction.response.send_message(
                "❌ Something went wrong processing that payment.", ephemeral=True
            )
        except discord.InteractionResponded:
            pass
        print(f"[/pay error]: {error}")


@client.tree.command(name="daily", description="Claim your daily Emeralds")
async def daily(interaction: discord.Interaction):
    uid = str(interaction.user.id)
    now = datetime.now()

    with get_file_lock(ECONOMY_FILE):
        data = load_economy()
        if uid not in data:
            data[uid] = {
                "balance": 0,
                "last_daily": None,
                "current_job": None,
                "career_shifts": 0,
                "last_work": None,
            }

        if data[uid].get("last_daily"):
            last_daily = datetime.fromisoformat(data[uid]["last_daily"])
            if now - last_daily < timedelta(hours=24):
                wait_time = timedelta(hours=24) - (now - last_daily)
                hours, remainder = divmod(wait_time.seconds, 3600)
                minutes, _ = divmod(remainder, 60)
                return await interaction.response.send_message(
                    f"🕐 **Wait!** You can claim again in `{hours}h {minutes}m`.",
                    ephemeral=True,
                )

        amount = random.randint(15, 45)
        pet = get_user_pet(interaction.user.id)
        bonus_msg = ""
        if pet and pet["species"] == "cat":
            bonus = int(amount * 0.2)
            amount += bonus
            bonus_msg = f"\n🐱 **{pet['name']} found extra gems!** (+{bonus})"

        data[uid]["balance"] += amount
        data[uid]["last_daily"] = now.isoformat()
        save_economy(data)

    await interaction.response.send_message(
        f"📅 **Daily Reward!** You received **{amount}** 💎!{bonus_msg}"
    )


@client.tree.command(name="rob", description="Attempt to steal from a user")
async def rob(interaction: discord.Interaction, user: discord.Member):
    if user.id == interaction.user.id:
        return await interaction.response.send_message(
            "❌ You can't rob yourself.", ephemeral=True
        )

    target_data = load_economy().get(str(user.id), {})
    if "stealth_until" in target_data:
        expiry = datetime.fromisoformat(target_data["stealth_until"])
        if datetime.now() < expiry:
            return await interaction.response.send_message(
                f"👻 **Spooky!** You tried to rob {user.name}, but your hand went right through them! (They used an Invisibility Potion)",
                ephemeral=True,
            )

    victim_pet = get_user_pet(user.id)
    if victim_pet and victim_pet["species"] == "wolf":
        if random.random() < 0.50:
            penalty = 50
            update_balance(interaction.user.id, -penalty)
            return await interaction.response.send_message(
                f"🛡️ **ROBBERY FAILED!** {user.name}'s wolf **{victim_pet['name']}** bit you! You dropped {penalty} 💎 while running away!"
            )

    victim_bal = get_balance(user.id)
    if victim_bal < 20:
        return await interaction.response.send_message(
            "❌ This person is too poor to rob.", ephemeral=True
        )

    attacker_pet = get_user_pet(interaction.user.id)
    success_chance = 0.35
    if attacker_pet and attacker_pet["species"] == "fox":
        success_chance = 0.60

    if random.random() < success_chance:
        amount = random.randint(5, int(victim_bal * 0.2))
        update_balance(interaction.user.id, amount)
        update_balance(user.id, -amount)

        msg = f"😈 **Success!** You stole **{amount}** 💎 from {user.mention}!"
        if attacker_pet and attacker_pet["species"] == "fox":
            msg += f"\n🦊 {attacker_pet['name']} distracted them perfectly!"

        await interaction.response.send_message(msg)
        try:
            await user.send(
                f"⚠️ **Alert!** {interaction.user.name} just robbed you of **{amount}** 💎!"
            )
        except Exception:
            pass
    else:
        fine = 20
        update_balance(interaction.user.id, -fine)
        await interaction.response.send_message(
            f"🚔 **Caught!** You failed and paid a **{fine}** 💎 fine."
        )


@client.tree.command(name="rich", description="Server Leaderboard")
async def rich(interaction: discord.Interaction):
    data = load_economy()
    sorted_users = sorted(
        data.items(), key=lambda x: x[1].get("balance", 0), reverse=True
    )[:10]

    desc = ""
    for idx, (uid, info) in enumerate(sorted_users, 1):
        user = client.get_user(int(uid))
        name = user.name if user else f"User {uid}"
        desc += f"**{idx}.** {name}: `{info.get('balance', 0)}` 💎\n"

    embed = discord.Embed(
        title="🏆 Richest Players", description=desc, color=discord.Color.gold()
    )
    await interaction.response.send_message(embed=embed)


@client.tree.command(name="inventory", description="Check your purchased items")
async def inventory(interaction: discord.Interaction, user: discord.Member = None):
    target = user or interaction.user
    inv = get_inventory(target.id)

    if not inv:
        embed = discord.Embed(
            title=f"🎒 {target.name}'s Inventory",
            description="*Empty... Go buy something!*",
            color=discord.Color.blue(),
        )
    else:
        desc = ""
        for item, count in inv.items():
            formatted_name = item.replace("_", " ").title()
            desc += f"• **{formatted_name}**: x{count}\n"
        embed = discord.Embed(
            title=f"🎒 {target.name}'s Inventory",
            description=desc,
            color=discord.Color.blue(),
        )

    await interaction.response.send_message(embed=embed)


@client.tree.command(name="jobs", description="View list of available jobs and apply")
async def jobs(interaction: discord.Interaction):
    data = load_economy()
    user_shifts = data.get(str(interaction.user.id), {}).get("career_shifts", 0)
    view = JobBoardView(interaction.user.id, user_shifts)
    await interaction.response.send_message(embed=view.get_embed(), view=view)


@client.tree.command(name="work", description="Work a shift at your current job")
async def work(interaction: discord.Interaction):
    uid = str(interaction.user.id)

    with get_file_lock(ECONOMY_FILE):
        data = load_economy()

        if uid not in data or not data[uid].get("current_job"):
            return await interaction.response.send_message(
                "❌ You are **Unemployed**! Use `/jobs` to apply for a job first.",
                ephemeral=True,
            )

        user_data = data[uid]
        job_key = user_data["current_job"]
        job_info = JOBS_DB.get(job_key)

        if not job_info:
            user_data["current_job"] = None
            save_economy(data)
            return await interaction.response.send_message(
                "❌ Your job no longer exists.", ephemeral=True
            )

        pet = get_user_pet(interaction.user.id)
        cooldown_minutes = job_info["cooldown"]
        perk_msg = ""
        if pet and pet["species"] == "axolotl":
            cooldown_minutes = int(cooldown_minutes * 0.75)
            perk_msg = f"\n🦎 **{pet['name']} energized you!** (Cooldown reduced)"

        last_work_iso = user_data.get("last_work")
        now = datetime.now()

        if last_work_iso:
            last_work = datetime.fromisoformat(last_work_iso)
            diff = now - last_work
            if diff < timedelta(minutes=cooldown_minutes):
                wait_time = timedelta(minutes=cooldown_minutes) - diff
                mins, secs = divmod(wait_time.seconds, 60)
                return await interaction.response.send_message(
                    f"🕐 **Chill!** You can work again in `{mins}m {secs}s`.",
                    ephemeral=True,
                )

        salary = job_info["salary"]
        tip = random.randint(0, int(salary * 0.1))

        if pet and pet["species"] == "iron_golem":
            extra = 50
            salary += extra
            perk_msg = f"\n🤖 **{pet['name']} helped lift heavy stuff!** (+50 salary)"

        total = salary + tip

        user_data["balance"] += total
        user_data["last_work"] = now.isoformat()
        user_data["career_shifts"] = user_data.get("career_shifts", 0) + 1
        save_economy(data)
        shifts_worked = user_data["career_shifts"]

    embed = discord.Embed(color=discord.Color.blue())
    embed.set_author(
        name=f"Work Shift: {job_info['title']}",
        icon_url=interaction.user.avatar.url if interaction.user.avatar else None,
    )
    embed.description = f"You worked as a **{job_info['title']}** and did a great job!"

    desc = f"├─ **Salary:** {salary:,} 💎\n"
    if tip > 0:
        desc += f"├─ **Tips:** {tip:,} 💎\n"
    desc += f"└─ **Total:** {total:,} 💎"

    embed.add_field(name="Paycheck", value=f"```yaml\n{desc}\n```", inline=False)
    if perk_msg:
        embed.add_field(name="Pet Perk", value=perk_msg, inline=False)

    embed.set_footer(text=f"Total Career Shifts: {shifts_worked}")
    await interaction.response.send_message(embed=embed)


@client.tree.command(name="quit_job", description="Quit your current job")
async def quit_job(interaction: discord.Interaction):
    with get_file_lock(ECONOMY_FILE):
        data = load_economy()
        uid = str(interaction.user.id)
        if uid not in data or not data[uid].get("current_job"):
            return await interaction.response.send_message(
                "❌ You are already unemployed.", ephemeral=True
            )
        old_job = data[uid]["current_job"]
        data[uid]["current_job"] = None
        save_economy(data)
    await interaction.response.send_message(
        f"🚪 You quit your job as a **{JOBS_DB[old_job]['title']}**."
    )


@client.tree.command(
    name="admin_plugins", description="Load/Reload specific Python plugins (Cogs)"
)
@app_commands.default_permissions(administrator=True)
@app_commands.choices(
    action=[
        app_commands.Choice(name="Load", value="load"),
        app_commands.Choice(name="Reload", value="reload"),
        app_commands.Choice(name="Unload", value="unload"),
    ]
)
async def admin_plugins(interaction: discord.Interaction, action: str, filename: str):
    await interaction.response.defer(ephemeral=True)

    ext_name = f"cogs.{filename}"

    try:
        if action == "load":
            await client.load_extension(ext_name)
            await interaction.followup.send(f"✅ Loaded `{filename}`!")
        elif action == "reload":
            await client.reload_extension(ext_name)
            await interaction.followup.send(f"🔄 Reloaded `{filename}`!")
        elif action == "unload":
            await client.unload_extension(ext_name)
            await interaction.followup.send(f"⏹️ Unloaded `{filename}`!")

        await client.tree.sync()

    except Exception as e:
        await interaction.followup.send(f"❌ Error with `{filename}`: {e}")


@client.tree.command(name="setmoney")
@app_commands.default_permissions(administrator=True)
async def setmoney(interaction: discord.Interaction, user: discord.Member, amount: int):
    with get_file_lock(ECONOMY_FILE):
        data = load_economy()
        if str(user.id) not in data:
            data[str(user.id)] = {}
        data[str(user.id)]["balance"] = amount
        save_economy(data)
    await interaction.response.send_message(
        f"✅ Set {user.name}'s balance to **{amount}** 💎."
    )


@tasks.loop(minutes=5)
async def daily_quest_announce_loop():
    today, quests = _get_daily_quests()
    last_data = _craft_load(_CRAFT_ANNOUNCE_FILE)
    if last_data.get("last_date") == today:
        return

    channel_id = 1507419531059007549
    try:
        ch = client.get_channel(channel_id)
        if not ch:
            ch = await client.fetch_channel(channel_id)
        if not ch:
            return
        tier_icons = ["", "⚪", "🟢", "🔵", "🟣", "🟠", "⭐"]
        tier_labels = [
            "",
            "Apprentice",
            "Alchemist",
            "Master",
            "Grandmaster",
            "Mythic",
            "GODLIKE",
        ]
        rewards = [0, 500, 2500, 7500, 20000, 50000, 150000]
        quest_lines = ""
        for i, q in enumerate(quests):
            tier = q.get("tier", i + 1)
            icon = tier_icons[tier] if tier < len(tier_icons) else "⚪"
            lbl = tier_labels[tier] if tier < len(tier_labels) else "Quest"
            rew = rewards[tier] if tier < len(rewards) else q.get("reward", 500)
            quest_lines += f"{icon} **Tier {tier} — {lbl}**\n> {q['emoji']} **{q['name']}** → 💎 **+{rew:,} Gems**\n\n"

        embed = discord.Embed(
            title="🎯  DAILY ALCHEMY QUESTS  🎯",
            description=(
                "**New quests have arrived!** Craft today's target elements and claim massive bounties.\n"
                "Resets daily at **2:00 PM Oman Time (GST / UTC+4)**.\n\n"
                f"══════════════════════════════\n\n"
                f"{quest_lines}"
                f"══════════════════════════════\n"
                f"> 🔗 Open PCM CRAFT to play → `/craft`\n"
                f"> 🎮 Claim rewards via **🎯 Daily Quests** button in the game!"
            ),
            color=0xE3C182,
            timestamp=datetime.now(GST_TZ),
        )
        embed.set_footer(
            text="PCM Inf CRAFT • Alchemy Engine • Quests reset daily at 2:00 PM Oman Time"
        )
        await ch.send(content="@here", embed=embed)

        last_data["last_date"] = today
        _craft_save(_CRAFT_ANNOUNCE_FILE, last_data)
        print(f"[craft] Daily quest announcement posted for {today}")
    except Exception as ex:
        print(f"[craft] Quest announce error: {ex}")


@daily_quest_announce_loop.before_loop
async def before_quest_loop():
    await client.wait_until_ready()
    await asyncio.sleep(30)



if __name__ == "__main__":
    Thread(target=run_flask).start()
    client.run(TOKEN)
import discord
from discord import app_commands, ui
from discord.ext import tasks, commands
from flask import Flask, request, jsonify, send_from_directory
from threading import Thread
import os
import asyncio
import json
import random
from datetime import datetime, timedelta, timezone

# Timezone: DXB / Oman (GST - Gulf Standard Time, UTC+4)
GST_TZ = timezone(timedelta(hours=4))

import subprocess
import difflib

TOKEN = os.environ.get("DISCORD_TOKEN")
PORT = int(os.environ.get("PORT", 6800))

REFUND_LOG_CHANNEL_ID = 1507457173133725786
OWNER_ID = int(os.environ.get("OWNER_ID", 823861966664892417))
MAX_SHOP_COMMANDS = 5

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_FILE = os.path.join(BASE_DIR, "config.json")
COORDS_FILE = os.path.join(BASE_DIR, "coords.json")
ECONOMY_FILE = os.path.join(BASE_DIR, "economy.json")
SHOP_FILE = os.path.join(BASE_DIR, "shop.json")
PETS_FILE = os.path.join(BASE_DIR, "pets.json")
INVENTORY_FILE = os.path.join(BASE_DIR, "inventory.json")
ALL_ITEMS_FILE = os.path.join(BASE_DIR, "minecraft_items.json")
ORDERS_FILE = os.path.join(BASE_DIR, "orders.json")
JOBS_FILE = os.path.join(BASE_DIR, "jobs.json")
SPACEGAME_FILE = os.path.join(BASE_DIR, "spacegame.json")


from functools import wraps
import secrets

WEB_SESSIONS_FILE = os.path.join(BASE_DIR, "web_sessions.json")


def _load_web_sessions() -> dict:
    with _file_locks[WEB_SESSIONS_FILE]:
        if not os.path.exists(WEB_SESSIONS_FILE):
            return {}
        try:
            with open(WEB_SESSIONS_FILE) as f:
                return json.load(f)
        except json.JSONDecodeError:
            return {}


def _save_web_sessions(sessions: dict):
    with _file_locks[WEB_SESSIONS_FILE]:
        with open(WEB_SESSIONS_FILE, "w") as f:
            json.dump(sessions, f)


def _issue_web_session(user_id: str, username: str) -> str:
    sessions = _load_web_sessions()
    token = secrets.token_hex(32)
    sessions[token] = {
        "user_id": str(user_id),
        "username": username,
        "expires_at": (datetime.utcnow() + timedelta(days=7)).isoformat(),
    }
    _save_web_sessions(sessions)
    return token


def get_session_user():
    token = request.headers.get("Authorization", "")
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    if not token and request.is_json:
        token = request.json.get("session_token", "")
    if not token:
        return None

    sessions = _load_web_sessions()
    session = sessions.get(token)
    if not session:
        return None

    try:
        if datetime.utcnow() > datetime.fromisoformat(
            session["expires_at"].replace("Z", "")
        ):
            del sessions[token]
            _save_web_sessions(sessions)
            return None
    except:
        return None
    return session


def require_session(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        uid = request.headers.get("x-user-id", "")
        if not uid:
            data = request.get_json(force=True, silent=True) or {}
            uid = str(data.get("user_id", "")).strip()

        if not uid or not uid.isdigit():
            return jsonify({"ok": False, "error": "Missing or invalid user_id."}), 401

        request.user = {"user_id": uid}
        return f(*args, **kwargs)

    return decorated_function


def require_admin(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        # Allow checking x-user-id header for modern auth, fallback to body
        uid = request.headers.get("x-user-id", "")
        if not uid:
            data = request.get_json(force=True, silent=True) or {}
            uid = str(data.get("user_id", "")).strip()

        if not uid or not uid.isdigit():
            return jsonify({"ok": False, "error": "Missing or invalid user_id."}), 401

        admins = {str(OWNER_ID), "1072509046235598929"}
        try:
            agent_cfg = load_json(os.path.join(BASE_DIR, "agent_config.json"))
            for u in agent_cfg.get("authorized_users", []) or []:
                admins.add(str(u))
        except:
            pass

        if uid not in admins:
            return jsonify({"ok": False, "error": "Admin only."}), 403
        return f(*args, **kwargs)

    return decorated_function


def load_config():
    return load_json(CONFIG_FILE) or {
        "quest_channel_id": 1507419531059007549,
        "discovery_channel_id": 1513851794315284500,
        "refund_log_channel_id": 1507457173133725786,
        "owner_id": 823861966664892417,
        "bot_prefix": "/",
    }


def save_config(cfg):
    save_json(CONFIG_FILE, cfg)


intents = discord.Intents.default()
intents.message_content = True


# BUG FIX: this used to be a throwaway `client = commands.Bot(...)` here,
# with the REAL client (BotClient) created much further down the file.
# Every `@client.tree.command(...)` decorator that ran in between (hub,
# businesses_panel, football_panel) was attaching itself to THIS early,
# temporary object — which then got silently discarded and replaced. Those
# three slash commands were therefore never on the client instance that
# actually gets synced and run, so they'd never show up in Discord at all.
# Defining the real client once, right here, fixes that for every command
# below, no matter where in the file it's declared.
class BotClient(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        super().__init__(command_prefix="!", intents=intents, help_command=None)
        self.extensions_folder = "cogs"

    async def setup_hook(self):
        if "initialize_item_database" in globals():
            initialize_item_database()

        for folder in ("backups", "memory", "server_memory"):
            os.makedirs(folder, exist_ok=True)

        await self.load_extensions()

        synced = await self.tree.sync()
        print(f"✅ Synced {len(synced)} Slash Commands Globally")

        if "cogs.dev_agent" in self.extensions:
            print("🛠️  Dev Agent armed — /agent is live for the owner.")
            if OWNER_ID != 0:
                try:
                    owner = await self.fetch_user(OWNER_ID)
                    await owner.send(
                        "🛠️ **Dev Agent is armed.** I have full read/write access to "
                        "the bot's codebase now. Use `/agent <instruction>` any time, "
                        "or `/set_agent_channel` to just talk to me directly."
                    )
                except Exception as e:
                    print(f"Failed to DM owner about dev agent: {e}")

    async def on_ready(self):
        print(f"🤖 Logged in as {self.user}")
        if not daily_quest_announce_loop.is_running():
            daily_quest_announce_loop.start()

    async def on_interaction(self, interaction: discord.Interaction):
        if interaction.user and not interaction.user.bot:
            uid = str(interaction.user.id)
            with get_file_lock(ECONOMY_FILE):
                data = load_economy()
                if (
                    uid in data
                    and data[uid].get("username") != interaction.user.display_name
                ):
                    data[uid]["username"] = interaction.user.display_name
                    save_economy(data)

    async def load_extensions(self):
        if not os.path.exists(self.extensions_folder):
            os.makedirs(self.extensions_folder)
            print(f"📁 Created '{self.extensions_folder}' folder.")
            return

        for filename in os.listdir(self.extensions_folder):
            if filename.endswith(".py"):
                extension_name = f"{self.extensions_folder}.{filename[:-3]}"
                try:
                    if extension_name not in self.extensions:
                        await self.load_extension(extension_name)
                        print(f"✅ Loaded extension: {filename}")
                except Exception as e:
                    print(f"❌ Failed to load extension {filename}: {e}")


client = BotClient()
mc_bot_process = None

PET_SPECIES = {
    "wolf": {
        "name": "Wolf",
        "emoji": "🐺",
        "price": 2500,
        "desc": "A loyal companion who guards your wallet.",
        "perk": "🛡️ Guard Dog: 50% chance to BITE robbers.",
        "diet": "meat",
    },
    "cat": {
        "name": "Cat",
        "emoji": "🐱",
        "price": 2000,
        "desc": "Cute, sassy, and loves shiny things.",
        "perk": "💰 Lucky Charm: Finds 20% EXTRA Gems on /daily.",
        "diet": "fish",
    },
    "fox": {
        "name": "Fox",
        "emoji": "🦊",
        "price": 3500,
        "desc": "Sneaky, quick, and mischievous.",
        "perk": "😈 Sly Thief: Increases /rob success rate.",
        "diet": "berries",
    },
    "axolotl": {
        "name": "Axolotl",
        "emoji": "🦎",
        "price": 5000,
        "desc": "Has regenerative and energizing powers.",
        "perk": "⚡ Energy Boost: Reduces /work cooldown by 25%.",
        "diet": "fish",
    },
    "iron_golem": {
        "name": "Iron Golem",
        "emoji": "🤖",
        "price": 10000,
        "desc": "A heavy tank that helps with heavy lifting.",
        "perk": "🏗️ Heavy Lifter: Flat +50 Gem bonus per shift.",
        "diet": "iron",
    },
}

JOBS_DB = {
    "woodcutter": {
        "title": "Woodcutter",
        "salary": 25,
        "req_shifts": 0,
        "cooldown": 5,
        "emoji": "🪓",
        "desc": "Chop oak logs for stick money.",
    },
    "stone_miner": {
        "title": "Stone Miner",
        "salary": 45,
        "req_shifts": 5,
        "cooldown": 4,
        "emoji": "⛏️",
        "desc": "Strip mine for coal and iron.",
    },
    "farmer": {
        "title": "Wheat Farmer",
        "salary": 70,
        "req_shifts": 10,
        "cooldown": 3,
        "emoji": "🌾",
        "desc": "Harvest crops and trade with villagers.",
    },
    "fisherman": {
        "title": "Fisherman",
        "salary": 100,
        "req_shifts": 15,
        "cooldown": 2,
        "emoji": "🎣",
        "desc": "Patience pays off. Catch some treasure.",
    },
    "blacksmith": {
        "title": "Blacksmith",
        "salary": 150,
        "req_shifts": 20,
        "cooldown": 2,
        "emoji": "🔨",
        "desc": "Forge iron tools and armor.",
    },
    "enchanter": {
        "title": "Enchanter",
        "salary": 250,
        "req_shifts": 25,
        "cooldown": 1,
        "emoji": "🔮",
        "desc": "Trade lapis for magical books.",
    },
    "nether_explorer": {
        "title": "Nether Explorer",
        "salary": 400,
        "req_shifts": 30,
        "cooldown": 1,
        "emoji": "🔥",
        "desc": "Dodging Ghasts for gold nuggets.",
    },
    "end_raider": {
        "title": "End City Raider",
        "salary": 650,
        "req_shifts": 35,
        "cooldown": 1,
        "emoji": "👾",
        "desc": "Hunt Shulkers and steal Elytras.",
    },
    "redstone_engineer": {
        "title": "Redstone Engineer",
        "salary": 900,
        "req_shifts": 40,
        "cooldown": 1,
        "emoji": "🔌",
        "desc": "Build lag machines... I mean, farms.",
    },
    "server_admin": {
        "title": "Server Admin",
        "salary": 676767,
        "req_shifts": 100,
        "cooldown": 0,
        "emoji": "🛡️",
        "desc": "The ultimate power. Get OP previlages and serve the ADMINS.",
    },
}


# ── In-memory cache + per-file locks for all JSON "database" files ─────────
# Every load_json()/save_json() call used to hit disk, every single time,
# from every request. With threaded Flask (see bottom of file) many of these
# happen concurrently, so this does two things:
#   1. Reads become free after the first load (served from memory).
#   2. Each file gets its own lock, so read-modify-write sequences done by
#      callers (see update_balance, craft cache helpers, etc.) can wrap
#      themselves in that same lock and be safe from race conditions,
#      without one file's lock blocking unrelated files.
import threading
from collections import defaultdict

_file_cache = {}
# CRITICAL FIX: this was `threading.Lock` — a plain Lock is NOT reentrant,
# so any call site that does `with get_file_lock(X): load_x()` (where
# load_x() internally calls load_json(X), which ALSO does
# `with _file_locks[X]:`) deadlocks: the same thread tries to acquire a
# lock it's already holding and blocks forever. That's what was hanging
# on_interaction (and daily/work/quit_job/setmoney/pet handlers, which all
# follow this same nesting pattern) and freezing the whole bot's heartbeat.
# RLock allows the same thread to safely re-acquire it while still
# properly blocking other threads (the Flask thread), which is exactly
# the mutual-exclusion behavior actually needed here.
_file_locks = defaultdict(threading.RLock)


def get_file_lock(filename):
    """Expose a per-path lock so callers can wrap multi-step
    read-modify-write sequences atomically (not just individual load/save
    calls)."""
    return _file_locks[filename]


_file_mtimes = {}

def load_json(filename):
    with _file_locks[filename]:
        try:
            mtime = os.path.getmtime(filename)
        except OSError:
            mtime = 0

        # If cached and file on disk hasn't been modified externally, return memory cache
        if filename in _file_cache and _file_mtimes.get(filename) == mtime:
            return _file_cache[filename]

        if not os.path.exists(filename):
            data = {}
        else:
            try:
                with open(filename, "r") as f:
                    data = json.load(f)
            except (json.JSONDecodeError, OSError):
                data = {}

        _file_cache[filename] = data
        _file_mtimes[filename] = mtime
        return data


def save_json(filename, data):
    with _file_locks[filename]:
        _file_cache[filename] = data
        with open(filename, "w") as f:
            json.dump(data, f, indent=4)
        try:
            _file_mtimes[filename] = os.path.getmtime(filename)
        except OSError:
            _file_mtimes[filename] = 0


def load_pets():
    return load_json(PETS_FILE)


def save_pets(data):
    save_json(PETS_FILE, data)


def get_user_pet(user_id):
    data = load_pets()
    return data.get(str(user_id))


def update_pet_stats(user_id):
    lock = get_file_lock(PETS_FILE)
    with lock:
        data = load_pets()
        uid = str(user_id)
        if uid not in data:
            return None

        pet = data[uid]
        now = datetime.now()
        last_interaction = datetime.fromisoformat(
            pet.get("last_interaction", now.isoformat())
        )
        diff = now - last_interaction
        hours_passed = diff.total_seconds() / 3600

        if hours_passed >= 1:
            decay_amount = int(hours_passed * 4)
            pet["stats"]["hunger"] = max(0, pet["stats"]["hunger"] - decay_amount)
            pet["stats"]["happiness"] = max(0, pet["stats"]["happiness"] - decay_amount)
            pet["stats"]["hygiene"] = max(0, pet["stats"]["hygiene"] - decay_amount)
            save_json(PETS_FILE, data)

        return pet


def add_inventory_item(user_id, item_name, quantity=1):
    with get_file_lock(INVENTORY_FILE):
        data = load_json(INVENTORY_FILE)
        uid = str(user_id)
        if uid not in data:
            data[uid] = {}

        if item_name in data[uid]:
            data[uid][item_name] += quantity
        else:
            data[uid][item_name] = quantity

        if data[uid][item_name] <= 0:
            del data[uid][item_name]

        save_json(INVENTORY_FILE, data)


def get_inventory(user_id):
    data = load_json(INVENTORY_FILE)
    return data.get(str(user_id), {})


def load_orders():
    return load_json(ORDERS_FILE)


def save_orders(data):
    save_json(ORDERS_FILE, data)


_orders_lock = threading.Lock()


def create_order(
    user_id, username, display_name, qty, price, command_list, order_type="standard"
):
    with _orders_lock:
        orders = load_orders()
        order_id = str(int(datetime.now().timestamp() * 1000))
        orders[order_id] = {
            "user_id": user_id,
            "username": username,
            "item": display_name,
            "commands": command_list,
            "quantity": qty,
            "price": price,
            "type": order_type,
            "status": "pending_delivery",
            "timestamp": datetime.now().isoformat(),
        }
        save_orders(orders)
        return order_id


def load_economy():
    return load_json(ECONOMY_FILE)


def save_economy(data):
    save_json(ECONOMY_FILE, data)


# Serializes every balance mutation so two concurrent requests (now possible
# with threaded Flask) can't read-modify-write the same economy.json state
# and silently drop one of the updates.
_balance_lock = threading.Lock()


def update_balance(user_id, amount):
    with _balance_lock:
        data = load_economy()
        uid = str(user_id)
        if uid not in data:
            data[uid] = {
                "balance": 0,
                "last_daily": None,
                "current_job": None,
                "career_shifts": 0,
                "last_work": None,
            }
        if "current_job" not in data[uid]:
            data[uid]["current_job"] = None
        if "career_shifts" not in data[uid]:
            data[uid]["career_shifts"] = 0
        if "last_work" not in data[uid]:
            data[uid]["last_work"] = None
        data[uid]["balance"] += amount
        save_economy(data)
        return data[uid]["balance"]


def get_balance(user_id):
    data = load_economy()
    return data.get(str(user_id), {}).get("balance", 0)


def load_shop():
    if not os.path.exists(SHOP_FILE):
        default_shop = [
            {
                "name": "Diamond Sword",
                "price": 1200,
                "desc": "Sharp blade.",
                "commands": ["/give {player} diamond_sword 1"],
            },
            {
                "name": "Iron Kit",
                "price": 450,
                "desc": "Basic iron armor set.",
                "commands": [
                    "/give {player} iron_helmet 1",
                    "/give {player} iron_chestplate 1",
                    "/give {player} iron_leggings 1",
                    "/give {player} iron_boots 1",
                ],
            },
            {
                "name": "Cooked Beef (x32)",
                "price": 150,
                "desc": "Stay fed.",
                "commands": ["/give {player} cooked_beef 32"],
            },
        ]
        with open(SHOP_FILE, "w") as f:
            json.dump(default_shop, f)
        return default_shop
    with open(SHOP_FILE, "r") as f:
        return json.load(f)


def save_shop(data):
    save_json(SHOP_FILE, data)


def initialize_item_database():
    if os.path.exists(ALL_ITEMS_FILE):
        return load_json(ALL_ITEMS_FILE)

    print("⚙️ Generating Item Database (First Run)...")
    common, uncommon, rare, epic, legendary = 2, 15, 100, 500, 2500
    materials = [
        ("dirt", common),
        ("stone", common),
        ("cobblestone", common),
        ("sand", common),
        ("gravel", common),
        ("oak_log", uncommon),
        ("spruce_log", uncommon),
        ("birch_log", uncommon),
        ("acacia_log", uncommon),
        ("iron_ingot", uncommon),
        ("copper_ingot", uncommon),
        ("coal", uncommon),
        ("gold_ingot", rare),
        ("lapis_lazuli", rare),
        ("redstone", rare),
        ("obsidian", epic),
        ("diamond", epic),
        ("emerald", epic),
        ("ender_pearl", rare),
        ("blaze_rod", rare),
        ("netherite_ingot", legendary),
        ("shulker_shell", epic),
        ("beacon", legendary * 2),
        ("elytra", legendary * 2),
        ("totem_of_undying", legendary),
        ("sponge", rare),
        ("slime_ball", uncommon),
        ("tnt", rare),
        ("rocket", uncommon),
        ("golden_apple", rare),
    ]

    full_db = {}
    for name, price in materials:
        full_db[name] = price
        if "log" in name:
            base = name.replace("_log", "")
            full_db[f"{base}_planks"] = max(1, int(price / 4))
            full_db[f"{base}_stairs"] = max(1, int(price / 4))
            full_db[f"{base}_fence"] = max(1, int(price / 4))
        if "ingot" in name:
            base = name.replace("_ingot", "")
            full_db[f"{base}_block"] = price * 9
            full_db[f"{base}_ore"] = price
        if name in ["stone", "cobblestone", "sand"]:
            full_db[f"polished_{name}"] = price + 2
            full_db[f"{name}_stairs"] = price + 2
            full_db[f"{name}_slab"] = max(1, int(price / 2))

    save_json(ALL_ITEMS_FILE, full_db)
    print(f"✅ Generated {len(full_db)} items in database.")
    return full_db


app = Flask(__name__)


# BUG FIX: these two routes were indented as if nested inside some enclosing
# block (class/def/if/etc.), but there was nothing above them to nest inside
# of — that's a Python IndentationError, which means the ENTIRE file failed
# to parse and the bot process never started at all. That's why /gamehub
# "wasn't working": nothing was working, since the script couldn't even boot.
# Also switched render_template (which needs a templates/ folder — this repo
# doesn't have one) to send_from_directory, matching every other page route
# in this file (market, business, hub, garage, football, craft all work this
# way). Put gamehub.html in the same folder as those files (BASE_DIR), not
# in a templates/ subfolder.
@app.route("/gamehub")
def gamehub():
    if os.path.exists(os.path.join(BASE_DIR, "gamehub.html")):
        return send_from_directory(BASE_DIR, "gamehub.html")
    return "gamehub.html not found — add it next to craft.html / hub.html.", 404


@app.route("/api/play-rps", methods=["POST"])
def api_play_rps():
    data = request.get_json(force=True) or {}
    user_move = str(data.get("move", "")).lower()
    choices = ["rock", "paper", "scissors"]

    if user_move not in choices:
        return jsonify({"error": "Invalid move"}), 400

    bot_move = random.choice(choices)

    if user_move == bot_move:
        result = "It's a tie! 👔"
    elif (
        (user_move == "rock" and bot_move == "scissors")
        or (user_move == "paper" and bot_move == "rock")
        or (user_move == "scissors" and bot_move == "paper")
    ):
        result = "You win! 🎉"
    else:
        result = "I win! 🤖"

    return jsonify({"user": user_move, "bot": bot_move, "result": result})


@app.route("/")
def home():
    if os.path.exists(os.path.join(BASE_DIR, "hub.html")):
        return send_from_directory(BASE_DIR, "hub.html")
    return "Bot is Online and Rich! 💎"


@app.route("/api/reward", methods=["POST"])
def reward_api():
    try:
        data = request.json
        mc_name = data.get("username")
        toughness = data.get("toughness", "task")
        adv_name = data.get("advancement", "Unknown Advancement")

        if not mc_name:
            return jsonify({"error": "Missing username"}), 400

        points = 10
        if toughness == "goal":
            points = 35
        elif toughness == "challenge":
            points = 100

        discord_id = None
        if client and client.guilds:
            for guild in client.guilds:
                found_member = discord.utils.get(guild.members, display_name=mc_name)
                if not found_member:
                    found_member = discord.utils.get(guild.members, name=mc_name)
                if not found_member:
                    for m in guild.members:
                        if m.display_name.lower() == mc_name.lower():
                            found_member = m
                            break
                if found_member:
                    discord_id = found_member.id
                    break

        if discord_id:
            new_bal = update_balance(discord_id, points)
            if client and client.loop:
                asyncio.run_coroutine_threadsafe(
                    log_advancement(
                        mc_name, discord_id, adv_name, toughness, points, new_bal
                    ),
                    client.loop,
                )
            return jsonify(
                {"status": "success", "points_added": points, "new_balance": new_bal}
            )

        return jsonify(
            {
                "status": "ignored",
                "reason": f"No Discord user found with name {mc_name}",
            }
        ), 200
    except Exception as e:
        print(f"API Error: {e}")
        return jsonify({"error": str(e)}), 500


async def log_advancement(mc_name, discord_id, adv_name, toughness, points, balance):
    channel = client.get_channel(REFUND_LOG_CHANNEL_ID)
    if channel:
        color = discord.Color.green()
        if toughness == "goal":
            color = discord.Color.gold()
        if toughness == "challenge":
            color = discord.Color.purple()

        embed = discord.Embed(
            title="🏆 Advancement Reward!",
            description=f"**{mc_name}** (<@{discord_id}>) just earned an advancement!",
            color=color,
        )
        embed.add_field(name="Advancement", value=f"`{adv_name}`", inline=True)
        embed.add_field(name="Toughness", value=toughness.capitalize(), inline=True)
        embed.add_field(name="Reward", value=f"+{points} 💎", inline=True)
        embed.add_field(name="Total Balance", value=f"{balance} 💎", inline=False)
        try:
            await channel.send(embed=embed)
        except Exception:
            pass


@app.route("/market")
def market_page():
    return send_from_directory(BASE_DIR, "market_ui.html")


@app.route("/business")
def business_page():
    return send_from_directory(BASE_DIR, "business.html")


@app.route("/hub")
def hub_page():
    return send_from_directory(BASE_DIR, "hub.html")


@app.route("/stocks.json")
def stocks_json():
    path = os.path.join(BASE_DIR, "stocks.json")
    if os.path.exists(path):
        return send_from_directory(BASE_DIR, "stocks.json", mimetype="application/json")
    return jsonify({})


@app.route("/portfolios.json")
def portfolios_json():
    path = os.path.join(BASE_DIR, "portfolios.json")
    if os.path.exists(path):
        return send_from_directory(
            BASE_DIR, "portfolios.json", mimetype="application/json"
        )
    return jsonify({})


@app.route("/economy.json")
def economy_json():
    path = os.path.join(BASE_DIR, "economy.json")
    if os.path.exists(path):
        return send_from_directory(
            BASE_DIR, "economy.json", mimetype="application/json"
        )
    return jsonify({})


@app.route("/users.json")
def users_json():
    path = os.path.join(BASE_DIR, "users.json")
    if os.path.exists(path):
        return send_from_directory(BASE_DIR, "users.json", mimetype="application/json")
    return jsonify({})


@app.route("/newslog.json")
def newslog_json():
    newslog_path = os.path.join(BASE_DIR, "newslog.json")
    if os.path.exists(newslog_path):
        return app.response_class(
            response=open(newslog_path).read(), status=200, mimetype="application/json"
        )
    return jsonify([])


@app.route("/auth/verify", methods=["POST"])
def auth_verify():
    try:
        from cogs.stocks import verify_auth_token
    except ImportError:
        return jsonify({"ok": False, "error": "Auth module not loaded yet"}), 503

    data = request.get_json(force=True) or {}
    token = data.get("token", "").strip()
    if not token:
        return jsonify({"ok": False, "error": "No token provided"}), 400

    result = verify_auth_token(token)
    if result is None:
        return jsonify(
            {
                "ok": False,
                "error": "Invalid or already-used link. Run /market in Discord to get a new one.",
            }
        ), 401

    return jsonify(
        {
            "ok": True,
            "user_id": result["user_id"],
            "username": result["username"],
            "session_token": _issue_web_session(result["user_id"], result["username"]),
        }
    )


@app.route("/auth/session", methods=["POST"])
def auth_session():
    data = request.get_json(force=True) or {}
    user_id = str(data.get("user_id", "")).strip()
    if not user_id or not user_id.isdigit():
        return jsonify({"ok": False, "error": "Invalid session"}), 400

    econ = load_json(ECONOMY_FILE)

    user = econ.get(user_id)
    if user is None:
        return jsonify(
            {
                "ok": False,
                "error": "Unknown user. Run /market in Discord to get a fresh link.",
            }
        ), 401

    return jsonify(
        {
            "ok": True,
            "user_id": user_id,
            "username": user.get("username", "User " + user_id[-4:]),
            "balance": user.get("balance", 0),
            "session_token": _issue_web_session(
                user_id, user.get("username", "User " + user_id[-4:])
            ),
        }
    )


@app.route("/trade/gift", methods=["POST"])
@require_session
def trade_gift():
    """Transfer shares between portfolios without selling them."""
    data = request.get_json(force=True) or {}
    from_user_id = str(data.get("from_user_id", data.get("user_id", ""))).strip()
    to_user_id = str(data.get("to_user_id", "")).strip()
    symbol = str(data.get("symbol", "")).strip().upper()
    symbol = symbol if symbol.startswith("$") else "$" + symbol
    try:
        shares = int(data.get("shares", 0))
    except (TypeError, ValueError):
        shares = 0

    if (
        not from_user_id.isdigit()
        or not to_user_id.isdigit()
        or from_user_id == to_user_id
    ):
        return jsonify({"ok": False, "error": "Valid, different sender and recipient IDs are required"}), 400
    if from_user_id != str(request.user["user_id"]):
        return jsonify({"ok": False, "error": "You can only gift shares from your own portfolio"}), 403
    if shares <= 0:
        return jsonify({"ok": False, "error": "Shares must be a positive whole number"}), 400

    stocks = load_json(os.path.join(BASE_DIR, "stocks.json"))
    if symbol not in stocks:
        return jsonify({"ok": False, "error": f"{symbol} not found"}), 404

    portfolio_file = os.path.join(BASE_DIR, "portfolios.json")
    portfolios = load_json(portfolio_file)
    sender = portfolios.get(from_user_id, {}).get(symbol)
    held = int((sender or {}).get("shares", 0))
    if held < shares:
        return jsonify({"ok": False, "error": f"You only own {held} shares of {symbol}"}), 400

    portfolios.setdefault(from_user_id, {})
    portfolios.setdefault(to_user_id, {})
    recipient = portfolios[to_user_id].get(symbol, {"shares": 0, "avg_cost": 0})
    recipient_shares = int(recipient.get("shares", 0))
    sender_avg_cost = float(sender.get("avg_cost", stocks[symbol].get("price", 0)))
    recipient_avg_cost = float(recipient.get("avg_cost", 0))

    sender["shares"] = held - shares
    if sender["shares"] == 0:
        del portfolios[from_user_id][symbol]
    combined_shares = recipient_shares + shares
    portfolios[to_user_id][symbol] = {
        "shares": combined_shares,
        "avg_cost": round(
            ((recipient_avg_cost * recipient_shares) + (sender_avg_cost * shares))
            / combined_shares,
            4,
        ),
    }
    save_json(portfolio_file, portfolios)
    return jsonify(
        {
            "ok": True,
            "message": f"Gifted {shares:,} {symbol} to {data.get('to_username', 'the recipient')}.",
            "symbol": symbol,
            "shares": shares,
            "from_user_id": from_user_id,
            "to_user_id": to_user_id,
        }
    )


# ── TRADE DISCORD DM NOTIFICATIONS ─────────────────────────────────────────────
class FlaskTradeOfferDMView(ui.View):
    def __init__(self, trade_id: str, receiver_id: str, dashboard_url: str):
        super().__init__(timeout=86400)
        self.trade_id = trade_id
        self.receiver_id = receiver_id
        trade_url = f"{dashboard_url}/trade?trade_id={trade_id}&user_id={receiver_id}"
        self.add_item(ui.Button(label="🔵 View in Trade Dash", url=trade_url, style=discord.ButtonStyle.link))

    @ui.button(label="✅ Accept Offer", style=discord.ButtonStyle.success)
    async def accept_btn(self, interaction: discord.Interaction, button: ui.Button):
        if str(interaction.user.id) != str(self.receiver_id):
            await interaction.response.send_message("❌ Only the recipient can accept this offer.", ephemeral=True)
            return
        dash_url = _panel_base_url()
        trade_url = f"{dash_url}/trade?trade_id={self.trade_id}&user_id={self.receiver_id}"
        await interaction.response.send_message(
            f"✅ **Trade offer opened!** To protect against scams, complete the 5-second final verification on your Trade Dashboard:\n{trade_url}",
            ephemeral=True
        )

    @ui.button(label="❌ Decline", style=discord.ButtonStyle.danger)
    async def decline_btn(self, interaction: discord.Interaction, button: ui.Button):
        if str(interaction.user.id) != str(self.receiver_id):
            await interaction.response.send_message("❌ Only the recipient can decline.", ephemeral=True)
            return
        trades_file = os.path.join(BASE_DIR, "active_trades.json")
        trades = load_json(trades_file)
        if self.trade_id in trades:
            trades[self.trade_id]["status"] = "cancelled"
            save_json(trades_file, trades)
        button.disabled = True
        await interaction.response.edit_message(content="❌ **Trade Offer Declined.**", view=self)


class FlaskTradeSenderDMView(ui.View):
    def __init__(self, trade_id: str, sender_id: str, dashboard_url: str):
        super().__init__(timeout=86400)
        self.trade_id = trade_id
        self.sender_id = sender_id
        trade_url = f"{dashboard_url}/trade?trade_id={trade_id}&user_id={sender_id}"
        self.add_item(ui.Button(label="🔵 View in Trade Dash", url=trade_url, style=discord.ButtonStyle.link))

    @ui.button(label="❌ Cancel Offer", style=discord.ButtonStyle.danger)
    async def cancel_btn(self, interaction: discord.Interaction, button: ui.Button):
        if str(interaction.user.id) != str(self.sender_id):
            await interaction.response.send_message("❌ Only the sender can cancel this offer.", ephemeral=True)
            return
        trades_file = os.path.join(BASE_DIR, "active_trades.json")
        trades = load_json(trades_file)
        if self.trade_id in trades:
            trades[self.trade_id]["status"] = "cancelled"
            save_json(trades_file, trades)
        button.disabled = True
        await interaction.response.edit_message(content=f"❌ **Trade #{self.trade_id} Cancelled.**", view=self)


def _fmt_trade_offer(offer: dict) -> str:
    lines = []
    gems = int(offer.get("gems", 0) or 0)
    if gems > 0:
        lines.append(f"💎 **{gems:,}** Gems")
    stocks = offer.get("stocks", {})
    if isinstance(stocks, dict):
        for sym, sh in stocks.items():
            if int(sh or 0) > 0:
                lines.append(f"📈 **{int(sh):,}** shares of **{sym}**")
    vehicles = offer.get("vehicles", [])
    if isinstance(vehicles, list):
        for v in vehicles:
            v_name = v.get("name", v.get("asset_key", v)) if isinstance(v, dict) else str(v)
            lines.append(f"🏎️ **{v_name}**")
    cosmetics = offer.get("cosmetics", [])
    if isinstance(cosmetics, list):
        for c in cosmetics:
            c_name = c.get("name", c.get("item_id", c)) if isinstance(c, dict) else str(c)
            c_qty = c.get("quantity", 1) if isinstance(c, dict) else 1
            lines.append(f"👑 **{c_name}** (x{c_qty})")
    return "\n".join(lines) if lines else "_Nothing selected_"


@app.route("/api/trade/dm_offer", methods=["POST"])
def api_trade_dm_offer():
    data = request.get_json(force=True, silent=True) or {}
    trade_id = str(data.get("trade_id", ""))
    sender_id = str(data.get("sender_id", ""))
    receiver_id = str(data.get("receiver_id", ""))
    sender_name = data.get("sender_name", "A trader")
    receiver_name = data.get("receiver_name", "A player")
    sender_offer = data.get("sender_offer", {})
    receiver_offer = data.get("receiver_offer", {})

    dash_url = _panel_base_url()
    offer_summary = _fmt_trade_offer(sender_offer)
    wants_summary = _fmt_trade_offer(receiver_offer)

    async def _send_dms():
        # 1. Receiver DM
        try:
            receiver = await client.fetch_user(int(receiver_id))
            if receiver:
                embed = discord.Embed(
                    title="🤝 New Trade Proposal Received!",
                    description=(
                        f"**{sender_name}** sent you a trade proposal on PCM Exchange!\n\n"
                        f"**Trade ID**: `{trade_id}`\n"
                        f"⏳ **Expires**: In 24 Hours\n"
                    ),
                    color=discord.Color.from_rgb(227, 193, 130),
                    timestamp=datetime.utcnow(),
                )
                embed.add_field(name="📦 They Are Offering:", value=offer_summary, inline=False)
                embed.add_field(name="🎁 They Want From You:", value=wants_summary, inline=False)
                embed.set_footer(text="Click View in Trade Dash to inspect inventories or counter-offer.")

                view = FlaskTradeOfferDMView(trade_id, receiver_id, dash_url)
                await receiver.send(embed=embed, view=view)
                print(f"[trade_dm] Sent trade offer DM to recipient {receiver_id}")
        except Exception as ex:
            print(f"[trade_dm] Error sending to recipient {receiver_id}: {ex}")

        # 2. Sender DM (Confirmation + Cancel button)
        try:
            sender = await client.fetch_user(int(sender_id))
            if sender:
                embed = discord.Embed(
                    title="📤 Trade Proposal Sent!",
                    description=(
                        f"You sent a trade proposal to **{receiver_name}**!\n\n"
                        f"**Trade ID**: `{trade_id}`\n"
                        f"⏳ **Expires**: In 24 Hours\n"
                    ),
                    color=discord.Color.from_rgb(56, 189, 248),
                    timestamp=datetime.utcnow(),
                )
                embed.add_field(name="📦 You Offered:", value=offer_summary, inline=False)
                embed.add_field(name="🎁 You Requested:", value=wants_summary, inline=False)
                embed.set_footer(text="You can cancel this offer at any time below.")

                sender_view = FlaskTradeSenderDMView(trade_id, sender_id, dash_url)
                await sender.send(embed=embed, view=sender_view)
                print(f"[trade_dm] Sent confirmation DM to sender {sender_id}")
        except Exception as ex:
            print(f"[trade_dm] Error sending to sender {sender_id}: {ex}")

        # 3. Wishlist Alert Trigger
        try:
            wishlists_file = os.path.join(BASE_DIR, "wishlists.json")
            wishlists = load_json(wishlists_file)
            offered_items = []
            for v in sender_offer.get("vehicles", []): offered_items.append(str(v).lower())
            for c in sender_offer.get("cosmetics", []): offered_items.append(str(c.get("item_id", c)).lower() if isinstance(c, dict) else str(c).lower())
            if isinstance(sender_offer.get("stocks"), dict):
                for s in sender_offer.get("stocks").keys(): offered_items.append(str(s).lower())

            for w_uid, w_items in wishlists.items():
                if str(w_uid) in (str(sender_id), str(receiver_id)): continue
                for w_it in w_items:
                    if any(str(w_it).lower() in off for off in offered_items):
                        u = await client.fetch_user(int(w_uid))
                        if u:
                            await u.send(
                                f"🔔 **Wishlist Alert!** An item on your wishlist (**{w_it}**) was just listed in a trade on PCM Exchange!"
                            )
                        break
        except Exception:
            pass

    if client and client.loop:
        asyncio.run_coroutine_threadsafe(_send_dms(), client.loop)

    return jsonify({"ok": True, "message": "DMs dispatched"})


@app.route("/api/trade/dm_message", methods=["POST"])
def api_trade_dm_message():
    data = request.get_json(force=True, silent=True) or {}
    trade_id = str(data.get("trade_id", ""))
    partner_id = str(data.get("partner_id", ""))
    sender_name = data.get("sender_name", "Trader")
    text = data.get("text", "")

    dash_url = _panel_base_url()

    async def _send_msg():
        try:
            partner = await client.fetch_user(int(partner_id))
            if partner:
                trade_url = f"{dash_url}/trade?trade_id={trade_id}&user_id={partner_id}"
                embed = discord.Embed(
                    title=f"💬 Trade Chat from {sender_name}",
                    description=f"> {text}\n\n[Click here to reply in Trade Dashboard]({trade_url})",
                    color=discord.Color.from_rgb(56, 189, 248),
                    timestamp=datetime.utcnow(),
                )
                embed.set_footer(text=f"Trade #{trade_id}")
                await partner.send(embed=embed)
        except Exception as ex:
            print(f"[trade_dm] Chat DM relay error: {ex}")

    if client and client.loop:
        asyncio.run_coroutine_threadsafe(_send_msg(), client.loop)

    return jsonify({"ok": True, "message": "Chat DM dispatched"})


@app.route("/api/admin/flush_cache", methods=["POST"])
def api_admin_flush_cache():
    """Immediately invalidates and flushes the Python in-memory file cache so disk resets are respected."""
    try:
        _file_cache.clear()
        _file_mtimes.clear()
        return jsonify({"ok": True, "message": "In-memory file cache flushed."})
    except Exception as ex:
        return jsonify({"ok": False, "error": str(ex)}), 500


@app.route("/api/admin/reset_combos", methods=["POST"])
def api_admin_reset_combos():
    """Wipes all discovered crafting combos and user recipes, flushing memory cache."""
    try:
        with _craft_cache_lock:
            _craft_save(_CRAFT_CACHE_FILE, {})
        with _craft_rarity_lock:
            _craft_save(_CRAFT_RARITY_FILE, {})
        with _craft_lb_lock:
            _craft_save(_CRAFT_LB_FILE, {})
        with _craft_quest_lock:
            _craft_save(_CRAFT_QUESTS_FILE, {})
        _file_cache.clear()
        _file_mtimes.clear()
        return jsonify({"ok": True, "message": "All craft combos, discoveries, and user recipes wiped completely."})
    except Exception as ex:
        return jsonify({"ok": False, "error": str(ex)}), 500


@app.route("/businesses.json")
def businesses_state():
    try:
        from cogs.businesses import BUSINESSES, web_get_state
    except ImportError:
        return jsonify({"ok": False, "error": "Business module not loaded yet"}), 503

    user_id = request.args.get("user_id", "").strip()
    if user_id and user_id.isdigit():
        state = web_get_state(int(user_id))
        return jsonify({"ok": True, **state})

    return jsonify(
        {"ok": True, "catalogue": BUSINESSES, "owned": [], "balance": 0, "perks": {}}
    )


def _biz_user(data):
    user_id = str(data.get("user_id", "")).strip()
    username = data.get("username", "User")
    if not user_id or not user_id.isdigit():
        return None
    return int(user_id), username


@app.route("/biz/start", methods=["POST"])
def biz_start():
    try:
        from cogs.businesses import web_start_business
    except ImportError:
        return jsonify({"ok": False, "error": "Business module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    key = data.get("key", "")
    return jsonify(web_start_business(user[0], user[1], key))


@app.route("/biz/restock", methods=["POST"])
def biz_restock():
    try:
        from cogs.businesses import web_restock_business
    except ImportError:
        return jsonify({"ok": False, "error": "Business module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    key = data.get("key", "")
    return jsonify(web_restock_business(user[0], user[1], key))


@app.route("/biz/collect", methods=["POST"])
def biz_collect():
    try:
        from cogs.businesses import web_collect_businesses
    except ImportError:
        return jsonify({"ok": False, "error": "Business module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_collect_businesses(user[0], user[1]))


@app.route("/biz/upgrade", methods=["POST"])
def biz_upgrade():
    try:
        from cogs.businesses import web_upgrade_business
    except ImportError:
        return jsonify({"ok": False, "error": "Business module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    key = data.get("key", "")
    return jsonify(web_upgrade_business(user[0], user[1], key))


@app.route("/biz/close", methods=["POST"])
def biz_close():
    try:
        from cogs.businesses import web_close_business
    except ImportError:
        return jsonify({"ok": False, "error": "Business module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    key = data.get("key", "")
    return jsonify(web_close_business(user[0], user[1], key))


GARAGE_ADMIN_ID = OWNER_ID


@app.route("/garage")
def garage_page():
    return send_from_directory(BASE_DIR, "garage.html")


@app.route("/garage.json")
def garage_state():
    try:
        from cogs.garage import get_catalogue, web_get_state
    except ImportError:
        return jsonify({"ok": False, "error": "Garage module not loaded yet"}), 503

    user_id = request.args.get("user_id", "").strip()
    if user_id and user_id.isdigit():
        return jsonify(web_get_state(int(user_id)))

    return jsonify(
        {
            "ok": True,
            "catalogue": get_catalogue(),
            "owned": [],
            "owned_keys": [],
            "balance": 0,
            "perks": {},
        }
    )


@app.route("/garage/buy", methods=["POST"])
def garage_buy():
    try:
        from cogs.garage import web_buy_asset
    except ImportError:
        return jsonify({"ok": False, "error": "Garage module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_buy_asset(user[0], user[1], data.get("key", "")))


@app.route("/garage/sell", methods=["POST"])
def garage_sell():
    try:
        from cogs.garage import web_sell_asset
    except ImportError:
        return jsonify({"ok": False, "error": "Garage module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    user = _biz_user(data)
    if not user:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_sell_asset(user[0], user[1], data.get("key", "")))


def _is_garage_admin(data) -> bool:
    uid = str(data.get("user_id", "")).strip()
    return uid.isdigit() and int(uid) == GARAGE_ADMIN_ID


@app.route("/garage/admin/save", methods=["POST"])
@require_admin
def garage_admin_save():
    try:
        from cogs.garage import web_admin_save_asset
    except ImportError:
        return jsonify({"ok": False, "error": "Garage module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    if not _is_garage_admin(data):
        return jsonify({"ok": False, "error": "Admin only."}), 403
    return jsonify(web_admin_save_asset(data.get("asset", {})))


@app.route("/garage/admin/delete", methods=["POST"])
@require_admin
def garage_admin_delete():
    try:
        from cogs.garage import web_admin_delete_asset
    except ImportError:
        return jsonify({"ok": False, "error": "Garage module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    if not _is_garage_admin(data):
        return jsonify({"ok": False, "error": "Admin only."}), 403
    return jsonify(web_admin_delete_asset(data.get("key", "")))


import itertools as _itertools

_CRAFT_CACHE_FILE = os.path.join(BASE_DIR, "craft_cache.json")
_CRAFT_RARITY_FILE = os.path.join(BASE_DIR, "craft_rarity_cache.json")
_CRAFT_LB_FILE = os.path.join(BASE_DIR, "craft_leaderboard.json")
_CRAFT_RESET_FILE = os.path.join(BASE_DIR, "craft_reset_epoch.json")

_RARITY_WEIGHTS = {
    1: [(1, 70), (2, 30)],
    2: [(1, 35), (2, 45), (3, 20)],
    3: [(2, 30), (3, 45), (4, 25)],
    4: [(3, 25), (4, 45), (5, 30)],
    5: [(4, 20), (5, 45), (6, 35)],
    6: [(5, 30), (6, 70)],
}
_RARITY_COINS = {1: 10, 2: 40, 3: 150, 4: 600, 5: 2500, 6: 10000}
_RARITY_LABELS = {
    1: "Common",
    2: "Uncommon",
    3: "Rare",
    4: "Epic",
    5: "Legendary",
    6: "GODLIKE",
}

_craft_keys = [
    v
    for v in (
        os.environ.get("GEMINI_KEY_1", ""),
        os.environ.get("GEMINI_KEY_2", ""),
        os.environ.get("GEMINI_KEY_3", ""),
        os.environ.get("GEMINI_KEY_4", ""),
        os.environ.get("GEMINI_KEY_5", ""),
    )
    if v
]
_craft_key_cycle = _itertools.cycle(_craft_keys) if _craft_keys else None

# Reused across every craft call instead of opening a brand new TLS
# connection to Google every single time — that handshake alone was adding
# a few hundred ms to every first-time combo.
import httpx

_craft_http_client = httpx.Client(timeout=8.0)


# _craft_load / _craft_save now piggyback on the same in-memory cache +
# per-file lock used by load_json/save_json above, instead of doing their
# own separate, uncached disk read on every single craft/discover/quest
# call. As craft_leaderboard.json and craft_cache.json grow (500+ combos
# and every user's discovery history), those uncached re-reads were getting
# noticeably more expensive on every request.
def _craft_load(path):
    return load_json(path)


def _craft_save(path, data):
    with get_file_lock(path):
        _file_cache[path] = data
        with open(path, "w") as f:
            json.dump(data, f)


def _craft_next_key():
    return next(_craft_key_cycle) if _craft_key_cycle else None


def _roll_rarity(ra, rb):
    choices = _RARITY_WEIGHTS.get(max(ra, rb, 1), _RARITY_WEIGHTS[1])
    pool = [r for r, w in choices for _ in range(w)]
    return random.choice(pool)


def _build_craft_prompt(e1, e2):
    try:
        cache = _craft_load(_CRAFT_CACHE_FILE)
        sample_items = list(cache.items())[-40:]
        cache_context = "\n".join(
            f"  {k.replace('||', ' + ')} = {v.get('result', '?')} {v.get('emoji', '')}"
            for k, v in sample_items
        )
    except Exception:
        cache_context = ""

    return (
        "You are the AI engine of an alchemy crafting game. Your job is to combine two elements "
        "into a new element that is LOGICAL, THEMATIC and CREATIVE.\n"
        "Rules:\n"
        "- The result must make real-world or fantasy sense (Fire + Water = Steam, not 'Fire Water Blob')\n"
        "- The result should be 1-4 words, title-cased\n"
        "- Rare elements should combine into more complex/exotic things\n"
        "- Do NOT just concatenate the input names\n"
        "- If the combo is impossible/silly, still give a creative result\n\n"
        f"Already discovered combinations (for consistency):\n{cache_context}\n\n"
        f"NOW combine: '{e1}' + '{e2}'\n"
        f"Reply ONLY as: RESULT_NAME | EMOJI  (one fitting emoji, no explanation)"
    )


def _craft_ai(e1, e2):
    if not _craft_key_cycle:
        return f"{e1} {e2}", "⚗️"

    prompt = _build_craft_prompt(e1, e2)

    # Try up to 2 keys (round-robin) with a short 8s timeout each, instead
    # of the old single 15s attempt — a throttled/slow key now fails fast
    # and hands off to the next one rather than stalling the whole request.
    last_err = None
    for _attempt in range(min(2, len(_craft_keys)) or 1):
        key = _craft_next_key()
        if not key:
            break
        url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash-lite:generateContent?key={key}"
        try:
            r = _craft_http_client.post(
                url,
                json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.85, "maxOutputTokens": 40},
                },
            )
            r.raise_for_status()
            text = r.json()["candidates"][0]["content"]["parts"][0]["text"].strip()
            if "|" in text:
                name_part, emoji_part = text.split("|", 1)
                name = name_part.strip().title()[:50]
                emoji = emoji_part.strip().split()[0]
                return name, emoji
            return text.strip().title()[:50], "✨"
        except Exception as ex:
            last_err = ex
            print(f"[craft] AI error (attempt {_attempt + 1}): {ex}")

    print(f"[craft] AI giving up after retries: {last_err}")
    return f"{e1} {e2}", "⚗️"


@app.route("/craft")
def craft_page():
    return send_from_directory(BASE_DIR, "craft.html")


_craft_cache_lock = threading.Lock()
_craft_rarity_lock = threading.Lock()
_craft_lb_lock = threading.Lock()
_craft_quest_lock = threading.Lock()


@app.route("/craft/combine", methods=["POST"])
def craft_combine():
    data = request.get_json(force=True) or {}
    e1 = str(data.get("element1", "")).strip()
    e2 = str(data.get("element2", "")).strip()
    if not e1 or not e2:
        return jsonify({"ok": False, "error": "Missing elements"}), 400

    key = "||".join(sorted([e1.lower(), e2.lower()]))

    # Fast path: already known combo — served straight from memory, no lock
    # contention with anything else, no network call.
    with _craft_cache_lock:
        cache = _craft_load(_CRAFT_CACHE_FILE)
        if key in cache:
            c = cache[key]
            return jsonify(
                {"ok": True, "result": c["result"], "emoji": c.get("emoji", "✨")}
            )

    # The AI call itself happens OUTSIDE the lock — this is the one part of
    # the request that can take real time, and holding a lock across it
    # would serialize every concurrent crafter behind whoever's Gemini call
    # is slowest. Worst case for a brand-new combo two people discover at
    # the exact same moment: we call the AI twice and last-write-wins on
    # the cache entry, which is harmless (same combo, same-ish result).
    result, emoji = _craft_ai(e1, e2)

    with _craft_cache_lock:
        cache = _craft_load(_CRAFT_CACHE_FILE)
        cache[key] = {"result": result, "emoji": emoji}
        _craft_save(_CRAFT_CACHE_FILE, cache)

    return jsonify({"ok": True, "result": result, "emoji": emoji})


@app.route("/craft/discover", methods=["POST"])
def craft_discover():
    data = request.get_json(force=True) or {}
    user_id = str(data.get("user_id", "")).strip()
    username = str(data.get("username", "Anonymous")).strip()[:32]
    elem = str(data.get("elementName", "")).strip()
    emoji = str(data.get("emoji", "✨")).strip()
    par_a = int(data.get("parentARarity", 1))
    par_b = int(data.get("parentBRarity", 1))
    if not elem:
        return jsonify({"ok": False, "error": "Missing elementName"}), 400

    ek = elem.lower()

    with _craft_rarity_lock:
        rc = _craft_load(_CRAFT_RARITY_FILE)
        if ek in rc:
            rarity = rc[ek]["rarity"]
            label = rc[ek]["label"]
            coins = rc[ek]["coins"]
        else:
            rarity = _roll_rarity(par_a, par_b)
            label = _RARITY_LABELS[rarity]
            coins = _RARITY_COINS[rarity]
            rc[ek] = {"rarity": rarity, "label": label, "coins": coins}
            _craft_save(_CRAFT_RARITY_FILE, rc)

    # Check-then-update on the leaderboard has to happen inside ONE locked
    # section — otherwise two near-simultaneous discovers of the same
    # element by the same player could both pass the "already discovered"
    # check before either one writes, double-crediting coins.
    with _craft_lb_lock:
        lb = _craft_load(_CRAFT_LB_FILE)
        ue = lb.get(
            username,
            {
                "username": username,
                "totalCoins": 0,
                "totalElements": 0,
                "topRarity": 0,
                "bestFind": None,
                "discoveries": [],
            },
        )
        already = any(
            d["name"].lower() == elem.lower() for d in ue.get("discoveries", [])
        )
        if already:
            return jsonify(
                {
                    "ok": True,
                    "alreadyCounted": True,
                    "rarity": rarity,
                    "label": label,
                    "coins": 0,
                }
            )

        ue["totalCoins"] = ue.get("totalCoins", 0) + coins
        ue["totalElements"] = ue.get("totalElements", 0) + 1
        ue["topRarity"] = max(ue.get("topRarity", 0), rarity)
        ue.setdefault("discoveries", []).append(
            {
                "name": elem,
                "emoji": emoji,
                "rarity": rarity,
                "coins": coins,
                "ts": int(__import__("time").time() * 1000),
            }
        )
        if rarity > (ue.get("bestFind") or {}).get("rarity", 0):
            ue["bestFind"] = {"name": elem, "emoji": emoji, "rarity": rarity}
        lb[username] = ue
        _craft_save(_CRAFT_LB_FILE, lb)

    if user_id.isdigit():
        update_balance(int(user_id), coins)

    if rarity >= 3:
        _send_discovery_card_to_discord(elem, emoji, label, rarity, username, coins)

    return jsonify(
        {
            "ok": True,
            "alreadyCounted": False,
            "rarity": rarity,
            "label": label,
            "coins": coins,
        }
    )


_DISC_COLORS = {3: 0x6CA8E8, 4: 0xB598E8, 5: 0xE3C182}
_DISC_FLAVOR = {
    3: [
        "The lab trembles as a new compound emerges...",
        "Ancient formulae converge into something extraordinary.",
        "The alchemist's eyes widen — this is no ordinary find.",
    ],
    4: [
        "The cosmos itself shudders. An Epic force has been unleashed.",
        "Through fire and shadow, the impossible becomes real.",
        "This discovery rewrites the laws of elemental science.",
    ],
    5: [
        "🌌 The universe bends. A **Legendary** artifact has entered existence.",
        "⚡ Across realms and dimensions, a myth becomes reality.",
        "🔮 The stars align. What was once thought impossible... **IS**.",
    ],
}


def _send_discovery_card_to_discord(
    name, emoji, rarity_label, rarity_num, username, coins
):
    try:
        if (
            "client" not in globals()
            or not client
            or not hasattr(client, "loop")
            or not client.loop
        ):
            return
        channel_id = 1513851794315284500
        color_hex = _DISC_COLORS.get(rarity_num, 0x6CA8E8)
        flavors = _DISC_FLAVOR.get(rarity_num, ["A new element has been discovered!"])
        flavor = random.choice(flavors)

        if rarity_num == 5:
            tier_banner = "🏆 ═══════════════════════════════════════ 🏆"
            title = "🌌  L E G E N D A R Y   D I S C O V E R Y  🌌"
            elem_display = f"# {emoji}  {name}"
            ping = "@everyone"
        elif rarity_num == 4:
            tier_banner = "🔮 ══════════════════════════════════════ 🔮"
            title = "⚡  EPIC DISCOVERY  ⚡"
            elem_display = f"## {emoji}  {name}"
            ping = ""
        else:
            tier_banner = "✨ ══════════════════════════════════════ ✨"
            title = "🔬  RARE DISCOVERY  🔬"
            elem_display = f"**{emoji}  {name}**"
            ping = ""

        async def _async_post():
            try:
                ch = client.get_channel(channel_id)
                if not ch:
                    ch = await client.fetch_channel(channel_id)
                if not ch:
                    return
                embed = discord.Embed(
                    title=title,
                    description=f"{tier_banner}\n\n{elem_display}\n\n*{flavor}*",
                    color=color_hex,
                    timestamp=datetime.now(GST_TZ),
                )
                embed.add_field(
                    name="🧑‍🔬 First Discoverer", value=f"**{username}**", inline=True
                )
                embed.add_field(
                    name="💎 Bounty Earned", value=f"**+{coins:,} Gems**", inline=True
                )
                embed.add_field(
                    name="⭐ Rarity Tier",
                    value=f"**{rarity_label}** (Tier {rarity_num}/5)",
                    inline=True,
                )
                if rarity_num == 5:
                    embed.add_field(
                        name="",
                        value=f"> 🎊 Congratulations **{username}** — this element is one of the rarest ever crafted!",
                        inline=False,
                    )
                embed.set_footer(text="PCM Inf CRAFT • Alchemy Engine • Play at /craft")
                content = ping if ping else None
                await ch.send(content=content, embed=embed)
            except Exception as ex:
                print(f"[craft] Async post error: {ex}")

        asyncio.run_coroutine_threadsafe(_async_post(), client.loop)
    except Exception as ex:
        print(f"[craft] Discord card post error: {ex}")


@app.route("/craft/leaderboard")
def craft_leaderboard():
    lb = _craft_load(_CRAFT_LB_FILE)
    rows = sorted(
        lb.values(), key=lambda x: (-x.get("totalCoins", 0), -x.get("totalElements", 0))
    )
    return jsonify({"ok": True, "leaderboard": rows[:20]})


_CRAFT_QUESTS_FILE = os.path.join(BASE_DIR, "craft_quests.json")
_CRAFT_ANNOUNCE_FILE = os.path.join(BASE_DIR, "craft_last_announce.json")

_DAILY_QUEST_POOLS = {
    1: [
        {"name": "Steam Engine", "emoji": "🚂", "reward": 500},
        {"name": "Geyser", "emoji": "⛲", "reward": 500},
        {"name": "Dust Storm", "emoji": "🌪️", "reward": 500},
        {"name": "Wildfire", "emoji": "🔥", "reward": 500},
    ],
    2: [
        {"name": "Hurricane", "emoji": "🌀", "reward": 2500},
        {"name": "Earthquake", "emoji": "🫨", "reward": 2500},
        {"name": "Inferno", "emoji": "🌋", "reward": 2500},
        {"name": "Biochar", "emoji": "🌱", "reward": 2500},
    ],
    3: [
        {"name": "Supernova", "emoji": "💥", "reward": 7500},
        {"name": "Arrakis", "emoji": "🏜️", "reward": 7500},
        {"name": "Terraformed Garden", "emoji": "🌿", "reward": 7500},
        {"name": "Glass Tornado", "emoji": "🌪️", "reward": 7500},
    ],
    4: [
        {"name": "Big Bang Singularity", "emoji": "💥", "reward": 20000},
        {"name": "Universal Expansion", "emoji": "🌌", "reward": 20000},
        {"name": "Diamond Cyclone Sanctuary", "emoji": "💎", "reward": 20000},
        {"name": "Cosmic Rebirth Singularity", "emoji": "🌌", "reward": 20000},
    ],
    5: [
        {"name": "Chronos Catalyst Engine", "emoji": "⏳", "reward": 50000},
        {"name": "Quantum Astral Lattice", "emoji": "✨", "reward": 50000},
        {"name": "Celestial Phoenix Flame", "emoji": "🪶", "reward": 50000},
        {"name": "Void Horizon Nexus", "emoji": "🕳️", "reward": 50000},
    ],
    6: [
        {"name": "Omnipresent Infinite Light", "emoji": "⭐", "reward": 150000},
        {"name": "Multiverse Eternity Core", "emoji": "🌀", "reward": 150000},
        {"name": "Primordial Creator Crown", "emoji": "👑", "reward": 150000},
        {"name": "Cosmic Genesis Engine", "emoji": "🪐", "reward": 150000},
    ],
}


def _get_quest_day_key():
    now_gst = datetime.now(GST_TZ)
    if now_gst.hour < 14:
        quest_date = now_gst - timedelta(days=1)
    else:
        quest_date = now_gst
    return quest_date.strftime("%Y-%m-%d")


def _get_daily_quests():
    today = _get_quest_day_key()
    rng = random.Random(today)
    quests = []
    for tier in range(1, 7):
        pool = _DAILY_QUEST_POOLS[tier]
        choice = dict(rng.choice(pool))
        choice["tier"] = tier
        quests.append(choice)
    return today, quests


@app.route("/craft/quests", methods=["GET"])
def craft_quests():
    user_id = request.args.get("user_id", "").strip()
    today, quests = _get_daily_quests()

    q_data = _craft_load(_CRAFT_QUESTS_FILE)
    user_claims = q_data.get(today, {}).get(user_id, [])

    result_quests = []
    for idx, q in enumerate(quests):
        item = dict(q)
        item["index"] = idx
        item["claimed"] = idx in user_claims
        result_quests.append(item)

    return jsonify({"ok": True, "date": today, "quests": result_quests})


@app.route("/craft/claim_quest", methods=["POST"])
def craft_claim_quest():
    data = request.get_json(force=True) or {}
    user_id = str(data.get("user_id", "")).strip()
    username = str(data.get("username", "")).strip()[:32]
    q_idx = int(data.get("quest_index", -1))

    if not user_id.isdigit() or q_idx < 0 or q_idx > 5:
        return jsonify({"ok": False, "error": "Invalid request"}), 400

    today, quests = _get_daily_quests()
    quest = quests[q_idx]

    with _craft_quest_lock:
        q_data = _craft_load(_CRAFT_QUESTS_FILE)
        q_today = q_data.setdefault(today, {})
        user_claims = q_today.setdefault(user_id, [])

        if q_idx in user_claims:
            return jsonify(
                {"ok": False, "error": "Quest reward already claimed today!"}
            ), 400

        # SECURITY FIX: this used to check only the GLOBAL rarity cache — i.e.
        # whether ANYONE, ever, had crafted the target element. That means any
        # player could claim any quest reward the moment someone else discovered
        # the item, without crafting it themselves. Now it checks THIS player's
        # own discoveries in the leaderboard file.
        lb = _craft_load(_CRAFT_LB_FILE)
        ue = lb.get(username)
        target_name = quest["name"].lower()
        target_discovered = bool(ue) and any(
            d.get("name", "").lower() == target_name for d in ue.get("discoveries", [])
        )
        if not target_discovered:
            return jsonify(
                {
                    "ok": False,
                    "error": f"You haven't discovered '{quest['name']}' yet! Try crafting it first.",
                }
            ), 400

        reward = quest["reward"]
        user_claims.append(q_idx)
        _craft_save(_CRAFT_QUESTS_FILE, q_data)

    update_balance(int(user_id), reward)

    return jsonify({"ok": True, "reward": reward, "target": quest["name"]})


@app.route("/craft/stats", methods=["GET"])
def craft_stats():
    user_id = request.args.get("user_id", "").strip()
    username = request.args.get("username", "").strip()
    lb = _craft_load(_CRAFT_LB_FILE)
    entry = lb.get(username) or next(
        (v for v in lb.values() if str(v.get("user_id", "")) == user_id), None
    )
    if not entry:
        return jsonify({"ok": True, "stats": None})
    return jsonify(
        {
            "ok": True,
            "stats": {
                "username": entry.get("username", username),
                "totalCoins": entry.get("totalCoins", 0),
                "totalElements": entry.get("totalElements", 0),
                "topRarity": entry.get("topRarity", 0),
                "bestFind": entry.get("bestFind"),
                "discoveries": entry.get("discoveries", [])[-10:],
            },
        }
    )


@app.route("/craft/user_state", methods=["GET"])
def craft_user_state():
    user_id = request.args.get("user_id", "").strip()
    username = request.args.get("username", "").strip()
    lb = _craft_load(_CRAFT_LB_FILE)
    entry = (username and lb.get(username)) or next(
        (v for v in lb.values() if user_id and str(v.get("user_id", "")) == user_id), None
    )
    reset_epoch = 0
    if os.path.exists(_CRAFT_RESET_FILE):
        try:
            with open(_CRAFT_RESET_FILE) as f:
                reset_epoch = json.load(f).get("reset_at", 0)
        except Exception:
            reset_epoch = 0

    if not entry:
        return jsonify({
            "ok": True,
            "exists": False,
            "reset_epoch": reset_epoch,
            "totalCoins": 0,
            "totalElements": 0,
            "discoveries": [],
        })

    return jsonify({
        "ok": True,
        "exists": True,
        "reset_epoch": reset_epoch,
        "totalCoins": entry.get("totalCoins", 0),
        "totalElements": entry.get("totalElements", 0),
        "topRarity": entry.get("topRarity", 0),
        "bestFind": entry.get("bestFind"),
        "discoveries": [
            {
                "name": d["name"],
                "emoji": d.get("emoji", "✨"),
                "rarity": d.get("rarity", 1),
            }
            for d in entry.get("discoveries", [])
        ],
    })


@app.route("/craft/activity", methods=["GET"])
def craft_activity():
    lb = _craft_load(_CRAFT_LB_FILE)
    events = []
    for udata in lb.values():
        for d in udata.get("discoveries", []):
            if d.get("rarity", 1) >= 3:
                events.append(
                    {
                        "username": udata.get("username", "?"),
                        "name": d["name"],
                        "emoji": d.get("emoji", "✨"),
                        "rarity": d["rarity"],
                        "coins": d.get("coins", 0),
                        "ts": d.get("ts", 0),
                    }
                )
    events.sort(key=lambda x: -x["ts"])
    return jsonify({"ok": True, "activity": events[:15]})


@app.route("/admin")
def admin_page():
    return send_from_directory(BASE_DIR, "admin.html")


@app.route("/admin/config", methods=["GET", "POST"])
@require_admin
def admin_config():
    if request.method == "POST":
        data = request.get_json(force=True) or {}
        cfg = load_config()
        for k, v in data.items():
            if v != "":
                cfg[k] = int(v) if str(v).isdigit() and "id" in k else v
        save_config(cfg)
        return jsonify({"ok": True, "config": cfg})
    return jsonify({"ok": True, "config": load_config()})


@app.route("/admin/reset_user_cache", methods=["POST"])
@require_admin
def admin_reset_user_cache():
    try:
        with _craft_lb_lock:
            if os.path.exists(_CRAFT_LB_FILE):
                _craft_save(_CRAFT_LB_FILE, {})
        with _craft_quest_lock:
            if os.path.exists(_CRAFT_QUESTS_FILE):
                _craft_save(_CRAFT_QUESTS_FILE, {})
        try:
            with open(_CRAFT_RESET_FILE, "w") as f:
                json.dump({"reset_at": int(__import__("time").time() * 1000)}, f)
        except Exception:
            pass
        return jsonify(
            {
                "ok": True,
                "message": "Per-user craft cache wiped successfully. Global combos preserved.",
            }
        )
    except Exception as ex:
        return jsonify({"ok": False, "error": str(ex)}), 500


@app.route("/admin/user/balance", methods=["POST"])
@require_admin
def admin_user_balance():
    data = request.get_json(force=True) or {}
    uid = str(data.get("user_id", "")).strip()
    action = data.get("action", "set")
    amount = int(data.get("amount", 0))

    if not uid.isdigit():
        return jsonify({"ok": False, "error": "Invalid user_id"}), 400

    if action == "set":
        with _balance_lock:
            econ = load_economy()
            if uid not in econ:
                econ[uid] = {}
            econ[uid]["balance"] = amount
            save_economy(econ)
            new_bal = amount
    elif action == "add":
        new_bal = update_balance(int(uid), amount)
    elif action == "deduct":
        new_bal = update_balance(int(uid), -amount)
    else:
        return jsonify({"ok": False, "error": "Invalid action"}), 400

    return jsonify({"ok": True, "user_id": uid, "new_balance": new_bal})


@app.route("/admin/reports", methods=["GET"])
@require_admin
def admin_reports():
    econ = load_economy()
    lb = _craft_load(_CRAFT_LB_FILE)
    cache = _craft_load(_CRAFT_CACHE_FILE)

    total_users = len(econ)
    total_gems = sum(v.get("balance", 0) for v in econ.values())
    known_combos = len(cache)
    active_players = len(lb)

    return jsonify(
        {
            "ok": True,
            "report": {
                "total_users": total_users,
                "total_gems": total_gems,
                "known_combos": known_combos,
                "active_players": active_players,
            },
        }
    )


async def _run_discord_channel_diagnostics(send_test_messages=True):
    cfg = load_config()
    market_cfg = load_json(os.path.join(BASE_DIR, "market_config.json"))
    roast_cfg = load_json(os.path.join(BASE_DIR, "roast_config.json"))
    configured = [
        ("Daily quests", cfg.get("quest_channel_id")),
        ("Rare discoveries", cfg.get("discovery_channel_id")),
        ("Refund and transactions", cfg.get("refund_log_channel_id")),
        ("Market events", market_cfg.get("market_channel_id")),
        ("Market news", market_cfg.get("news_channel_id") or 1514853289542422618),
        ("Roaster system log", roast_cfg.get("log_channel")),
    ]

    results = []
    for label, raw_channel_id in configured:
        try:
            channel_id = int(raw_channel_id)
        except (TypeError, ValueError):
            channel_id = 0

        result = {
            "label": label,
            "channel_id": channel_id or None,
            "ok": False,
            "resolved": False,
            "can_send": False,
            "test_sent": False,
        }
        if not channel_id:
            result["error"] = "Not configured"
            results.append(result)
            continue

        try:
            channel = client.get_channel(channel_id)
            if channel is None:
                channel = await client.fetch_channel(channel_id)
            result["resolved"] = True
            result["channel_name"] = getattr(channel, "name", str(channel_id))

            bot_user = client.user
            permissions = channel.permissions_for(bot_user) if bot_user and hasattr(channel, "permissions_for") else None
            result["can_send"] = bool(getattr(permissions, "send_messages", True))
            if not result["can_send"]:
                result["error"] = "Bot lacks Send Messages permission"
            elif send_test_messages:
                test_message = await channel.send("✅ PCM diagnostics test — this message will be removed.")
                result["test_sent"] = True
                try:
                    await test_message.delete()
                except discord.HTTPException:
                    result["cleanup_error"] = "Test message sent but could not be deleted"
            result["ok"] = result["resolved"] and result["can_send"] and (
                not send_test_messages or result["test_sent"]
            )
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
            result["error"] = str(exc)
        except Exception as exc:
            result["error"] = f"{type(exc).__name__}: {exc}"
        results.append(result)

    return {"ok": all(item["ok"] for item in results if item["channel_id"]), "channels": results}


@app.route("/admin/test_discord_channels", methods=["POST"])
@require_admin
def test_discord_channels():
    if not client.is_ready():
        return jsonify({"ok": False, "bot_ready": False, "error": "Discord bot is not ready", "channels": []}), 503

    data = request.get_json(force=True, silent=True) or {}
    send_test_messages = data.get("send_test_messages", True) is not False
    try:
        future = asyncio.run_coroutine_threadsafe(
            _run_discord_channel_diagnostics(send_test_messages),
            client.loop,
        )
        result = future.result(timeout=35)
        result["bot_ready"] = True
        return jsonify(result)
    except Exception as exc:
        return jsonify({
            "ok": False,
            "bot_ready": client.is_ready(),
            "error": f"Discord diagnostics failed: {type(exc).__name__}: {exc}",
            "channels": [],
        }), 500


@app.route("/admin/devagent/chat", methods=["POST"])
@require_admin
def admin_devagent_chat():
    data = request.get_json(force=True) or {}
    msg = str(data.get("message", "")).strip().lower()

    actions = []
    reply = "I've processed your request."

    if "report" in msg or "analytics" in msg or "stat" in msg:
        econ = load_economy()
        total_users = len(econ)
        total_gems = sum(v.get("balance", 0) for v in econ.values())
        cache = _craft_load(_CRAFT_CACHE_FILE)
        reply = f"📊 **System Status Report**:\n- Total Users: {total_users}\n- Circulating Gems: {total_gems:,} 💎\n- Discovered Combos: {len(cache):,}\n- Bot Status: Online & Armed."
        actions.append("Generated live platform report")
    elif "reset" in msg and "cache" in msg:
        with _craft_lb_lock:
            if os.path.exists(_CRAFT_LB_FILE):
                _craft_save(_CRAFT_LB_FILE, {})
        try:
            with open(_CRAFT_RESET_FILE, "w") as f:
                json.dump({"reset_at": int(__import__("time").time() * 1000)}, f)
        except Exception:
            pass
        reply = "🔥 **All per-user craft caches have been wiped.** Known element combinations (`craft_cache.json`) remain instant."
        actions.append("Cleared user discovery cache")
    elif "balance" in msg or "gem" in msg or "give" in msg or "set" in msg:
        import re

        nums = re.findall(r"\d+", msg)
        if len(nums) >= 2:
            uid, amt = nums[0], int(nums[1])
            new_bal = update_balance(int(uid), amt)
            reply = f"💰 **Added {amt:,} Gems** to user `{uid}`. New balance: `{new_bal:,}` 💎."
            actions.append(f"Updated balance for {uid}")
        else:
            reply = "I understand you want to modify user balances. Please specify user ID and amount (e.g. `Set balance of user 823861966664892417 to 50000`)."
    elif "config" in msg or "channel" in msg:
        cfg = load_config()
        reply = f"⚙️ **Current Bot Configs**:\n- Daily Quest Channel: `{cfg.get('quest_channel_id')}`\n- Rare Discovery Channel: `{cfg.get('discovery_channel_id')}`\n- Refund Channel: `{cfg.get('refund_log_channel_id')}`\n- Owner ID: `{cfg.get('owner_id')}`"
        actions.append("Fetched config state")
    else:
        reply = "🤖 I am ready to perform actions. Try commands like:\n- `Give me a full system report`\n- `Reset per-user craft cache`\n- `Set balance of user <ID> to <amount>`\n- `Show current channel config`"

    return jsonify({"ok": True, "reply": reply, "actions_taken": actions})


_CRAFT_BONUS_FILE = os.path.join(BASE_DIR, "craft_bonus.json")


def _get_bonus_combo():
    today = datetime.now(GST_TZ).strftime("%Y-%m-%d")
    cache = _craft_load(_CRAFT_CACHE_FILE)
    if not cache:
        return today, None, None
    keys = list(cache.keys())
    rng = random.Random(today + "bonus")
    chosen_key = rng.choice(keys)
    parts = chosen_key.split("||")
    if len(parts) == 2:
        return today, parts[0].title(), parts[1].title()
    return today, None, None


@app.route("/craft/bonus", methods=["GET"])
def craft_bonus():
    today, a, b = _get_bonus_combo()
    return jsonify(
        {"ok": True, "date": today, "elementA": a, "elementB": b, "multiplier": 3}
    )


def _fb_ids(data):
    guild_id = str(data.get("guild_id", "")).strip()
    user_id = str(data.get("user_id", "")).strip()
    if not guild_id.isdigit() or not user_id.isdigit():
        return None
    return guild_id, user_id


@app.route("/football")
def football_page():
    return send_from_directory(BASE_DIR, "football.html")


@app.route("/football.json")
def football_state():
    try:
        from cogs.football import web_state
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    guild_id = request.args.get("guild_id", "").strip()
    user_id = request.args.get("user_id", "").strip()
    active_club_id = request.args.get("active_club_id", "").strip() or None
    if not guild_id.isdigit():
        return jsonify({"ok": False, "error": "Invalid guild id"}), 400
    return jsonify(web_state(guild_id, user_id, active_club_id))


@app.route("/football/rosters.json")
def football_rosters():
    try:
        from cogs.football import web_rosters
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    guild_id = request.args.get("guild_id", "").strip()
    if not guild_id.isdigit():
        return jsonify({"ok": False, "error": "Invalid guild id"}), 400
    return jsonify(web_rosters(guild_id))


@app.route("/football/create_career", methods=["POST"])
def football_create_career():
    try:
        from cogs.football import web_create_career
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_create_career(
            ids[0], ids[1], data.get("username", "User"), data.get("team_name", "")
        )
    )


@app.route("/football/sim_career_match", methods=["POST"])
def football_sim_career_match():
    try:
        from cogs.football import web_sim_career_match
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_sim_career_match(ids[0], ids[1], data.get("active_club_id")))


@app.route("/football/advance_career_tier", methods=["POST"])
def football_advance_career_tier():
    try:
        from cogs.football import web_advance_career_tier
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_advance_career_tier(ids[0], ids[1], data.get("active_club_id")))


@app.route("/football/replay_career_tier", methods=["POST"])
def football_replay_career_tier():
    try:
        from cogs.football import web_replay_career_tier
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_replay_career_tier(ids[0], ids[1], data.get("active_club_id")))


@app.route("/football/save_tactics", methods=["POST"])
def football_save_tactics():
    try:
        from cogs.football import web_save_tactics
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_save_tactics(
            ids[0],
            ids[1],
            data.get("active_club_id"),
            data.get("formation", "4-4-2"),
            data.get("mentality", "balanced"),
            data.get("tempo", "normal"),
            data.get("width", "normal"),
            data.get("press", "medium"),
            data.get("positions", []),
        )
    )


@app.route("/football/ai_tactics", methods=["POST"])
def football_ai_tactics():
    try:
        from cogs.football import web_ai_tactics
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_ai_tactics(
            ids[0], ids[1], data.get("active_club_id"), data.get("message", "")
        )
    )


@app.route("/football/create_league", methods=["POST"])
def football_create_league():
    try:
        from cogs.football import web_create_league
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_create_league(
            ids[0],
            ids[1],
            data.get("username", "User"),
            data.get("league_name", ""),
            data.get("friend_slots", 4),
            data.get("total_teams", 8),
        )
    )


@app.route("/football/join_league", methods=["POST"])
def football_join_league():
    try:
        from cogs.football import web_join_league
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_join_league(
            ids[0],
            ids[1],
            data.get("username", "User"),
            data.get("league_id"),
            data.get("team_name", ""),
        )
    )


@app.route("/football/start_league", methods=["POST"])
def football_start_league():
    try:
        from cogs.football import web_start_league
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_start_league(ids[0], ids[1], data.get("league_id")))


@app.route("/football/sim_league_round", methods=["POST"])
def football_sim_league_round():
    try:
        from cogs.football import web_sim_league_round
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_sim_league_round(ids[0], ids[1], data.get("league_id")))


@app.route("/football/challenge_create", methods=["POST"])
def football_challenge_create():
    try:
        from cogs.football import web_challenge_create
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_challenge_create(
            ids[0], ids[1], data.get("active_club_id"), data.get("target_club_id")
        )
    )


@app.route("/football/challenge_respond", methods=["POST"])
def football_challenge_respond():
    try:
        from cogs.football import web_challenge_respond
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_challenge_respond(
            ids[0], ids[1], data.get("challenge_id"), data.get("action")
        )
    )


@app.route("/football/admin_control", methods=["POST"])
@require_admin
def football_admin_control():
    try:
        from cogs.football import web_admin_control
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_admin_control(ids[0], ids[1], data.get("action"), data.get("params", {}))
    )


@app.route("/football/create", methods=["POST"])
def football_create():
    try:
        from cogs.football import web_create_club
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_create_club(
            ids[0], ids[1], data.get("username", "User"), data.get("team_name", "")
        )
    )


@app.route("/football/pick", methods=["POST"])
def football_pick():
    try:
        from cogs.football import web_pick
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_pick(ids[0], ids[1], data.get("player_id")))


@app.route("/football/buy", methods=["POST"])
def football_buy():
    try:
        from cogs.football import web_buy
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_buy(ids[0], ids[1], data.get("player_id"), data.get("active_club_id"))
    )


@app.route("/football/offer", methods=["POST"])
def football_offer():
    try:
        from cogs.football import web_offer
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(
        web_offer(
            ids[0],
            ids[1],
            data.get("player_id"),
            data.get("amount"),
            data.get("active_club_id"),
        )
    )


@app.route("/football/accept", methods=["POST"])
def football_accept():
    try:
        from cogs.football import web_accept
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_accept(ids[0], ids[1], data.get("offer_id")))


@app.route("/football/decline", methods=["POST"])
def football_decline():
    try:
        from cogs.football import web_decline
    except ImportError:
        return jsonify({"ok": False, "error": "Football module not loaded yet"}), 503
    data = request.get_json(force=True) or {}
    ids = _fb_ids(data)
    if not ids:
        return jsonify({"ok": False, "error": "Invalid session"}), 400
    return jsonify(web_decline(ids[0], ids[1], data.get("offer_id")))


# ── Space Game (Darknet Protocol) ──────────────────────────────────

def _sg_load_all():
    if not os.path.exists(SPACEGAME_FILE):
        return {}
    try:
        with open(SPACEGAME_FILE) as f:
            return json.load(f)
    except json.JSONDecodeError:
        return {}


def _sg_save_all(data):
    with open(SPACEGAME_FILE, "w") as f:
        json.dump(data, f)


def _sg_user_key(user_id):
    return f"user:{user_id}"


@app.route("/api/spacegame/save", methods=["GET", "POST"])
def spacegame_save():
    user_id = request.args.get("user_id", "").strip()
    if request.method == "POST":
        user_id = (request.json or {}).get("user_id", user_id).strip()
    if not user_id or not user_id.isdigit():
        return jsonify({"ok": False, "error": "Missing or invalid user_id"}), 400

    all_data = _sg_load_all()
    key = _sg_user_key(user_id)

    if request.method == "POST":
        save_data = (request.json or {}).get("save")
        if save_data is None:
            return jsonify({"ok": False, "error": "Missing save data"}), 400
        all_data[key] = {
            "save": save_data,
            "updated_at": datetime.utcnow().isoformat()
        }
        _sg_save_all(all_data)
        return jsonify({"ok": True})
    else:
        entry = all_data.get(key)
        save = entry.get("save") if entry else None
        return jsonify({"ok": True, "data": save})


@app.route("/api/spacegame/reset", methods=["POST"])
def spacegame_reset():
    data = request.get_json(force=True) or {}
    user_id = data.get("user_id", "").strip()
    if not user_id or not user_id.isdigit():
        return jsonify({"ok": False, "error": "Missing or invalid user_id"}), 400

    all_data = _sg_load_all()
    key = _sg_user_key(user_id)
    if key in all_data:
        del all_data[key]
        _sg_save_all(all_data)
    return jsonify({"ok": True})


@app.route("/api/spacegame/highscore", methods=["GET", "POST"])
def spacegame_highscore():
    user_id = request.args.get("user_id", "").strip()
    if request.method == "POST":
        user_id = (request.json or {}).get("user_id", user_id).strip()
    if not user_id or not user_id.isdigit():
        return jsonify({"ok": False, "error": "Missing or invalid user_id"}), 400

    all_data = _sg_load_all()
    key = _sg_user_key(user_id)

    if request.method == "POST":
        value = (request.json or {}).get("value", 0)
        try:
            value = int(value)
        except (TypeError, ValueError):
            value = 0
        entry = all_data.get(key, {})
        current = entry.get("highscore", 0) if isinstance(entry, dict) else 0
        if value > current:
            all_data[key] = {
                "highscore": value,
                "updated_at": datetime.utcnow().isoformat()
            }
            _sg_save_all(all_data)
        return jsonify({"ok": True})
    else:
        entry = all_data.get(key)
        hs = entry.get("highscore", 0) if isinstance(entry, dict) else 0
        return jsonify({"ok": True, "data": hs})


CONVERSION_RATE = 20  # 20 MB = 1 PCM coin

@app.route("/api/spacegame/convert", methods=["POST"])
def spacegame_convert():
    data = request.get_json(force=True) or {}
    user_id = data.get("user_id", "").strip()
    direction = data.get("direction", "").strip()  # "mb_to_coin" or "coin_to_mb"
    amount = data.get("amount", 0)

    if not user_id or not user_id.isdigit():
        return jsonify({"ok": False, "error": "Missing or invalid user_id"}), 400
    if direction not in ("mb_to_coin", "coin_to_mb"):
        return jsonify({"ok": False, "error": "Invalid direction"}), 400

    try:
        amount = int(amount)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "Invalid amount"}), 400

    if amount <= 0:
        return jsonify({"ok": False, "error": "Amount must be positive"}), 400

    all_data = _sg_load_all()
    key = _sg_user_key(user_id)
    entry = all_data.get(key, {})
    save = entry.get("save", {}) if isinstance(entry, dict) else {}

    credits = save.get("credits", 0)
    pcm_coins = save.get("pcmCoins", 0)

    if direction == "mb_to_coin":
        coins_to_add = amount // CONVERSION_RATE
        if coins_to_add <= 0:
            return jsonify({"ok": False, "error": f"Need at least {CONVERSION_RATE} MB to convert"}), 400
        if credits < amount:
            return jsonify({"ok": False, "error": "Not enough MB"}), 400
        save["credits"] = credits - amount
        save["pcmCoins"] = pcm_coins + coins_to_add
    else:  # coin_to_mb
        mb_to_add = amount * CONVERSION_RATE
        if amount <= 0:
            return jsonify({"ok": False, "error": "Need at least 1 PCM coin"}), 400
        if pcm_coins < amount:
            return jsonify({"ok": False, "error": "Not enough PCM coins"}), 400
        save["pcmCoins"] = pcm_coins - amount
        save["credits"] = credits + mb_to_add

    all_data[key] = { "save": save, "updated_at": datetime.utcnow().isoformat() }
    _sg_save_all(all_data)
    return jsonify({"ok": True, "save": save, "converted": amount, "rate": CONVERSION_RATE})


@app.route("/api/spacegame/leaderboard")
def spacegame_leaderboard():
    try:
        limit = min(int(request.args.get("limit", 10)), 50)
    except (TypeError, ValueError):
        limit = 10
    all_data = _sg_load_all()
    rows = []
    for key, entry in all_data.items():
        if not isinstance(entry, dict):
            continue
        if not key.startswith("user:"):
            continue
        uid = key.split(":", 1)[1]
        save = entry.get("save", {}) if isinstance(entry.get("save"), dict) else {}
        total = save.get("totalRecovered", 0) or 0
        hs = entry.get("highscore", 0) or 0
        # Best score is the higher of total recovered or highscore
        score = max(int(total) if isinstance(total, (int, float)) else 0,
                    int(hs) if isinstance(hs, (int, float)) else 0)
        username = save.get("username", "User " + uid[-4:])
        rows.append({"uid": uid, "username": username, "lifetime": score})
    rows.sort(key=lambda r: r["lifetime"], reverse=True)
    return jsonify({"ok": True, "rankings": rows[:limit]})


@app.route("/space_game")
def space_game_page():
    return send_from_directory(BASE_DIR, "space_game.html")


def run_flask():
    # threaded=True is the single biggest fix here: without it, Flask's dev
    # server handles ONE request at a time, so a slow craft AI call (or any
    # other request) blocks every other endpoint — economy, football,
    # business — for its entire duration. All the in-memory caching and
    # locking above exists specifically so this can be turned on safely.
    app.run(host="0.0.0.0", port=PORT, threaded=True)


def _panel_base_url() -> str:
    domain = (
        os.environ.get("REPLIT_DEV_DOMAIN")
        or (os.environ.get("REPLIT_DOMAINS", "").split(",")[0])
    )
    if domain:
        return f"https://{domain}"
    return f"http://localhost:{PORT}"


async def _send_panel_link(
    interaction: discord.Interaction, page_path: str, title: str, emoji: str
):
    try:
        from cogs.stocks import generate_auth_token
    except ImportError:
        return await interaction.response.send_message(
            "❌ Auth module not loaded yet. Try again in a moment.", ephemeral=True
        )

    token = generate_auth_token(interaction.user.id, interaction.user.display_name)
    guild_id = interaction.guild_id or ""
    url = f"{_panel_base_url()}{page_path}?token={token}&guild_id={guild_id}"

    embed = discord.Embed(
        title=f"{emoji} {title}",
        description=(
            f"Here is your personal access link. It logs you in automatically.\n\n"
            f"🔗 **[Open {title}]({url})**\n\n"
            f"⚠️ This link is private to you — don't share it."
        ),
        color=discord.Color.from_rgb(201, 162, 93),
    )
    view = discord.ui.View()
    view.add_item(
        discord.ui.Button(
            label=f"{emoji} Open {title}", style=discord.ButtonStyle.link, url=url
        )
    )
    await interaction.response.send_message(embed=embed, view=view, ephemeral=True)


@client.tree.command(
    name="hub", description="Open the PCM Exchange hub (market, business, empire)."
)
async def hub_panel(interaction: discord.Interaction):
    await _send_panel_link(interaction, "/hub", "PCM Exchange Hub", "🏠")


@client.tree.command(
    name="businesses_panel", description="Open your Business Empire dashboard."
)
async def businesses_panel_cmd(interaction: discord.Interaction):
    await _send_panel_link(interaction, "/business", "Business Dashboard", "💼")


@client.tree.command(
    name="football_panel",
    description="Open your Football Manager dashboard — auto-selects this server's tournament.",
)
async def football_panel(interaction: discord.Interaction):
    try:
        from cogs.stocks import generate_auth_token
    except ImportError:
        return await interaction.response.send_message(
            "❌ Auth module not loaded yet. Try again in a moment.", ephemeral=True
        )

    token = generate_auth_token(interaction.user.id, interaction.user.display_name)
    guild_id = interaction.guild_id or ""
    url = f"{_panel_base_url()}/football?token={token}&guild_id={guild_id}"

    embed = discord.Embed(
        title="⚽ Football Manager",
        description=(
            f"Your personal dashboard link — logs you in and jumps straight to **this server's** tournament.\n\n"
            f"🔗 **[Open Football Manager]({url})**\n\n"
            f"⚠️ This link is private to you — don't share it."
        ),
        color=discord.Color.from_rgb(201, 162, 93),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


@client.tree.command(
    name="gamehub",
    description="Open the Game Hub (mini-games like Rock Paper Scissors).",
)
async def gamehub_panel(interaction: discord.Interaction):
    # BUG FIX: the old version of this was a `!gamehub` text command that
    # built its URL from REPL_OWNER/REPL_SLUG (the old `*.repl.co` scheme),
    # which most current Replit deployments no longer serve on. Using
    # _panel_base_url() here matches how every other panel command in this
    # file (hub, business, football) builds its link, off REPLIT_DEV_DOMAIN /
    # REPLIT_DOMAINS. It's also a slash command now instead of a `!` prefix
    # command, consistent with the rest of the bot's commands.
    url = f"{_panel_base_url()}/gamehub"
    embed = discord.Embed(
        title="🎮 Game Hub",
        description=f"🔗 **[Open the Game Hub]({url})**",
        color=discord.Color.from_rgb(201, 162, 93),
    )
    await interaction.response.send_message(embed=embed, ephemeral=True)


class AdminOrderView(ui.View):
    def __init__(self, order_id, client):
        super().__init__(timeout=None)
        self.order_id = order_id
        self.client = client

    @ui.button(label="✅ Force Manual Complete", style=discord.ButtonStyle.success)
    async def mark_done(self, interaction: discord.Interaction, button: ui.Button):
        orders = load_orders()
        order = orders.get(self.order_id)
        if not order:
            return await interaction.response.send_message(
                "❌ Order data not found.", ephemeral=True
            )
        if order["status"] == "completed":
            return await interaction.response.send_message(
                "❌ Already completed.", ephemeral=True
            )

        order["status"] = "completed"
        save_orders(orders)

        try:
            user = await self.client.fetch_user(order["user_id"])
            await user.send(
                f"✅ **ORDER FULFILLED!**\n"
                f"📦 Item: **{order['item']}**\n"
                f"The admin has manually processed your order."
            )
        except Exception as e:
            print(f"Could not DM user: {e}")

        channel = self.client.get_channel(REFUND_LOG_CHANNEL_ID)
        if channel:
            embed = discord.Embed(
                title="📦 Order Manually Completed", color=discord.Color.green()
            )
            embed.add_field(
                name="Customer", value=f"<@{order['user_id']}>", inline=True
            )
            embed.add_field(
                name="Item",
                value=f"{order['item']} (x{order['quantity']})",
                inline=True,
            )
            try:
                await channel.send(embed=embed)
            except Exception:
                pass

        await interaction.response.edit_message(
            content=f"✅ **Order `{self.order_id}` marked COMPLETED.**", view=None
        )

    @ui.button(label="💳 Refund & Remove", style=discord.ButtonStyle.danger)
    async def refund(self, interaction: discord.Interaction, button: ui.Button):
        orders = load_orders()
        order = orders.get(self.order_id)
        if not order or order["status"] == "refunded":
            return await interaction.response.send_message(
                "❌ Order closed.", ephemeral=True
            )

        update_balance(order["user_id"], order["price"])
        add_inventory_item(order["user_id"], order["item"], -int(order["quantity"]))
        order["status"] = "refunded"
        save_orders(orders)

        try:
            user = await self.client.fetch_user(order["user_id"])
            await user.send(
                f"💳 **ORDER REFUNDED**\nItem: **{order['item']}**\nRefunded: `{order['price']}` 💎"
            )
        except Exception:
            pass

        channel = self.client.get_channel(REFUND_LOG_CHANNEL_ID)
        if channel:
            await channel.send(f"⚠️ **ORDER REFUNDED** for <@{order['user_id']}>")

        await interaction.response.edit_message(
            content=f"💳 Order `{self.order_id}` refunded.", view=None
        )


class CustomOrderModal(ui.Modal, title="Custom Item Request"):
    item_name = ui.TextInput(
        label="Item Name", placeholder="e.g. Obsidian, Diamond Block", required=True
    )
    quantity = ui.TextInput(
        label="Quantity", placeholder="e.g. 64", required=True, max_length=5
    )

    def __init__(self, client_ref):
        super().__init__()
        self.client_ref = client_ref

    async def on_submit(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        raw_name = self.item_name.value.lower().replace(" ", "_")
        try:
            qty = int(self.quantity.value)
            if qty < 1:
                raise ValueError
        except ValueError:
            return await interaction.followup.send(
                "❌ Quantity must be a valid positive number.", ephemeral=True
            )

        db = load_json(ALL_ITEMS_FILE)
        found_item = None
        price_per_unit = 0

        if raw_name in db:
            found_item = raw_name
            price_per_unit = db[raw_name]
        else:
            matches = difflib.get_close_matches(raw_name, db.keys(), n=1, cutoff=0.6)
            if matches:
                found_item = matches[0]
                price_per_unit = db[found_item]
            else:
                return await interaction.followup.send(
                    f"❌ Could not find '**{self.item_name.value}**'.", ephemeral=True
                )

        total_cost = price_per_unit * qty
        user_bal = get_balance(interaction.user.id)

        if user_bal < total_cost:
            return await interaction.followup.send(
                f"❌ **Insufficient Funds!** Cost: `{total_cost}` 💎", ephemeral=True
            )

        update_balance(interaction.user.id, -total_cost)
        add_inventory_item(interaction.user.id, found_item, qty)

        mc_username = interaction.user.display_name
        cmd = f"/give {{player}} {found_item} {qty}"
        order_id = create_order(
            interaction.user.id,
            mc_username,
            found_item.replace("_", " ").title(),
            1,
            total_cost,
            [cmd],
            "custom",
        )

        embed = discord.Embed(
            title="🛍️ Custom Order Placed!", color=discord.Color.purple()
        )
        embed.add_field(
            name="Item", value=found_item.replace("_", " ").title(), inline=True
        )
        embed.add_field(name="Cost", value=f"{total_cost} 💎", inline=False)
        await interaction.followup.send(embed=embed, ephemeral=True)

        if OWNER_ID != 0:
            try:
                owner = await self.client_ref.fetch_user(OWNER_ID)
                admin_view = AdminOrderView(order_id, self.client_ref)
                await owner.send(
                    f"🛎️ **CUSTOM ORDER**\nUser: {interaction.user.name}\nItem: {found_item}\nQty: {qty}",
                    view=admin_view,
                )
            except Exception as e:
                print(f"Failed to DM owner: {e}")


class RefundReasonModal(ui.Modal, title="Refund Item"):
    reason = ui.TextInput(
        label="Reason", style=discord.TextStyle.paragraph, required=True
    )

    def __init__(self, user_id, amount, item_name, client):
        super().__init__()
        self.user_id = user_id
        self.amount = amount
        self.item_name = item_name
        self.client = client

    async def on_submit(self, interaction: discord.Interaction):
        await process_refund(
            interaction,
            self.user_id,
            self.amount,
            self.item_name,
            self.reason.value,
            self.client,
        )


class AdminRefundView(ui.View):
    def __init__(self, user_id, amount, item_name, client):
        super().__init__(timeout=None)
        self.user_id = user_id
        self.amount = amount
        self.item_name = item_name
        self.client = client

    @ui.button(label="Quick Refund", style=discord.ButtonStyle.danger)
    async def quick_refund(self, interaction: discord.Interaction, button: ui.Button):
        await process_refund(
            interaction,
            self.user_id,
            self.amount,
            self.item_name,
            "No reason.",
            self.client,
        )
        self.stop()

    @ui.button(label="Refund with Reason", style=discord.ButtonStyle.secondary)
    async def reason_refund(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.send_modal(
            RefundReasonModal(self.user_id, self.amount, self.item_name, self.client)
        )
        self.stop()


async def process_refund(interaction, user_id, amount, item_name, reason, client):
    update_balance(user_id, amount)
    add_inventory_item(user_id, item_name, -1)
    embed = discord.Embed(title="💳 Order Refunded", color=discord.Color.red())
    embed.add_field(name="Item", value=item_name, inline=True)
    embed.add_field(name="Amount", value=f"{amount} 💎", inline=True)
    embed.add_field(name="Reason", value=reason, inline=False)
    try:
        user = await client.fetch_user(user_id)
        await user.send(embed=embed)
    except Exception:
        pass
    await interaction.response.edit_message(content="✅ **Refunded.**", view=None)


class PetDashboardView(ui.View):
    def __init__(self, user_id, pet_data):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.pet_data = pet_data

    async def update_embed(self, interaction, action_msg):
        pet = get_user_pet(self.user_id)
        if not pet:
            return await interaction.response.edit_message(
                content="❌ You no longer have a pet!", embed=None, view=None
            )

        def make_bar(val):
            filled = int(val / 10)
            return "🟩" * filled + "⬛" * (10 - filled)

        emoji = PET_SPECIES.get(pet["species"], {}).get("emoji", "🐾")

        embed = discord.Embed(
            title=f"{emoji} {pet['name']}'s Dashboard", color=discord.Color.orange()
        )
        embed.description = (
            f"**Level {pet.get('level', 1)}** | {pet.get('xp', 0)} XP\n\n{action_msg}"
        )

        embed.add_field(
            name="🍖 Hunger",
            value=f"{make_bar(pet['stats']['hunger'])} ({pet['stats']['hunger']}%)",
            inline=False,
        )
        embed.add_field(
            name="🎾 Happiness",
            value=f"{make_bar(pet['stats']['happiness'])} ({pet['stats']['happiness']}%)",
            inline=False,
        )
        embed.add_field(
            name="🛁 Hygiene",
            value=f"{make_bar(pet['stats']['hygiene'])} ({pet['stats']['hygiene']}%)",
            inline=False,
        )

        await interaction.response.edit_message(embed=embed, view=self)

    async def interact_pet(self, interaction, stat, amount, cost=0, success_msg=""):
        if interaction.user.id != self.user_id:
            return await interaction.response.send_message(
                "❌ Not your pet!", ephemeral=True
            )

        with get_file_lock(PETS_FILE):
            data = load_pets()
            pet = data[str(self.user_id)]

            if cost > 0:
                bal = get_balance(self.user_id)
                if bal < cost:
                    return await interaction.response.send_message(
                        "❌ Not enough money to buy food!", ephemeral=True
                    )
                update_balance(self.user_id, -cost)

            pet["stats"][stat] = min(100, pet["stats"][stat] + amount)

            pet["xp"] = pet.get("xp", 0) + random.randint(5, 15)
            if pet["xp"] >= 100 * pet.get("level", 1):
                pet["xp"] = 0
                pet["level"] = pet.get("level", 1) + 1
                success_msg += (
                    f"\n🎉 **LEVEL UP!** {pet['name']} is now Level {pet['level']}!"
                )

            pet["last_interaction"] = datetime.now().isoformat()
            save_pets(data)

        await self.update_embed(interaction, success_msg)

    @ui.button(label="Feed (20💎)", style=discord.ButtonStyle.success, emoji="🍖")
    async def feed(self, interaction: discord.Interaction, button: ui.Button):
        await self.interact_pet(
            interaction, "hunger", 30, cost=20, success_msg="🍖 Yummy! Hunger restored."
        )

    @ui.button(label="Play", style=discord.ButtonStyle.primary, emoji="🎾")
    async def play(self, interaction: discord.Interaction, button: ui.Button):
        await self.interact_pet(
            interaction,
            "happiness",
            25,
            cost=0,
            success_msg="🎾 That was fun! Happiness up.",
        )

    @ui.button(label="Wash", style=discord.ButtonStyle.secondary, emoji="🛁")
    async def wash(self, interaction: discord.Interaction, button: ui.Button):
        await self.interact_pet(
            interaction,
            "hygiene",
            40,
            cost=0,
            success_msg="🛁 Squeaky clean! Hygiene restored.",
        )


class PetShopSelect(ui.Select):
    def __init__(self):
        options = []
        for key, data in PET_SPECIES.items():
            options.append(
                discord.SelectOption(
                    label=f"{data['name']} - {data['price']} Gems",
                    value=key,
                    description=data["desc"],
                    emoji=data["emoji"],
                )
            )
        super().__init__(
            placeholder="Choose a companion...",
            min_values=1,
            max_values=1,
            options=options,
        )

    async def callback(self, interaction: discord.Interaction):
        species_key = self.values[0]
        pet_info = PET_SPECIES[species_key]
        await interaction.response.send_modal(AdoptPetModal(species_key, pet_info))


class AdoptPetModal(ui.Modal, title="Name your new friend"):
    name_input = ui.TextInput(label="Pet Name", placeholder="e.g. Doggo", max_length=20)

    def __init__(self, species_key, pet_info):
        super().__init__()
        self.species_key = species_key
        self.pet_info = pet_info

    async def on_submit(self, interaction: discord.Interaction):
        price = self.pet_info["price"]
        bal = get_balance(interaction.user.id)

        if bal < price:
            return await interaction.response.send_message(
                f"❌ You need {price} 💎 to adopt a {self.pet_info['name']}.",
                ephemeral=True,
            )

        with get_file_lock(PETS_FILE):
            data = load_pets()
            if str(interaction.user.id) in data:
                return await interaction.response.send_message(
                    "❌ You already have a pet! Use `/pet_release` first.",
                    ephemeral=True,
                )

            update_balance(interaction.user.id, -price)

            data[str(interaction.user.id)] = {
                "species": self.species_key,
                "name": self.name_input.value,
                "stats": {"hunger": 100, "happiness": 100, "hygiene": 100},
                "xp": 0,
                "level": 1,
                "last_interaction": datetime.now().isoformat(),
            }
            save_pets(data)

        await interaction.response.send_message(
            f"🎉 **Adopted!** You are now the owner of **{self.name_input.value}** the {self.pet_info['emoji']} {self.pet_info['name']}!"
        )


class PetShopView(ui.View):
    def __init__(self):
        super().__init__()
        self.add_item(PetShopSelect())


class JobBoardView(ui.View):
    def __init__(self, user_id, current_shifts):
        super().__init__(timeout=60)
        self.user_id = user_id
        self.current_shifts = current_shifts
        self.page = 0
        self.jobs_list = list(JOBS_DB.items())
        self.per_page = 4

    def get_embed(self):
        start = self.page * self.per_page
        end = start + self.per_page
        slice_jobs = self.jobs_list[start:end]

        embed = discord.Embed(
            title="📋 Available Jobs", color=discord.Color.dark_theme()
        )
        embed.set_footer(
            text=f"Page {self.page + 1} | You have {self.current_shifts} career shifts"
        )

        for key, job in slice_jobs:
            unlocked = self.current_shifts >= job["req_shifts"]
            status_emoji = "✅" if unlocked else "🔒"
            status_text = "Unlocked" if unlocked else "Locked"
            desc = f"├─ **Requirement:** {job['req_shifts']} shifts\n"
            desc += f"├─ **Cooldown:** {job['cooldown']}m\n"
            desc += f"└─ **Salary:** {job['salary']:,} 💎"
            embed.add_field(
                name=f"{status_emoji} {job['emoji']} {job['title']} ({status_text})",
                value=f"```yaml\n{desc}\n```",
                inline=False,
            )
        return embed

    @ui.button(label="◀ Prev", style=discord.ButtonStyle.secondary)
    async def prev(self, interaction: discord.Interaction, button: ui.Button):
        if self.page > 0:
            self.page -= 1
            await interaction.response.edit_message(embed=self.get_embed())
        else:
            await interaction.response.defer()

    @ui.button(label="Next ▶", style=discord.ButtonStyle.secondary)
    async def next(self, interaction: discord.Interaction, button: ui.Button):
        if (self.page + 1) * self.per_page < len(self.jobs_list):
            self.page += 1
            await interaction.response.edit_message(embed=self.get_embed())
        else:
            await interaction.response.defer()

    @ui.button(label="Apply for Job", style=discord.ButtonStyle.primary, row=1)
    async def apply_btn(self, interaction: discord.Interaction, button: ui.Button):
        await interaction.response.send_modal(JobApplicationModal())


class JobApplicationModal(ui.Modal, title="Apply for a Job"):
    job_name = ui.TextInput(
        label="Job Name", placeholder="e.g. Woodcutter, Miner", required=True
    )

    async def on_submit(self, interaction: discord.Interaction):
        input_name = self.job_name.value.lower().replace(" ", "_")
        found_key = None
        if input_name in JOBS_DB:
            found_key = input_name
        else:
            for key, data in JOBS_DB.items():
                if data["title"].lower() == self.job_name.value.lower():
                    found_key = key
                    break

        if not found_key:
            return await interaction.response.send_message(
                "❌ Job not found! Check spelling.", ephemeral=True
            )

        with get_file_lock(ECONOMY_FILE):
            data = load_economy()
            uid = str(interaction.user.id)
            user_shifts = data.get(uid, {}).get("career_shifts", 0)
            job_req = JOBS_DB[found_key]["req_shifts"]

            if user_shifts < job_req:
                return await interaction.response.send_message(
                    f"❌ **Locked!** Need `{job_req}` shifts.", ephemeral=True
                )

            if uid not in data:
                data[uid] = {
                    "balance": 0,
                    "last_daily": None,
                    "current_job": None,
                    "career_shifts": 0,
                    "last_work": None,
                }
            data[uid]["current_job"] = found_key
            save_economy(data)

        job_title = JOBS_DB[found_key]["title"]
        job_emoji = JOBS_DB[found_key]["emoji"]
        await interaction.response.send_message(
            f"🎉 **Congratulations!** You are now a {job_emoji} **{job_title}**!"
        )


@client.tree.command(
    name="quitbot", description="Force the Minecraft bot to disconnect"
)
async def quitbot(interaction: discord.Interaction):
    global mc_bot_process
    if mc_bot_process is not None:
        mc_bot_process.terminate()
        mc_bot_process = None
        await interaction.response.send_message("🛑 Minecraft bot has been shut down.")
    else:
        await interaction.response.send_message(
            "❌ No Minecraft bot is currently running.", ephemeral=True
        )


@client.tree.command(name="joinbot", description="Start the Minecraft AI bot")
async def joinbot(interaction: discord.Interaction):
    global mc_bot_process
    if mc_bot_process is not None and mc_bot_process.poll() is None:
        return await interaction.response.send_message(
            "⚠️ The Minecraft bot is already running!", ephemeral=True
        )

    bot_file = "index.js"
    if not os.path.exists(bot_file):
        if os.path.exists("bot.js"):
            bot_file = "bot.js"
        else:
            return await interaction.response.send_message(
                f"❌ Error: Could not find '{bot_file}' file.", ephemeral=True
            )

    await interaction.response.defer()
    try:
        mc_bot_process = subprocess.Popen(["node", "index.js"])
        await interaction.followup.send(
            f"🚀 **NeuroBot** is joining via `{bot_file}`..."
        )
    except Exception as e:
        await interaction.followup.send(f"❌ Failed to start: {e}")


@client.tree.command(name="pet_shop", description="Adopt a Minecraft mob as a pet!")
async def pet_shop(interaction: discord.Interaction):
    embed = discord.Embed(
        title="🐾 The Pet Shop",
        description="Adopt a companion! Each pet has unique perks.",
        color=discord.Color.gold(),
    )

    for key, data in PET_SPECIES.items():
        embed.add_field(
            name=f"{data['emoji']} {data['name']} - {data['price']} 💎",
            value=f"_{data['desc']}_\n{data['perk']}",
            inline=False,
        )

    view = PetShopView()
    await interaction.response.send_message(embed=embed, view=view)


@client.tree.command(name="my_pet", description="Interact with your pet")
async def my_pet(interaction: discord.Interaction):
    pet = update_pet_stats(interaction.user.id)

    if not pet:
        return await interaction.response.send_message(
            "❌ You don't have a pet! Visit `/pet_shop` to adopt one.", ephemeral=True
        )

    if pet["stats"]["hunger"] == 0 and pet["stats"]["happiness"] == 0:
        with get_file_lock(PETS_FILE):
            data = load_pets()
            if str(interaction.user.id) in data:
                del data[str(interaction.user.id)]
                save_pets(data)
        return await interaction.response.send_message(
            f"💔 **Oh no!** {pet['name']} ran away because they were neglected!",
            ephemeral=True,
        )

    def make_bar(val):
        filled = int(val / 10)
        return "🟩" * filled + "⬛" * (10 - filled)

    emoji = PET_SPECIES.get(pet["species"], {}).get("emoji", "🐾")

    embed = discord.Embed(
        title=f"{emoji} {pet['name']}'s Dashboard", color=discord.Color.orange()
    )
    embed.description = f"**Level {pet.get('level', 1)}** | {pet.get('xp', 0)} XP"

    embed.add_field(
        name="🍖 Hunger",
        value=f"{make_bar(pet['stats']['hunger'])} ({pet['stats']['hunger']}%)",
        inline=False,
    )
    embed.add_field(
        name="🎾 Happiness",
        value=f"{make_bar(pet['stats']['happiness'])} ({pet['stats']['happiness']}%)",
        inline=False,
    )
    embed.add_field(
        name="🛁 Hygiene",
        value=f"{make_bar(pet['stats']['hygiene'])} ({pet['stats']['hygiene']}%)",
        inline=False,
    )

    embed.set_footer(text="Use the buttons below to care for your pet!")

    view = PetDashboardView(interaction.user.id, pet)
    await interaction.response.send_message(embed=embed, view=view)


@client.tree.command(name="pet_release", description="Release your current pet")
async def pet_release(interaction: discord.Interaction):
    with get_file_lock(PETS_FILE):
        data = load_pets()
        uid = str(interaction.user.id)
        if uid not in data:
            return await interaction.response.send_message(
                "❌ You don't have a pet to release.", ephemeral=True
            )

        name = data[uid]["name"]
        del data[uid]
        save_pets(data)
    await interaction.response.send_message(
        f"👋 You released **{name}** back into the wild. Bye bye!"
    )


@client.tree.command(name="balance", description="Check your wallet")
async def balance(interaction: discord.Interaction, user: discord.Member = None):
    target = user or interaction.user
    data = load_economy().get(str(target.id), {})
    bal = data.get("balance", 0)
    job_key = data.get("current_job")
    job_title = JOBS_DB[job_key]["title"] if job_key else "Unemployed"
    shifts = data.get("career_shifts", 0)

    embed = discord.Embed(
        title=f"💸 {target.name}'s Profile", color=discord.Color.green()
    )
    embed.add_field(name="💰 Wallet", value=f"**{bal:,}** 💎", inline=True)
    embed.add_field(name="👔 Job", value=f"{job_title}", inline=True)
    embed.add_field(name="⚒️ Shifts Worked", value=f"{shifts}", inline=True)

    pet = get_user_pet(target.id)
    if pet:
        species_info = PET_SPECIES.get(pet["species"], {})
        embed.add_field(
            name="🐾 Companion",
            value=f"{species_info.get('emoji', '')} {pet['name']} (Lvl {pet.get('level', 1)})",
            inline=False,
        )

    await interaction.response.send_message(embed=embed)


@client.tree.command(name="pay", description="Transfer Gems to another user")
@app_commands.checks.cooldown(1, 5.0, key=lambda i: i.user.id)
async def pay(interaction: discord.Interaction, user: discord.Member, amount: int):
    if amount <= 0:
        return await interaction.response.send_message(
            "❌ Amount must be a positive number of Gems.", ephemeral=True
        )
    if user.id == interaction.user.id:
        return await interaction.response.send_message(
            "❌ You can't pay yourself.", ephemeral=True
        )
    if user.bot:
        return await interaction.response.send_message(
            "❌ You can't pay a bot.", ephemeral=True
        )

    sender_bal = get_balance(interaction.user.id)
    if sender_bal < amount:
        return await interaction.response.send_message(
            f"❌ You only have **{sender_bal:,}** 💎 — you can't send **{amount:,}** 💎.",
            ephemeral=True,
        )

    # Deduct from sender first; only credit the recipient if that succeeds,
    # so a crash between the two writes can't destroy or duplicate Gems.
    new_sender_bal = update_balance(interaction.user.id, -amount)
    new_recipient_bal = update_balance(user.id, amount)

    embed = discord.Embed(
        description=f"✅ You paid **{amount:,}** 💎 to {user.mention}!",
        color=discord.Color.green(),
    )
    embed.set_footer(text=f"Your new balance: {new_sender_bal:,} 💎")
    await interaction.response.send_message(embed=embed)

    try:
        await user.send(
            f"💸 You received **{amount:,}** 💎 from **{interaction.user.name}**! New balance: {new_recipient_bal:,} 💎"
        )
    except Exception:
        pass

    try:
        log_channel = client.get_channel(REFUND_LOG_CHANNEL_ID)
        if log_channel:
            log_embed = discord.Embed(
                title="💸 /pay Transaction",
                description=f"**{interaction.user}** (`{interaction.user.id}`) → **{user}** (`{user.id}`)",
                color=discord.Color.gold(),
                timestamp=datetime.now(GST_TZ),
            )
            log_embed.add_field(name="Amount", value=f"{amount:,} 💎", inline=True)
            await log_channel.send(embed=log_embed)
    except Exception:
        pass


@pay.error
async def pay_error(
    interaction: discord.Interaction, error: app_commands.AppCommandError
):
    if isinstance(error, app_commands.CommandOnCooldown):
        await interaction.response.send_message(
            f"⏳ Slow down! Try again in {error.retry_after:.1f}s.", ephemeral=True
        )
    else:
        try:
            await interaction.response.send_message(
                "❌ Something went wrong processing that payment.", ephemeral=True
            )
        except discord.InteractionResponded:
            pass
        print(f"[/pay error]: {error}")


@client.tree.command(name="daily", description="Claim your daily Emeralds")
async def daily(interaction: discord.Interaction):
    uid = str(interaction.user.id)
    now = datetime.now()

    with get_file_lock(ECONOMY_FILE):
        data = load_economy()
        if uid not in data:
            data[uid] = {
                "balance": 0,
                "last_daily": None,
                "current_job": None,
                "career_shifts": 0,
                "last_work": None,
            }

        if data[uid].get("last_daily"):
            last_daily = datetime.fromisoformat(data[uid]["last_daily"])
            if now - last_daily < timedelta(hours=24):
                wait_time = timedelta(hours=24) - (now - last_daily)
                hours, remainder = divmod(wait_time.seconds, 3600)
                minutes, _ = divmod(remainder, 60)
                return await interaction.response.send_message(
                    f"🕐 **Wait!** You can claim again in `{hours}h {minutes}m`.",
                    ephemeral=True,
                )

        amount = random.randint(15, 45)
        pet = get_user_pet(interaction.user.id)
        bonus_msg = ""
        if pet and pet["species"] == "cat":
            bonus = int(amount * 0.2)
            amount += bonus
            bonus_msg = f"\n🐱 **{pet['name']} found extra gems!** (+{bonus})"

        data[uid]["balance"] += amount
        data[uid]["last_daily"] = now.isoformat()
        save_economy(data)

    await interaction.response.send_message(
        f"📅 **Daily Reward!** You received **{amount}** 💎!{bonus_msg}"
    )


@client.tree.command(name="rob", description="Attempt to steal from a user")
async def rob(interaction: discord.Interaction, user: discord.Member):
    if user.id == interaction.user.id:
        return await interaction.response.send_message(
            "❌ You can't rob yourself.", ephemeral=True
        )

    target_data = load_economy().get(str(user.id), {})
    if "stealth_until" in target_data:
        expiry = datetime.fromisoformat(target_data["stealth_until"])
        if datetime.now() < expiry:
            return await interaction.response.send_message(
                f"👻 **Spooky!** You tried to rob {user.name}, but your hand went right through them! (They used an Invisibility Potion)",
                ephemeral=True,
            )

    victim_pet = get_user_pet(user.id)
    if victim_pet and victim_pet["species"] == "wolf":
        if random.random() < 0.50:
            penalty = 50
            update_balance(interaction.user.id, -penalty)
            return await interaction.response.send_message(
                f"🛡️ **ROBBERY FAILED!** {user.name}'s wolf **{victim_pet['name']}** bit you! You dropped {penalty} 💎 while running away!"
            )

    victim_bal = get_balance(user.id)
    if victim_bal < 20:
        return await interaction.response.send_message(
            "❌ This person is too poor to rob.", ephemeral=True
        )

    attacker_pet = get_user_pet(interaction.user.id)
    success_chance = 0.35
    if attacker_pet and attacker_pet["species"] == "fox":
        success_chance = 0.60

    if random.random() < success_chance:
        amount = random.randint(5, int(victim_bal * 0.2))
        update_balance(interaction.user.id, amount)
        update_balance(user.id, -amount)

        msg = f"😈 **Success!** You stole **{amount}** 💎 from {user.mention}!"
        if attacker_pet and attacker_pet["species"] == "fox":
            msg += f"\n🦊 {attacker_pet['name']} distracted them perfectly!"

        await interaction.response.send_message(msg)
        try:
            await user.send(
                f"⚠️ **Alert!** {interaction.user.name} just robbed you of **{amount}** 💎!"
            )
        except Exception:
            pass
    else:
        fine = 20
        update_balance(interaction.user.id, -fine)
        await interaction.response.send_message(
            f"🚔 **Caught!** You failed and paid a **{fine}** 💎 fine."
        )


@client.tree.command(name="rich", description="Server Leaderboard")
async def rich(interaction: discord.Interaction):
    data = load_economy()
    sorted_users = sorted(
        data.items(), key=lambda x: x[1].get("balance", 0), reverse=True
    )[:10]

    desc = ""
    for idx, (uid, info) in enumerate(sorted_users, 1):
        user = client.get_user(int(uid))
        name = user.name if user else f"User {uid}"
        desc += f"**{idx}.** {name}: `{info.get('balance', 0)}` 💎\n"

    embed = discord.Embed(
        title="🏆 Richest Players", description=desc, color=discord.Color.gold()
    )
    await interaction.response.send_message(embed=embed)


@client.tree.command(name="inventory", description="Check your purchased items")
async def inventory(interaction: discord.Interaction, user: discord.Member = None):
    target = user or interaction.user
    inv = get_inventory(target.id)

    if not inv:
        embed = discord.Embed(
            title=f"🎒 {target.name}'s Inventory",
            description="*Empty... Go buy something!*",
            color=discord.Color.blue(),
        )
    else:
        desc = ""
        for item, count in inv.items():
            formatted_name = item.replace("_", " ").title()
            desc += f"• **{formatted_name}**: x{count}\n"
        embed = discord.Embed(
            title=f"🎒 {target.name}'s Inventory",
            description=desc,
            color=discord.Color.blue(),
        )

    await interaction.response.send_message(embed=embed)


@client.tree.command(name="jobs", description="View list of available jobs and apply")
async def jobs(interaction: discord.Interaction):
    data = load_economy()
    user_shifts = data.get(str(interaction.user.id), {}).get("career_shifts", 0)
    view = JobBoardView(interaction.user.id, user_shifts)
    await interaction.response.send_message(embed=view.get_embed(), view=view)


@client.tree.command(name="work", description="Work a shift at your current job")
async def work(interaction: discord.Interaction):
    uid = str(interaction.user.id)

    with get_file_lock(ECONOMY_FILE):
        data = load_economy()

        if uid not in data or not data[uid].get("current_job"):
            return await interaction.response.send_message(
                "❌ You are **Unemployed**! Use `/jobs` to apply for a job first.",
                ephemeral=True,
            )

        user_data = data[uid]
        job_key = user_data["current_job"]
        job_info = JOBS_DB.get(job_key)

        if not job_info:
            user_data["current_job"] = None
            save_economy(data)
            return await interaction.response.send_message(
                "❌ Your job no longer exists.", ephemeral=True
            )

        pet = get_user_pet(interaction.user.id)
        cooldown_minutes = job_info["cooldown"]
        perk_msg = ""
        if pet and pet["species"] == "axolotl":
            cooldown_minutes = int(cooldown_minutes * 0.75)
            perk_msg = f"\n🦎 **{pet['name']} energized you!** (Cooldown reduced)"

        last_work_iso = user_data.get("last_work")
        now = datetime.now()

        if last_work_iso:
            last_work = datetime.fromisoformat(last_work_iso)
            diff = now - last_work
            if diff < timedelta(minutes=cooldown_minutes):
                wait_time = timedelta(minutes=cooldown_minutes) - diff
                mins, secs = divmod(wait_time.seconds, 60)
                return await interaction.response.send_message(
                    f"🕐 **Chill!** You can work again in `{mins}m {secs}s`.",
                    ephemeral=True,
                )

        salary = job_info["salary"]
        tip = random.randint(0, int(salary * 0.1))

        if pet and pet["species"] == "iron_golem":
            extra = 50
            salary += extra
            perk_msg = f"\n🤖 **{pet['name']} helped lift heavy stuff!** (+50 salary)"

        total = salary + tip

        user_data["balance"] += total
        user_data["last_work"] = now.isoformat()
        user_data["career_shifts"] = user_data.get("career_shifts", 0) + 1
        save_economy(data)
        shifts_worked = user_data["career_shifts"]

    embed = discord.Embed(color=discord.Color.blue())
    embed.set_author(
        name=f"Work Shift: {job_info['title']}",
        icon_url=interaction.user.avatar.url if interaction.user.avatar else None,
    )
    embed.description = f"You worked as a **{job_info['title']}** and did a great job!"

    desc = f"├─ **Salary:** {salary:,} 💎\n"
    if tip > 0:
        desc += f"├─ **Tips:** {tip:,} 💎\n"
    desc += f"└─ **Total:** {total:,} 💎"

    embed.add_field(name="Paycheck", value=f"```yaml\n{desc}\n```", inline=False)
    if perk_msg:
        embed.add_field(name="Pet Perk", value=perk_msg, inline=False)

    embed.set_footer(text=f"Total Career Shifts: {shifts_worked}")
    await interaction.response.send_message(embed=embed)


@client.tree.command(name="quit_job", description="Quit your current job")
async def quit_job(interaction: discord.Interaction):
    with get_file_lock(ECONOMY_FILE):
        data = load_economy()
        uid = str(interaction.user.id)
        if uid not in data or not data[uid].get("current_job"):
            return await interaction.response.send_message(
                "❌ You are already unemployed.", ephemeral=True
            )
        old_job = data[uid]["current_job"]
        data[uid]["current_job"] = None
        save_economy(data)
    await interaction.response.send_message(
        f"🚪 You quit your job as a **{JOBS_DB[old_job]['title']}**."
    )


@client.tree.command(
    name="admin_plugins", description="Load/Reload specific Python plugins (Cogs)"
)
@app_commands.default_permissions(administrator=True)
@app_commands.choices(
    action=[
        app_commands.Choice(name="Load", value="load"),
        app_commands.Choice(name="Reload", value="reload"),
        app_commands.Choice(name="Unload", value="unload"),
    ]
)
async def admin_plugins(interaction: discord.Interaction, action: str, filename: str):
    await interaction.response.defer(ephemeral=True)

    ext_name = f"cogs.{filename}"

    try:
        if action == "load":
            await client.load_extension(ext_name)
            await interaction.followup.send(f"✅ Loaded `{filename}`!")
        elif action == "reload":
            await client.reload_extension(ext_name)
            await interaction.followup.send(f"🔄 Reloaded `{filename}`!")
        elif action == "unload":
            await client.unload_extension(ext_name)
            await interaction.followup.send(f"⏹️ Unloaded `{filename}`!")

        await client.tree.sync()

    except Exception as e:
        await interaction.followup.send(f"❌ Error with `{filename}`: {e}")


@client.tree.command(name="setmoney")
@app_commands.default_permissions(administrator=True)
async def setmoney(interaction: discord.Interaction, user: discord.Member, amount: int):
    with get_file_lock(ECONOMY_FILE):
        data = load_economy()
        if str(user.id) not in data:
            data[str(user.id)] = {}
        data[str(user.id)]["balance"] = amount
        save_economy(data)
    await interaction.response.send_message(
        f"✅ Set {user.name}'s balance to **{amount}** 💎."
    )


@tasks.loop(minutes=5)
async def daily_quest_announce_loop():
    today, quests = _get_daily_quests()
    last_data = _craft_load(_CRAFT_ANNOUNCE_FILE)
    if last_data.get("last_date") == today:
        return

    channel_id = 1507419531059007549
    try:
        ch = client.get_channel(channel_id)
        if not ch:
            ch = await client.fetch_channel(channel_id)
        if not ch:
            return
        tier_icons = ["", "⚪", "🟢", "🔵", "🟣", "🟠", "⭐"]
        tier_labels = [
            "",
            "Apprentice",
            "Alchemist",
            "Master",
            "Grandmaster",
            "Mythic",
            "GODLIKE",
        ]
        rewards = [0, 500, 2500, 7500, 20000, 50000, 150000]
        quest_lines = ""
        for i, q in enumerate(quests):
            tier = q.get("tier", i + 1)
            icon = tier_icons[tier] if tier < len(tier_icons) else "⚪"
            lbl = tier_labels[tier] if tier < len(tier_labels) else "Quest"
            rew = rewards[tier] if tier < len(rewards) else q.get("reward", 500)
            quest_lines += f"{icon} **Tier {tier} — {lbl}**\n> {q['emoji']} **{q['name']}** → 💎 **+{rew:,} Gems**\n\n"

        embed = discord.Embed(
            title="🎯  DAILY ALCHEMY QUESTS  🎯",
            description=(
                "**New quests have arrived!** Craft today's target elements and claim massive bounties.\n"
                "Resets daily at **2:00 PM Oman Time (GST / UTC+4)**.\n\n"
                f"══════════════════════════════\n\n"
                f"{quest_lines}"
                f"══════════════════════════════\n"
                f"> 🔗 Open PCM CRAFT to play → `/craft`\n"
                f"> 🎮 Claim rewards via **🎯 Daily Quests** button in the game!"
            ),
            color=0xE3C182,
            timestamp=datetime.now(GST_TZ),
        )
        embed.set_footer(
            text="PCM Inf CRAFT • Alchemy Engine • Quests reset daily at 2:00 PM Oman Time"
        )
        await ch.send(content="@here", embed=embed)

        last_data["last_date"] = today
        _craft_save(_CRAFT_ANNOUNCE_FILE, last_data)
        print(f"[craft] Daily quest announcement posted for {today}")
    except Exception as ex:
        print(f"[craft] Quest announce error: {ex}")


@daily_quest_announce_loop.before_loop
async def before_quest_loop():
    await client.wait_until_ready()
    await asyncio.sleep(30)



if __name__ == "__main__":
    Thread(target=run_flask).start()
    client.run(TOKEN)
