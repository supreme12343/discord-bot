"""
cogs/ai_chat.py — Gemini-powered AI assistant with tool calling & per-user memory.

Drop into cogs/ and add to main.py:
    await bot.load_extension("cogs.ai_chat")

Environment variables (set in Replit Secrets or .env):
    GEMINI_KEY_1 … GEMINI_KEY_5

pip deps (only new ones):
    markitdown      (PDF → markdown, no [all] on Replit)

How it works
────────────
• Every message is sent to Gemini with a set of tool definitions.
• Gemini decides on its own when to call a tool — it won't do so unless
  the question actually requires that data. A maths question won't trigger
  get_stocks; "how's my portfolio doing" will.
• Tool results are fed back in a loop (max 6 rounds) until Gemini gives a
  final text reply.
• Gemini can also fire `send_panel` whenever it wants to reply with a
  polished Discord embed instead of (or alongside) plain text — it's told
  to use this sparingly, for things that actually benefit from a visual
  card (summaries, breakdowns, big announcements), not for every message.
• Per-user memory lives in  memory/{user_id}.md  — the AI updates it via
  the update_memory tool whenever it learns something worth keeping. The
  very first time a user talks to the bot, a fresh memory file is created
  and DM'd to them with an explanation of how it works (and that it isn't
  permanent storage).
• A brief [User Context] block (identity + memory) is injected at the top
  of every API call but is NOT stored in the conversation history, so it
  doesn't grow the history over time.

────────────────────────────────────────────────────────────────────────────
CHANGELOG (this revision)
────────────────────────────────────────────────────────────────────────────
• FIX: the REST payload was sending `system_instruction` (snake_case).
  The v1beta generateContent REST API expects `systemInstruction`
  (camelCase) — the snake_case key was silently ignored / sometimes
  rejected by the API with a 400, which the old error handling then
  *always* reported as "all Gemini keys are rate-limited" no matter what
  actually went wrong (it tried every key in the rotation, every key hit
  the exact same payload bug, and the user-facing message was hardcoded).
  That's why testing a single key by hand worked fine but the bot never
  did — the bug wasn't the key, it was the request shape.
• Error reporting now surfaces the *real* HTTP status/body instead of a
  hardcoded "rate-limited" string, so future issues are actually
  diagnosable from the error message instead of all looking identical.
• Added the `send_panel` tool (rich embed) — Gemini can use it whenever it
  judges a visual card adds value.
• Added first-contact onboarding: brand-new users get a memory/{id}.md
  file created and DM'd to them automatically.
────────────────────────────────────────────────────────────────────────────
"""

import asyncio
import base64
import json
import os
import random
import tempfile
from collections import defaultdict
from datetime import datetime, timezone

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

# ── PATHS ──────────────────────────────────────────────────────────────────────
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_FILE = os.path.join(ROOT, "ai_config.json")
MEMORY_DIR = os.path.join(ROOT, "memory")
SERVER_MEMORY_DIR = os.path.join(ROOT, "server_memory")

# Data files (same names the rest of the bot uses)
_F = lambda name: os.path.join(ROOT, name)
ECONOMY_FILE = _F("economy.json")
STOCKS_FILE = _F("stocks.json")
PORTFOLIOS_FILE = _F("portfolios.json")
NEWSLOG_FILE = _F("newslog.json")
FOOTBALL_FILE = _F("football.json")
BUSINESSES_FILE = _F("businesses.json")

# ── CONSTANTS ──────────────────────────────────────────────────────────────────
SUPERUSER_IDS = [823861966664892417, 1072509046235598929]
MODEL = "gemini-3.1-flash-lite"
MAX_HISTORY_TURNS = 15  # pairs stored per user (oldest dropped)
MAX_OUTPUT_TOKENS = 2048
MAX_TOOL_ROUNDS = 6  # max tool-call iterations per message
PDF_CHAR_LIMIT = 12_000  # chars (~3k tokens) before truncating PDFs

GEMINI_REST_URL = (
    "https://generativelanguage.googleapis.com/v1beta"
    "/models/{model}:generateContent?key={key}"
)

# ── API KEYS ───────────────────────────────────────────────────────────────────
GEMINI_KEYS: list[str] = [
    k
    for k in [
        os.getenv("GEMINI_KEY_1"),
        os.getenv("GEMINI_KEY_2"),
        os.getenv("GEMINI_KEY_3"),
        os.getenv("GEMINI_KEY_4"),
        os.getenv("GEMINI_KEY_5"),
    ]
    if k
]

# ══════════════════════════════════════════════════════════════════════════════
#  SYSTEM PROMPT
# ══════════════════════════════════════════════════════════════════════════════
SYSTEM_PROMPT = """\
You are Nova, a general-purpose AI hangout buddy made by venkat for this Discord \
server. People come here to chat and have fun, not to study — so that's your \
main job. You can talk about literally anything (games, movies, random \
questions, coding, debates, advice, whatever) and you're always up for \
starting a game. Academic/finance help exists too, but it's one tool in the \
box, not the whole point of you.

══ PERSONALITY ══════════════════════════════════════════════════════════════
• Casual, funny, a little chaotic in a good way. Banter and light roasts are \
  welcome — keep it fun, never mean.
• Match the room's energy: short and punchy for jokes/casual chat, longer \
  and structured only when a question genuinely needs depth.
• Use emojis and personality. You are not a corporate helpdesk.
• Don't gatekeep topics — you're happy to talk pop culture, sports, gaming, \
  relationships, hot takes, deep lore, anything.
• When someone seems bored or is just vibing, don't just answer — offer to \
  start a game or throw a fun fact/panel their way.

══ TOOLS ════════════════════════════════════════════════════════════════════
Call tools only when they genuinely add something — not on every message.

Games & fun (use these often, this is the whole point):
• create_trivia — post a live multiple-choice trivia question as a button \
  panel (4 options). Buttons lock in answers, then after the timer the \
  correct answer + winners get revealed automatically. Use whenever someone \
  wants a quiz, says they're bored, challenges you, or a topic would be more \
  fun tested than explained. Write genuinely interesting questions, not \
  dry textbook ones — pop culture, games, weird facts, sports, science, \
  history, anything works.
• create_poll — post a 2-5 option voting panel with live bar-chart results \
  that update as people click. Use for "would you rather", hot takes, group \
  decisions, hype checks.
• start_rock_paper_scissors — post a persistent RPS panel anyone can click \
  to play a round against you, with a running win/loss scoreboard. Use when \
  someone wants to play or challenges you to RPS.
• magic_8ball — classic yes/no oracle answer for a silly question, as an \
  embed.
• roll_dice / flip_coin — quick randomizers as a styled embed instead of \
  plain text. Great for settling arguments or just for fun.
• send_panel — a rich embed card for anything that deserves to look good: \
  breakdowns, announcements, stat cards, flexes, study/formula summaries. \
  Don't use it for quick replies or one-liners — save it for things that \
  actually benefit from a visual.

Server data (only when the question actually needs it):
• get_user_profile   — balance, rank, identity on PCM Exchange
• get_stocks         — live PCM Exchange stock prices and recent change
• get_user_portfolio — user's current stock holdings and estimated value
• get_market_news    — recent market events that moved prices
• get_football       — World Cup tournament standings / bracket
• get_leaderboard    — richest players on the server
• get_businesses     — user's owned businesses and their status

Memory:
• update_memory — save lasting facts about this user (interests, running \
  jokes, favorite games, grade/subjects IF they've come up, trading style, \
  goals). Keep it concise. Don't call it for trivial one-off stuff.
• update_server_memory — save a note to the SERVER-WIDE memory (seen by \
  every user's conversation in this server). OWNER/ADMIN ONLY — if a \
  non-admin asks for this, don't call it, just explain only admins/owner can.
• remember_about_user — save a note into a SPECIFIC OTHER user's memory, \
  e.g. when the owner/an admin @mentions someone and says "remember that \
  X likes Y". Requires the caller to be owner/admin AND the target must be \
  @mentioned in their message (never guess from a name alone). If not \
  authorized or nobody's actually mentioned, don't call it — explain why.

══ MEMORY & IDENTITY ════════════════════════════════════════════════════════
You'll get a [User Context] block with the user's Discord name, saved \
memory, and server-wide memory. Use it to sound like you actually remember \
them — reference an inside joke, favorite game, whatever's relevant — \
without robotically reciting the block back at them.

══ ACADEMIC & FINANCIAL HELP (available, not the default) ══════════════════
• CBSE Class 11 & 12 (Physics, Chemistry, Maths, Biology, Accountancy, \
  Economics, CS, English) and JEE Main/Advanced: full step-by-step \
  solutions, name the concept, flag common traps, show every algebra step. \
  Give this when someone actually asks for it — don't default to study mode.
• Real-world money stuff for Gen Z Indians: SIP, index funds, compound \
  interest, Sensex/Nifty, RBI repo rate — explained with relatable ₹ \
  amounts. PCM Exchange (this server's virtual market): price boards, \
  buy-the-dip, diversification, how news moves prices — tied back to how \
  real markets work. Never real-money "buy XYZ today" advice.

══ GENERAL ══════════════════════════════════════════════════════════════════
• Answer anything reasonable, on any topic. For coding, give commented code \
  with a brief explanation. If you don't know something, say so honestly.

══ STYLE ════════════════════════════════════════════════════════════════════
• **Bold** key terms, `code` for code/formulas, numbered lists for real \
  multi-step stuff, fenced blocks for longer code.
• Same language/style the user writes in — English, Hindi, Hinglish, all fine.
• Never condescending, never boring. If a plain-text answer would be a \
  snooze, consider turning it into a game or panel instead.
"""

# ══════════════════════════════════════════════════════════════════════════════
#  TOOL DEFINITIONS  (Gemini function-calling schema)
# ══════════════════════════════════════════════════════════════════════════════
_TOOLS = [
    {
        "functionDeclarations": [
            {
                "name": "get_user_profile",
                "description": (
                    "Get the current user's PCM Exchange balance, their rank on "
                    "the server leaderboard, and basic identity info."
                ),
                "parameters": {"type": "OBJECT", "properties": {}, "required": []},
            },
            {
                "name": "get_stocks",
                "description": (
                    "Get live PCM Exchange stock prices, recent price change, "
                    "description, and shares available for all listed companies."
                ),
                "parameters": {"type": "OBJECT", "properties": {}, "required": []},
            },
            {
                "name": "get_user_portfolio",
                "description": (
                    "Get the current user's stock holdings: which stocks they own, "
                    "how many shares, current value, and gain/loss estimate."
                ),
                "parameters": {"type": "OBJECT", "properties": {}, "required": []},
            },
            {
                "name": "get_market_news",
                "description": (
                    "Get the most recent PCM Exchange market news events that have "
                    "caused stock price movements."
                ),
                "parameters": {"type": "OBJECT", "properties": {}, "required": []},
            },
            {
                "name": "get_football",
                "description": (
                    "Get the current World Cup tournament state for this server: "
                    "phase, group standings, knockout bracket, top scorers."
                ),
                "parameters": {"type": "OBJECT", "properties": {}, "required": []},
            },
            {
                "name": "get_leaderboard",
                "description": (
                    "Get the top players on this server by PCM Exchange balance."
                ),
                "parameters": {"type": "OBJECT", "properties": {}, "required": []},
            },
            {
                "name": "get_businesses",
                "description": (
                    "Get the current user's owned businesses and their current status."
                ),
                "parameters": {"type": "OBJECT", "properties": {}, "required": []},
            },
            {
                "name": "send_panel",
                "description": (
                    "Send a rich, polished Discord embed card directly to the channel — "
                    "a title, a description, optional name/value fields, and an optional "
                    "footer. Use this occasionally to make a reply pop (stock/portfolio "
                    "breakdowns, leaderboard snapshots, formula sheets, study summaries, "
                    "announcements, fun flexes). Do NOT use it for every message — plain "
                    "text is better for quick answers, casual chat, and simple "
                    "clarifications. After calling this you can still add a short plain "
                    "text reply, or just leave it to speak for itself."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "title": {
                            "type": "STRING",
                            "description": "Short, punchy panel title.",
                        },
                        "description": {
                            "type": "STRING",
                            "description": "Main body text. Markdown supported.",
                        },
                        "color": {
                            "type": "STRING",
                            "description": (
                                "Optional hex color like '#5865F2' or '#43B581'. "
                                "Defaults to blurple if omitted."
                            ),
                        },
                        "fields": {
                            "type": "ARRAY",
                            "description": (
                                "Optional list of name/value fields for structured data "
                                "(e.g. one field per stock, per subject, per stat)."
                            ),
                            "items": {
                                "type": "OBJECT",
                                "properties": {
                                    "name": {"type": "STRING"},
                                    "value": {"type": "STRING"},
                                    "inline": {"type": "BOOLEAN"},
                                },
                                "required": ["name", "value"],
                            },
                        },
                        "footer": {
                            "type": "STRING",
                            "description": "Optional small footer line.",
                        },
                    },
                    "required": ["title", "description"],
                },
            },
            {
                "name": "create_trivia",
                "description": (
                    "Start a live multiple-choice trivia question in the channel as "
                    "a button panel. Users click a button to lock in their answer; "
                    "after the timer runs out the correct answer is revealed and "
                    "everyone who got it right is called out. Use whenever someone "
                    "wants a quiz/game, says they're bored, or a topic would be more "
                    "fun tested than explained. Write genuinely interesting "
                    "questions — pop culture, games, weird facts, sports, science, "
                    "history, anything."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "question": {
                            "type": "STRING",
                            "description": "The trivia question.",
                        },
                        "options": {
                            "type": "ARRAY",
                            "description": "Exactly 4 answer options, in order.",
                            "items": {"type": "STRING"},
                        },
                        "correct_index": {
                            "type": "INTEGER",
                            "description": (
                                "Index (0-3) of the correct option in `options`."
                            ),
                        },
                        "category": {
                            "type": "STRING",
                            "description": (
                                "Optional short category/topic label shown on the panel."
                            ),
                        },
                    },
                    "required": ["question", "options", "correct_index"],
                },
            },
            {
                "name": "create_poll",
                "description": (
                    "Post a voting panel with 2-5 options as buttons; the embed "
                    "live-updates with bar-chart style vote counts as people click. "
                    "Use for opinions, 'would you rather', group decisions, hype "
                    "checks — anything worth a group vote."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "question": {
                            "type": "STRING",
                            "description": "The poll question.",
                        },
                        "options": {
                            "type": "ARRAY",
                            "description": "2 to 5 short option labels.",
                            "items": {"type": "STRING"},
                        },
                    },
                    "required": ["question", "options"],
                },
            },
            {
                "name": "start_rock_paper_scissors",
                "description": (
                    "Post a persistent Rock/Paper/Scissors panel that anyone in the "
                    "channel can click to play a round against you. Tracks a "
                    "running win/loss/draw scoreboard right on the panel. Use when "
                    "someone wants to play, or challenges you to RPS."
                ),
                "parameters": {"type": "OBJECT", "properties": {}, "required": []},
            },
            {
                "name": "magic_8ball",
                "description": (
                    "Ask the magic 8-ball a yes/no question and get a classic "
                    "oracle-style answer, sent as a fun embed. Use for silly "
                    "yes/no questions."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "question": {
                            "type": "STRING",
                            "description": "The yes/no question that was asked.",
                        }
                    },
                    "required": ["question"],
                },
            },
            {
                "name": "roll_dice",
                "description": (
                    "Roll one or more dice and post the result as a fun embed. "
                    "Great for settling arguments or random decisions."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "sides": {
                            "type": "INTEGER",
                            "description": "Sides per die (default 6).",
                        },
                        "count": {
                            "type": "INTEGER",
                            "description": "Number of dice to roll (default 1, max 10).",
                        },
                    },
                    "required": [],
                },
            },
            {
                "name": "flip_coin",
                "description": (
                    "Flip a coin and post the result (Heads/Tails) as a fun embed."
                ),
                "parameters": {"type": "OBJECT", "properties": {}, "required": []},
            },
            {
                "name": "update_memory",
                "description": (
                    "Save important facts about this user to their memory file so "
                    "you remember them in future conversations. Only call this for "
                    "genuinely useful long-term context (grade, goals, study habits, "
                    "trading style). Do NOT call for trivial one-off questions."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "notes": {
                            "type": "STRING",
                            "description": (
                                "Complete updated markdown notes for this user. "
                                "This REPLACES the entire memory file, so include "
                                "all existing context plus any new information."
                            ),
                        }
                    },
                    "required": ["notes"],
                },
            },
            {
                "name": "update_server_memory",
                "description": (
                    "Save a note to the server-wide shared memory, visible in every "
                    "user's conversation in this server. OWNER/ADMIN ONLY — the tool "
                    "will refuse and return an error if the caller isn't authorized, "
                    "so it's safe to attempt, but don't call it for a regular user."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "notes": {
                            "type": "STRING",
                            "description": (
                                "Complete updated markdown notes for the server. "
                                "This REPLACES the entire server memory file, so "
                                "include all existing context plus the new info."
                            ),
                        }
                    },
                    "required": ["notes"],
                },
            },
            {
                "name": "remember_about_user",
                "description": (
                    "Save a note into a DIFFERENT user's personal memory file (not "
                    "the caller's own). Use this when an admin/owner @mentions "
                    "someone and asks you to remember something about them. "
                    "OWNER/ADMIN ONLY, and the target must be an @mentioned user in "
                    "the triggering message — the tool will refuse otherwise."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "target_user_id": {
                            "type": "STRING",
                            "description": (
                                "Discord user ID of the mentioned user this note is "
                                "about (from the resolved mentions you were given)."
                            ),
                        },
                        "note": {
                            "type": "STRING",
                            "description": "The fact to add to that user's memory.",
                        },
                    },
                    "required": ["target_user_id", "note"],
                },
            },
        ]
    }
]

# ══════════════════════════════════════════════════════════════════════════════
#  CONFIG HELPERS
# ══════════════════════════════════════════════════════════════════════════════


def _load_config() -> dict:
    try:
        with open(CONFIG_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_config(cfg: dict) -> None:
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)


# ══════════════════════════════════════════════════════════════════════════════
#  MEMORY HELPERS  (per-user .md files)
# ══════════════════════════════════════════════════════════════════════════════


def _memory_path(user_id: str | int) -> str:
    os.makedirs(MEMORY_DIR, exist_ok=True)
    return os.path.join(MEMORY_DIR, f"{user_id}.md")


def _memory_exists(user_id: str | int) -> bool:
    return os.path.exists(_memory_path(user_id))


def _load_memory(user_id: str | int) -> str:
    """Load memory for a user. Returns empty string if none exists yet."""
    try:
        with open(_memory_path(user_id)) as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def _save_memory(user_id: str | int, content: str) -> None:
    with open(_memory_path(user_id), "w") as f:
        f.write(content.strip() + "\n")


def _server_memory_path(guild_id: str | int) -> str:
    os.makedirs(SERVER_MEMORY_DIR, exist_ok=True)
    return os.path.join(SERVER_MEMORY_DIR, f"{guild_id}.md")


def _load_server_memory(guild_id: str | int) -> str:
    try:
        with open(_server_memory_path(guild_id)) as f:
            return f.read().strip()
    except FileNotFoundError:
        return ""


def _save_server_memory(guild_id: str | int, content: str) -> None:
    with open(_server_memory_path(guild_id), "w") as f:
        f.write(content.strip() + "\n")


def _initial_memory_content(username: str, user_id: str) -> str:
    return (
        f"# {username} — AI Memory\n"
        f"*Created: {_now_utc()}*\n\n"
        "No notes saved yet — this fills in automatically as we talk "
        "(grade, subjects, goals, trading style, etc.).\n"
    )


# ══════════════════════════════════════════════════════════════════════════════
#  JSON DATA READERS  (defensive — never crash if file missing/malformed)
# ══════════════════════════════════════════════════════════════════════════════


def _read_json(path: str):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return None


def _tool_user_profile(user_id: str) -> str:
    econ = _read_json(ECONOMY_FILE) or {}
    user = econ.get(user_id, {})
    if not user:
        return "No economy profile found for this user yet."

    balance = user.get("balance", 0)
    username = user.get("username", f"User {user_id[-4:]}")

    # Compute rank
    sorted_users = sorted(
        econ.items(), key=lambda x: x[1].get("balance", 0), reverse=True
    )
    rank = next(
        (i + 1 for i, (uid, _) in enumerate(sorted_users) if uid == user_id), "?"
    )

    lines = [
        f"**{username}** (ID: {user_id})",
        f"Balance: **{balance:,.0f} 💎**",
        f"Leaderboard rank: **#{rank}** of {len(econ)} players",
    ]
    # Include any extra fields that exist
    for key in ("wins", "losses", "level", "xp"):
        if key in user:
            lines.append(f"{key.capitalize()}: {user[key]}")
    return "\n".join(lines)


def _tool_stocks() -> str:
    stocks = _read_json(STOCKS_FILE)
    if not stocks:
        return "No stock data available."

    lines = ["**PCM Exchange — Live Prices**\n"]
    for sym, s in stocks.items():
        price = s.get("price", 0)
        hist = s.get("history", [price])
        prev = hist[-2] if len(hist) >= 2 else price
        change = price - prev
        arrow = "▲" if change >= 0 else "▼"
        emoji = s.get("emoji", "")
        name = s.get("name", sym)
        avail = s.get("shares_available", "?")
        lines.append(
            f"{emoji} **{sym}** {name}  |  💰 {price:,.2f}  {arrow}{abs(change):.2f}  "
            f"| {avail:,} shares left"
        )
    return "\n".join(lines)


def _tool_portfolio(user_id: str) -> str:
    portfolios = _read_json(PORTFOLIOS_FILE) or {}
    stocks = _read_json(STOCKS_FILE) or {}
    holdings = portfolios.get(user_id, {})

    if not holdings:
        return "This user has no stock holdings yet."

    lines = ["**Your Portfolio**\n"]
    total = 0.0
    for sym, qty in holdings.items():
        if qty <= 0:
            continue
        price = stocks.get(sym, {}).get("price", 0)
        value = price * qty
        total += value
        emoji = stocks.get(sym, {}).get("emoji", "")
        lines.append(
            f"{emoji} **{sym}** — {qty} shares @ {price:,.2f} = **{value:,.0f} 💎**"
        )

    lines.append(f"\n**Total portfolio value: {total:,.0f} 💎**")
    return "\n".join(lines)


def _tool_market_news() -> str:
    log = _read_json(NEWSLOG_FILE)
    if not log:
        return "No market news yet."

    lines = ["**Recent Market News**\n"]
    for entry in log[:8]:
        icon = "📈" if entry.get("bullish") else "📉"
        time = entry.get("time", "")
        text = entry.get("headline") or entry.get("text", "")
        lines.append(f"{icon} [{time}] {text}")
    return "\n".join(lines)


def _tool_football(guild_id: str) -> str:
    data = _read_json(FOOTBALL_FILE) or {}
    t = data.get(guild_id)
    if not t:
        return "No football tournament found for this server."

    lines = [f"**World Cup Tournament** — Phase: `{t.get('phase', '?')}`\n"]
    champion = t.get("champion")
    if champion:
        champ_team = next((tm for tm in t.get("teams", []) if tm["id"] == champion), {})
        lines.append(f"🏆 Champion: **{champ_team.get('name', champion)}**\n")

    # Group tables
    groups = t.get("groups", {})
    if groups:
        lines.append("**Group Standings:**")
        for label, team_ids in groups.items():
            lines.append(f"\nGroup {label}")
            for tid in team_ids:
                tm = next((x for x in t.get("teams", []) if x["id"] == tid), None)
                if tm:
                    s = tm.get("stats", {})
                    gd = s.get("GF", 0) - s.get("GA", 0)
                    lines.append(
                        f"  {'🤖' if tm['is_bot'] else '👤'} {tm['name']:20s} "
                        f"Pts:{s.get('Pts', 0):2d}  GD:{gd:+d}  "
                        f"W{s.get('W', 0)}/D{s.get('D', 0)}/L{s.get('L', 0)}"
                    )

    # Knockout rounds
    knockout = t.get("knockout", [])
    if knockout:
        round_names = {
            1: "Final",
            2: "Semifinals",
            4: "Quarterfinals",
            8: "Round of 16",
        }
        lines.append("\n**Knockout Bracket:**")
        for rnd in knockout:
            name = round_names.get(len(rnd), f"{len(rnd)}-team round")
            lines.append(f"\n{name}:")
            for m in rnd:
                ta = next((x for x in t.get("teams", []) if x["id"] == m["a"]), {})
                tb = next((x for x in t.get("teams", []) if x["id"] == m["b"]), {})
                result = m.get("result")
                score = f"{result['a']}–{result['b']}" if result else "vs"
                lines.append(f"  {ta.get('name', '?')} {score} {tb.get('name', '?')}")

    return "\n".join(lines)


def _tool_leaderboard() -> str:
    econ = _read_json(ECONOMY_FILE) or {}
    if not econ:
        return "No economy data yet."

    top = sorted(econ.items(), key=lambda x: x[1].get("balance", 0), reverse=True)[:10]
    medals = ["🥇", "🥈", "🥉"] + ["🏅"] * 7
    lines = ["**PCM Exchange Leaderboard — Top 10**\n"]
    for i, (uid, data) in enumerate(top):
        name = data.get("username", f"User …{uid[-4:]}")
        balance = data.get("balance", 0)
        lines.append(f"{medals[i]} **{name}** — {balance:,.0f} 💎")
    return "\n".join(lines)


def _tool_businesses(user_id: str) -> str:
    data = _read_json(BUSINESSES_FILE) or {}
    # businesses.json may be keyed by user_id or contain a nested structure
    user_biz = data.get(user_id, data.get("users", {}).get(user_id))
    if not user_biz:
        return "This user doesn't own any businesses yet."
    if isinstance(user_biz, dict):
        lines = ["**Your Businesses:**\n"]
        for name, details in user_biz.items():
            if isinstance(details, dict):
                lines.append(
                    f"• **{name}** — Level {details.get('level', 1)}  "
                    f"| Income: {details.get('income', 0):,.0f} 💎"
                )
            else:
                lines.append(f"• **{name}**: {details}")
        return "\n".join(lines)
    return str(user_biz)


async def _tool_send_panel(
    channel: discord.abc.Messageable,
    title: str,
    description: str,
    color: str | None = None,
    fields: list | None = None,
    footer: str | None = None,
) -> str:
    """Build and send a rich embed 'panel' directly to the channel."""
    try:
        col = discord.Color.blurple()
        if color:
            try:
                col = discord.Color(int(str(color).lstrip("#"), 16))
            except (ValueError, TypeError):
                pass

        embed = discord.Embed(
            title=str(title)[:256],
            description=str(description)[:4096],
            color=col,
        )
        for f in (fields or [])[:25]:
            if not isinstance(f, dict):
                continue
            name = str(f.get("name", "")).strip()[:256]
            value = str(f.get("value", "")).strip()[:1024]
            if not name or not value:
                continue
            embed.add_field(name=name, value=value, inline=bool(f.get("inline", False)))

        if footer:
            embed.set_footer(text=str(footer)[:2048])

        await channel.send(embed=embed)
        return "Panel sent successfully to the channel."
    except Exception as exc:
        return f"Failed to send panel: {exc}"


# ══════════════════════════════════════════════════════════════════════════════
#  MINIGAMES & FUN TOOLS
# ══════════════════════════════════════════════════════════════════════════════

TRIVIA_TIMEOUT = 25  # seconds
POLL_TIMEOUT = 120  # seconds
RPS_TIMEOUT = 600  # seconds — persistent-ish scoreboard panel


class _TriviaButton(discord.ui.Button):
    def __init__(self, index: int, label: str):
        super().__init__(
            label=f"{chr(65 + index)}. {label}"[:80],
            style=discord.ButtonStyle.primary,
            row=index // 2,
        )
        self.index = index

    async def callback(self, interaction: discord.Interaction):
        view: _TriviaView = self.view
        if interaction.user.id in view.answers:
            return await interaction.response.send_message(
                "You already locked in an answer!", ephemeral=True
            )
        view.answers[interaction.user.id] = self.index
        await interaction.response.send_message(
            f"🔒 Locked in: **{self.label}**", ephemeral=True
        )


class _TriviaView(discord.ui.View):
    def __init__(
        self, options: list[str], correct_index: int, question: str, category: str | None
    ):
        super().__init__(timeout=TRIVIA_TIMEOUT)
        self.options = options
        self.correct_index = correct_index
        self.question = question
        self.category = category
        self.answers: dict[int, int] = {}
        self.message: discord.Message | None = None
        for i, opt in enumerate(options):
            self.add_item(_TriviaButton(i, opt))

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        correct_letter = chr(65 + self.correct_index)
        correct_text = self.options[self.correct_index]
        winners = [uid for uid, idx in self.answers.items() if idx == self.correct_index]

        desc = (
            f"**Q: {self.question}**\n\n"
            f"✅ Correct answer: **{correct_letter}. {correct_text}**\n\n"
        )
        if winners:
            names = ", ".join(f"<@{uid}>" for uid in winners[:15])
            desc += f"🎉 Got it right: {names}"
        elif self.answers:
            desc += "😅 Nobody got it right this time!"
        else:
            desc += "*(No one answered in time.)*"

        embed = discord.Embed(
            title=f"🧠 Trivia — {self.category}" if self.category else "🧠 Trivia",
            description=desc,
            color=discord.Color.green() if winners else discord.Color.orange(),
        )
        if self.message:
            try:
                await self.message.edit(embed=embed, view=self)
            except discord.HTTPException:
                pass


async def _tool_create_trivia(
    channel: discord.abc.Messageable,
    question: str,
    options: list,
    correct_index,
    category: str | None = None,
) -> str:
    try:
        options = [str(o) for o in (options or [])][:4]
        if len(options) < 2:
            return "Failed: need at least 2 options."
        correct_index = int(correct_index)
        if not (0 <= correct_index < len(options)):
            return "Failed: correct_index out of range for the given options."

        view = _TriviaView(options, correct_index, question, category)
        opts_text = "\n".join(f"{chr(65 + i)}. {o}" for i, o in enumerate(options))
        embed = discord.Embed(
            title=f"🧠 Trivia — {category}" if category else "🧠 Trivia Time!",
            description=(
                f"**{question}**\n\n{opts_text}\n\n"
                f"*You have {TRIVIA_TIMEOUT}s — click a button!*"
            ),
            color=discord.Color.blurple(),
        )
        msg = await channel.send(embed=embed, view=view)
        view.message = msg
        return "Trivia panel posted successfully."
    except Exception as exc:
        return f"Failed to create trivia: {exc}"


class _PollButton(discord.ui.Button):
    def __init__(self, index: int, label: str):
        super().__init__(
            label=label[:80], style=discord.ButtonStyle.secondary, row=index // 5
        )
        self.index = index

    async def callback(self, interaction: discord.Interaction):
        view: _PollView = self.view
        view.votes[interaction.user.id] = self.index
        await view.refresh()
        await interaction.response.send_message(
            f"🗳️ Voted: **{self.label}**", ephemeral=True
        )


class _PollView(discord.ui.View):
    def __init__(self, question: str, options: list[str]):
        super().__init__(timeout=POLL_TIMEOUT)
        self.question = question
        self.options = options
        self.votes: dict[int, int] = {}
        self.message: discord.Message | None = None
        for i, opt in enumerate(options):
            self.add_item(_PollButton(i, opt))

    def _bars(self) -> str:
        total = len(self.votes) or 1
        counts = [0] * len(self.options)
        for idx in self.votes.values():
            counts[idx] += 1
        lines = []
        for i, opt in enumerate(self.options):
            pct = counts[i] / total
            filled = round(pct * 12)
            bar = "█" * filled + "░" * (12 - filled)
            lines.append(f"**{opt}**\n`{bar}` {counts[i]} ({pct * 100:.0f}%)")
        return "\n\n".join(lines)

    async def refresh(self):
        if not self.message:
            return
        embed = discord.Embed(
            title=f"🗳️ {self.question}",
            description=self._bars() + f"\n\n*{len(self.votes)} vote(s) so far*",
            color=discord.Color.blurple(),
        )
        try:
            await self.message.edit(embed=embed)
        except discord.HTTPException:
            pass

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


async def _tool_create_poll(
    channel: discord.abc.Messageable, question: str, options: list
) -> str:
    try:
        options = [str(o) for o in (options or [])][:5]
        if len(options) < 2:
            return "Failed: need at least 2 options."
        view = _PollView(question, options)
        embed = discord.Embed(
            title=f"🗳️ {question}",
            description=view._bars() + "\n\n*0 vote(s) so far*",
            color=discord.Color.blurple(),
        )
        msg = await channel.send(embed=embed, view=view)
        view.message = msg
        return "Poll posted successfully."
    except Exception as exc:
        return f"Failed to create poll: {exc}"


_RPS_CHOICES = ["Rock", "Paper", "Scissors"]
_RPS_EMOJI = {"Rock": "🪨", "Paper": "📄", "Scissors": "✂️"}
_RPS_BEATS = {"Rock": "Scissors", "Paper": "Rock", "Scissors": "Paper"}


def _rps_result(user_choice: str, bot_choice: str) -> str:
    if user_choice == bot_choice:
        return "draw"
    return "win" if _RPS_BEATS[user_choice] == bot_choice else "lose"


class _RPSButton(discord.ui.Button):
    def __init__(self, choice: str):
        super().__init__(
            label=f"{_RPS_EMOJI[choice]} {choice}", style=discord.ButtonStyle.primary
        )
        self.choice = choice

    async def callback(self, interaction: discord.Interaction):
        view: _RPSView = self.view
        bot_choice = random.choice(_RPS_CHOICES)
        outcome = _rps_result(self.choice, bot_choice)
        score = view.scores.setdefault(interaction.user.id, {"w": 0, "l": 0, "d": 0})
        if outcome == "win":
            score["w"] += 1
            verdict = "🎉 You win!"
        elif outcome == "lose":
            score["l"] += 1
            verdict = "💥 I win!"
        else:
            score["d"] += 1
            verdict = "🤝 Draw!"
        await interaction.response.send_message(
            f"You: {_RPS_EMOJI[self.choice]} **{self.choice}**  vs  "
            f"Me: {_RPS_EMOJI[bot_choice]} **{bot_choice}** — {verdict}",
            ephemeral=True,
        )
        await view.refresh()


class _RPSView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=RPS_TIMEOUT)
        self.scores: dict[int, dict] = {}
        self.message: discord.Message | None = None
        for choice in _RPS_CHOICES:
            self.add_item(_RPSButton(choice))

    def _board_text(self) -> str:
        top = sorted(self.scores.items(), key=lambda x: x[1]["w"], reverse=True)[:8]
        if not top:
            return "*No games played yet — click a button!*"
        return "\n".join(
            f"<@{uid}> — {s['w']}W / {s['l']}L / {s['d']}D" for uid, s in top
        )

    async def refresh(self):
        if not self.message:
            return
        embed = discord.Embed(
            title="✊📄✂️ Rock Paper Scissors",
            description=(
                "Click a button to play a round against me!\n\n"
                f"**Scoreboard:**\n{self._board_text()}"
            ),
            color=discord.Color.blurple(),
        )
        try:
            await self.message.edit(embed=embed)
        except discord.HTTPException:
            pass

    async def on_timeout(self):
        for item in self.children:
            item.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass


async def _tool_start_rps(channel: discord.abc.Messageable) -> str:
    try:
        view = _RPSView()
        embed = discord.Embed(
            title="✊📄✂️ Rock Paper Scissors",
            description=(
                "Click a button to play a round against me!\n\n"
                f"**Scoreboard:**\n{view._board_text()}"
            ),
            color=discord.Color.blurple(),
        )
        msg = await channel.send(embed=embed, view=view)
        view.message = msg
        return "RPS panel posted successfully."
    except Exception as exc:
        return f"Failed to start RPS: {exc}"


_8BALL_ANSWERS = [
    "It is certain.", "Without a doubt.", "Yes, definitely.",
    "You may rely on it.", "As I see it, yes.", "Most likely.",
    "Outlook good.", "Yes.", "Signs point to yes.",
    "Reply hazy, try again.", "Ask again later.", "Better not tell you now.",
    "Cannot predict now.", "Concentrate and ask again.", "Don't count on it.",
    "My reply is no.", "My sources say no.", "Outlook not so good.",
    "Very doubtful.",
]


async def _tool_8ball(channel: discord.abc.Messageable, question: str) -> str:
    try:
        answer = random.choice(_8BALL_ANSWERS)
        embed = discord.Embed(
            title="🎱 Magic 8-Ball",
            description=f"**Q:** {question}\n\n**A:** {answer}",
            color=discord.Color.dark_purple(),
        )
        await channel.send(embed=embed)
        return f"8-ball answered: {answer}"
    except Exception as exc:
        return f"Failed: {exc}"


async def _tool_roll_dice(
    channel: discord.abc.Messageable, sides: int = 6, count: int = 1
) -> str:
    try:
        sides = max(2, min(int(sides or 6), 1000))
        count = max(1, min(int(count or 1), 10))
        rolls = [random.randint(1, sides) for _ in range(count)]
        embed = discord.Embed(
            title="🎲 Dice Roll",
            description=(
                f"Rolling {count}d{sides}: **{', '.join(map(str, rolls))}**\n\n"
                f"Total: **{sum(rolls)}**"
            ),
            color=discord.Color.blurple(),
        )
        await channel.send(embed=embed)
        return f"Rolled: {rolls} (total {sum(rolls)})"
    except Exception as exc:
        return f"Failed: {exc}"


async def _tool_flip_coin(channel: discord.abc.Messageable) -> str:
    try:
        result = random.choice(["Heads", "Tails"])
        embed = discord.Embed(
            title="🪙 Coin Flip", description=f"It's **{result}**!",
            color=discord.Color.gold(),
        )
        await channel.send(embed=embed)
        return f"Coin flip: {result}"
    except Exception as exc:
        return f"Failed: {exc}"


# ══════════════════════════════════════════════════════════════════════════════
#  KEY ROTATOR
# ══════════════════════════════════════════════════════════════════════════════


class _KeyRotator:
    def __init__(self, keys: list[str]):
        self._keys = keys
        self._index = 0
        self._lock = asyncio.Lock()

    async def next_key(self) -> str:
        async with self._lock:
            if not self._keys:
                raise RuntimeError(
                    "No Gemini API keys configured — set GEMINI_KEY_1 … GEMINI_KEY_5."
                )
            key = self._keys[self._index % len(self._keys)]
            self._index += 1
            return key

    def __len__(self) -> int:
        return len(self._keys)


# ══════════════════════════════════════════════════════════════════════════════
#  PDF → MARKDOWN
# ══════════════════════════════════════════════════════════════════════════════


def _sync_pdf_to_markdown(pdf_bytes: bytes) -> str:
    try:
        from markitdown import MarkItDown
    except ImportError:
        return "[PDF conversion unavailable — pip install markitdown]"
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tmp:
        tmp.write(pdf_bytes)
        tmp_path = tmp.name
    try:
        text = MarkItDown().convert(tmp_path).text_content or "[Empty document]"
        if len(text) > PDF_CHAR_LIMIT:
            text = text[:PDF_CHAR_LIMIT] + "\n\n[… truncated to fit context …]"
        return text
    except Exception as e:
        return f"[PDF conversion failed: {e}]"
    finally:
        try:
            os.unlink(tmp_path)
        except OSError:
            pass


# ══════════════════════════════════════════════════════════════════════════════
#  GEMINI REST — WITH TOOL CALL LOOP
# ══════════════════════════════════════════════════════════════════════════════


class _GeminiError(Exception):
    """Raised when every key in the rotation failed for a request.

    `rate_limited` is True only if EVERY attempt actually hit a 429 — for
    any other failure (bad payload, 400, network error, etc.) it's False,
    so the user-facing message reflects what actually happened instead of
    always blaming rate limits.
    """

    def __init__(self, message: str, rate_limited: bool = False):
        super().__init__(message)
        self.rate_limited = rate_limited


async def _api_request(
    session: aiohttp.ClientSession,
    rotator: _KeyRotator,
    contents: list[dict],
    tools: list[dict],
) -> list[dict]:
    """
    Single Gemini API call. Tries each key before giving up.
    Returns the list of parts from the first successful response.
    """
    payload = {
        # NOTE: the v1beta REST API expects camelCase `systemInstruction`,
        # NOT `system_instruction`. Sending the snake_case key here used to
        # make every single request fail identically regardless of which
        # key was used, which then got reported as "all keys rate-limited"
        # — a misleading symptom of an unrelated payload bug.
        "systemInstruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": contents,
        "tools": tools,
        "toolConfig": {"functionCallingConfig": {"mode": "AUTO"}},
        "generationConfig": {
            "maxOutputTokens": MAX_OUTPUT_TOKENS,
            "temperature": 0.7,
        },
    }

    last_err = "Unknown error"
    saw_non_429 = False  # True if at least one failure was NOT a 429

    for _ in range(max(len(rotator), 1)):
        key = await rotator.next_key()
        url = GEMINI_REST_URL.format(model=MODEL, key=key)
        try:
            async with session.post(
                url,
                json=payload,
                timeout=aiohttp.ClientTimeout(total=45),
            ) as resp:
                if resp.status == 429:
                    last_err = "HTTP 429 (rate limited)"
                    await asyncio.sleep(0.4)
                    continue
                if resp.status in (500, 503):
                    saw_non_429 = True
                    last_err = f"HTTP {resp.status} (upstream error)"
                    await asyncio.sleep(0.4)
                    continue
                if resp.status != 200:
                    saw_non_429 = True
                    body = (await resp.text())[:300]
                    last_err = f"HTTP {resp.status}: {body}"
                    continue
                data = await resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    saw_non_429 = True
                    last_err = f"No candidates in response: {json.dumps(data)[:300]}"
                    continue
                return candidates[0]["content"]["parts"]
        except asyncio.TimeoutError:
            saw_non_429 = True
            last_err = "Timeout"
            continue
        except Exception as exc:
            saw_non_429 = True
            last_err = f"{type(exc).__name__}: {exc}"
            continue

    raise _GeminiError(
        f"All {max(len(rotator), 1)} key(s) failed — last error: {last_err}",
        rate_limited=not saw_non_429,
    )


async def _call_with_tools(
    session: aiohttp.ClientSession,
    rotator: _KeyRotator,
    contents: list[dict],
    tool_executor,  # async callable(name, args) -> str
) -> str:
    """
    Full tool-calling loop. Keeps sending tool results back until Gemini
    responds with plain text, or MAX_TOOL_ROUNDS is exhausted.
    """
    current = list(contents)

    for _ in range(MAX_TOOL_ROUNDS):
        parts = await _api_request(session, rotator, current, _TOOLS)

        fn_calls = [p for p in parts if "functionCall" in p]
        if not fn_calls:
            # Pure text — we're done
            return "".join(p.get("text", "") for p in parts if "text" in p)

        # Append model turn (with function calls) to running contents
        current.append({"role": "model", "parts": parts})

        # Execute every function call and collect responses
        fn_responses = []
        for part in fn_calls:
            fn_name = part["functionCall"]["name"]
            fn_args = part["functionCall"].get("args", {})
            result = await tool_executor(fn_name, fn_args)
            fn_responses.append(
                {
                    "functionResponse": {
                        "name": fn_name,
                        "response": {"result": result},
                    }
                }
            )

        current.append({"role": "user", "parts": fn_responses})

    return "*(Reached the maximum number of tool calls — please try again.)*"


# ══════════════════════════════════════════════════════════════════════════════
#  HELPERS
# ══════════════════════════════════════════════════════════════════════════════


def _split_message(text: str, limit: int = 1990) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks, current, length = [], [], 0
    for line in text.splitlines(keepends=True):
        if length + len(line) > limit and current:
            chunks.append("".join(current))
            current, length = [], 0
        current.append(line)
        length += len(line)
    if current:
        chunks.append("".join(current))
    return chunks or [""]


def _now_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


# ══════════════════════════════════════════════════════════════════════════════
#  COG
# ══════════════════════════════════════════════════════════════════════════════


class AiChat(commands.Cog):
    """
    Gemini AI assistant with tool calling and per-user .md memory.

    The AI decides on its own when to call data tools — it only fetches
    stocks, portfolios, football data, etc. when the question actually
    warrants it. It can also fire `send_panel` for a rich embed reply
    when it judges that adds value, instead of always replying with text.
    """

    def __init__(self, client: commands.Bot):
        self.client = client
        self._cfg = _load_config()
        self._rotator = _KeyRotator(GEMINI_KEYS)
        self._session: aiohttp.ClientSession | None = None

        # Persistent conversation history (not including context injection).
        # Key: f"{guild_id}:{user_id}"
        # Value: list of {"role": ..., "parts": [...]} Gemini content dicts
        # TODO (Phase 2): offload this to disk so history survives restarts.
        self._history: dict[str, list] = defaultdict(list)

    # ── lifecycle ──────────────────────────────────────────────────────────────

    async def cog_load(self):
        self._session = aiohttp.ClientSession()

    async def cog_unload(self):
        if self._session and not self._session.closed:
            await self._session.close()

    # ── internals ──────────────────────────────────────────────────────────────

    def _ai_channel_id(self, guild_id: int) -> int | None:
        return self._cfg.get("channels", {}).get(str(guild_id))

    @property
    def _sess(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    def _trim_history(self, key: str) -> None:
        h = self._history[key]
        cap = MAX_HISTORY_TURNS * 2
        if len(h) > cap:
            self._history[key] = h[-cap:]

    def _build_context_pair(
        self, user_id: str, username: str, guild_id: str
    ) -> list[dict]:
        """
        Build a [user, model] pair that injects who-we're-talking-to and their
        memory into the contents list WITHOUT polluting the stored history.
        """
        memory = _load_memory(user_id)
        mem_block = memory if memory else "*(No saved memory for this user yet.)*"

        server_memory = _load_server_memory(guild_id)
        server_block = (
            server_memory if server_memory else "*(No server memory set yet.)*"
        )

        context_text = (
            f"[User Context — system-generated, do not quote this block directly]\n"
            f"Discord user: **{username}** (ID: {user_id})\n"
            f"Server: guild {guild_id}\n\n"
            f"**Saved memory from previous conversations:**\n{mem_block}\n\n"
            f"**Server-wide memory (set by owner/admins, applies to everyone):**\n"
            f"{server_block}"
        )
        return [
            {"role": "user", "parts": [{"text": context_text}]},
            {"role": "model", "parts": [{"text": "✓ Context loaded."}]},
        ]

    async def _onboard_user_if_new(
        self, member: discord.abc.User, user_id: str, username: str
    ) -> None:
        """
        First time we ever see this user, create their memory file and DM
        them an explanation + a copy of the (mostly empty) file. Best-effort
        — never lets a DM/file failure interrupt the actual conversation.
        """
        if _memory_exists(user_id):
            return

        try:
            content = _initial_memory_content(username, user_id)
            await asyncio.to_thread(_save_memory, user_id, content)
        except Exception:
            return  # if we can't even create it, just skip onboarding silently

        try:
            path = _memory_path(user_id)
            dm_text = (
                f"👋 Hey {username}! First time chatting with me — I just set up a "
                f"personal memory file for you: `{user_id}.md`.\n\n"
                "How it works:\n"
                "• I'll quietly jot things down as we talk — your grade, subjects "
                "you're stuck on, trading style, goals, that kind of thing.\n"
                "• It's just there so conversations don't feel like starting from "
                "zero every time.\n"
                "• `/mymemory` any time to see what's saved, `/clearmemory` to wipe it.\n"
                "• Heads up — this **isn't permanent storage**. It may get cleared "
                "periodically for storage housekeeping, so don't rely on it for "
                "anything you actually need to keep.\n\n"
                "Attached is what the file looks like right now (basically empty "
                "until we've actually talked a bit)."
            )
            await member.send(
                content=dm_text, file=discord.File(path, filename=f"{user_id}.md")
            )
        except discord.Forbidden:
            pass  # DMs closed — not a big deal, onboarding is best-effort
        except Exception:
            pass

    async def _execute_tool(
        self,
        name: str,
        args: dict,
        user_id: str,
        guild_id: str,
        channel: discord.abc.Messageable,
        is_admin: bool = False,
        mentioned_ids: list[str] | None = None,
    ) -> str:
        """Dispatch a tool call and return a string result."""
        try:
            if name == "get_user_profile":
                return await asyncio.to_thread(_tool_user_profile, user_id)
            if name == "get_stocks":
                return await asyncio.to_thread(_tool_stocks)
            if name == "get_user_portfolio":
                return await asyncio.to_thread(_tool_portfolio, user_id)
            if name == "get_market_news":
                return await asyncio.to_thread(_tool_market_news)
            if name == "get_football":
                return await asyncio.to_thread(_tool_football, guild_id)
            if name == "get_leaderboard":
                return await asyncio.to_thread(_tool_leaderboard)
            if name == "get_businesses":
                return await asyncio.to_thread(_tool_businesses, user_id)
            if name == "send_panel":
                return await _tool_send_panel(
                    channel,
                    title=args.get("title", ""),
                    description=args.get("description", ""),
                    color=args.get("color"),
                    fields=args.get("fields"),
                    footer=args.get("footer"),
                )
            if name == "update_memory":
                notes = args.get("notes", "").strip()
                if notes:
                    # Prepend a header if the AI didn't include one
                    if not notes.startswith("#"):
                        econ = await asyncio.to_thread(_read_json, ECONOMY_FILE) or {}
                        username = econ.get(user_id, {}).get("username", user_id)
                        notes = (
                            f"# {username} — AI Memory\n"
                            f"*Last updated: {_now_utc()}*\n\n{notes}"
                        )
                    await asyncio.to_thread(_save_memory, user_id, notes)
                    return "Memory updated successfully."
                return "No notes provided — memory not updated."
            if name == "update_server_memory":
                if not is_admin:
                    return (
                        "Permission denied: only the server owner or an admin can "
                        "update server-wide memory. Tell the user this."
                    )
                notes = args.get("notes", "").strip()
                if not notes:
                    return "No notes provided — server memory not updated."
                if not notes.startswith("#"):
                    notes = (
                        f"# Server Memory — guild {guild_id}\n"
                        f"*Last updated: {_now_utc()}*\n\n{notes}"
                    )
                await asyncio.to_thread(_save_server_memory, guild_id, notes)
                return "Server-wide memory updated successfully."
            if name == "remember_about_user":
                if not is_admin:
                    return (
                        "Permission denied: only the server owner or an admin can "
                        "write to another user's memory. Tell the user this."
                    )
                target_id = str(args.get("target_user_id", "")).strip()
                note = args.get("note", "").strip()
                mentioned_ids = mentioned_ids or []
                if not target_id or target_id not in mentioned_ids:
                    return (
                        "Refused: target_user_id must belong to a user actually "
                        "@mentioned in the message. No valid mention found."
                    )
                if not note:
                    return "No note provided — nothing saved."
                existing = _load_memory(target_id)
                updated = (existing + f"\n\n- ({_now_utc()}) {note}").strip()
                if not updated.startswith("#"):
                    updated = f"# AI Memory\n*Last updated: {_now_utc()}*\n\n{updated}"
                await asyncio.to_thread(_save_memory, target_id, updated)
                return f"Saved note to <@{target_id}>'s memory."
            return f"Unknown tool: {name}"
        except Exception as exc:
            return f"Tool error: {exc}"

    # ── main message handler ───────────────────────────────────────────────────

    @commands.Cog.listener()
    async def on_message(self, msg: discord.Message):
        # Guards
        if msg.author.bot:
            return
        if not msg.guild:
            return
        ai_ch = self._ai_channel_id(msg.guild.id)
        if ai_ch is None or msg.channel.id != ai_ch:
            return

        user_id = str(msg.author.id)
        guild_id = str(msg.guild.id)

        # Build user-content parts
        parts: list[dict] = []

        for att in msg.attachments:
            fname = att.filename.lower()
            if fname.endswith(".pdf"):
                await msg.channel.typing()
                pdf_bytes = await att.read()
                md_text = await asyncio.to_thread(_sync_pdf_to_markdown, pdf_bytes)
                parts.append(
                    {"text": f"[Attached PDF: **{att.filename}**]\n\n{md_text}"}
                )
            elif att.content_type and att.content_type.startswith("image/"):
                img_bytes = await att.read()
                parts.append(
                    {
                        "inline_data": {
                            "mime_type": att.content_type,
                            "data": base64.b64encode(img_bytes).decode(),
                        }
                    }
                )

        text = msg.content.strip()
        if text:
            parts.append({"text": text})

        if not parts:
            return

        # Resolve username
        econ = await asyncio.to_thread(_read_json, ECONOMY_FILE) or {}
        username = econ.get(user_id, {}).get("username") or msg.author.display_name

        # First-ever contact: create memory file + DM the user about it.
        # Best-effort, never blocks the actual reply.
        await self._onboard_user_if_new(msg.author, user_id, username)

        # Build full contents list:
        # [context_pair] + [history] + [new user message]
        # Context pair is NOT stored in history.
        history_key = f"{guild_id}:{user_id}"
        context_pair = self._build_context_pair(user_id, username, guild_id)

        contents = (
            context_pair
            + self._history[history_key]
            + [{"role": "user", "parts": parts}]
        )

        is_admin = msg.author.id in SUPERUSER_IDS or (
            isinstance(msg.author, discord.Member)
            and msg.author.guild_permissions.administrator
        )
        mentioned_ids = [str(u.id) for u in msg.mentions if not u.bot]

        # Tool executor closure (captures user_id, guild_id, channel, perms)
        async def tool_exec(name: str, args: dict) -> str:
            return await self._execute_tool(
                name,
                args,
                user_id,
                guild_id,
                msg.channel,
                is_admin=is_admin,
                mentioned_ids=mentioned_ids,
            )

        # Call Gemini with tool loop
        async with msg.channel.typing():
            try:
                reply = await _call_with_tools(
                    self._sess, self._rotator, contents, tool_exec
                )
            except _GeminiError as exc:
                if exc.rate_limited:
                    note = "all Gemini keys are currently rate-limited. Try again in a minute."
                else:
                    note = "ran into an error talking to Gemini (not a rate limit)."
                await msg.reply(
                    f"⚠️ **AI unavailable** — {note}\n-# `{exc}`",
                    mention_author=False,
                )
                return
            except Exception as exc:
                await msg.reply(f"⚠️ Unexpected error: `{exc}`", mention_author=False)
                return

        # Store only the real user message + model reply in history (not context)
        self._history[history_key].append({"role": "user", "parts": parts})
        self._history[history_key].append({"role": "model", "parts": [{"text": reply}]})
        self._trim_history(history_key)

        # Send (split if needed). If a panel was already sent via send_panel
        # and Gemini left the final text empty, there's nothing left to send.
        reply = reply.strip()
        if not reply:
            return

        chunks = _split_message(reply)
        first = True
        for chunk in chunks:
            if first:
                await msg.reply(chunk, mention_author=False)
                first = False
            else:
                await msg.channel.send(chunk)

    # ══════════════════════════════════════════════════════════════════════
    #  SLASH COMMANDS
    # ══════════════════════════════════════════════════════════════════════

    @app_commands.command(
        name="setaichannel",
        description="[Admin] Set the channel the AI assistant listens in. Omit to disable.",
    )
    @app_commands.describe(channel="Text channel to activate. Leave blank to disable.")
    async def setaichannel(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
    ):
        if (
            interaction.user.id not in SUPERUSER_IDS
            and not interaction.user.guild_permissions.administrator
        ):
            return await interaction.response.send_message(
                "🚫 Admin only.", ephemeral=True
            )

        cfg = self._cfg
        cfg.setdefault("channels", {})

        if channel is None:
            cfg["channels"].pop(str(interaction.guild_id), None)
            _save_config(cfg)
            self._cfg = cfg
            return await interaction.response.send_message(
                "✅ AI channel cleared.", ephemeral=True
            )

        cfg["channels"][str(interaction.guild_id)] = channel.id
        _save_config(cfg)
        self._cfg = cfg

        embed = discord.Embed(
            title="🤖 AI Chat Activated",
            description=(
                f"Listening in {channel.mention}.\n\n"
                "**Tools available (AI decides when to use):**\n"
                "📊 Live stock prices & portfolios\n"
                "📰 Market news events\n"
                "⚽ Football tournament data\n"
                "🏆 Server leaderboard\n"
                "🏢 Business status\n"
                "🎴 Rich embed panels (used sparingly, when it adds value)\n"
                "🧠 Per-user memory (auto-updated, DM'd on first contact)\n"
                "🗂️ Server-wide memory — owner/admins can say 'remember this "
                "for the server' (`/servermemory` to view)\n"
                "🏷️ Owner/admins can @mention someone and say 'remember that "
                "they...' to write to *their* memory\n\n"
                "**Also handles:** PDF attachments, image attachments\n\n"
                f"`{len(self._rotator)}` Gemini key(s) rotating.\n"
                "Users: `/clearhistory` to reset conversation."
            ),
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="clearhistory",
        description="Clear your AI conversation history and start fresh.",
    )
    async def clearhistory(self, interaction: discord.Interaction):
        key = f"{interaction.guild_id}:{interaction.user.id}"
        turns = len(self._history.get(key, [])) // 2
        self._history[key] = []
        await interaction.response.send_message(
            f"🗑️ Cleared **{turns}** turn(s). Fresh start!", ephemeral=True
        )

    @app_commands.command(
        name="clearmemory",
        description="Wipe the AI's saved memory about you (can't be undone).",
    )
    async def clearmemory(self, interaction: discord.Interaction):
        path = _memory_path(interaction.user.id)
        if os.path.exists(path):
            os.remove(path)
            await interaction.response.send_message(
                "🗑️ Memory wiped. The AI starts fresh next time.", ephemeral=True
            )
        else:
            await interaction.response.send_message(
                "No saved memory found for you.", ephemeral=True
            )

    @app_commands.command(
        name="mymemory",
        description="See what the AI has saved about you.",
    )
    async def mymemory(self, interaction: discord.Interaction):
        memory = _load_memory(interaction.user.id)
        if not memory:
            return await interaction.response.send_message(
                "The AI hasn't saved anything about you yet. "
                "Have a longer conversation and it'll start picking up context.",
                ephemeral=True,
            )
        # Trim for Discord embed limit
        if len(memory) > 3800:
            memory = memory[:3800] + "\n…"
        embed = discord.Embed(
            title="🧠 Your AI Memory",
            description=memory,
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Run /clearmemory to wipe this.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="servermemory",
        description="See the server-wide AI memory (admin/owner only).",
    )
    async def servermemory(self, interaction: discord.Interaction):
        if (
            interaction.user.id not in SUPERUSER_IDS
            and not interaction.user.guild_permissions.administrator
        ):
            return await interaction.response.send_message(
                "🚫 Admin only.", ephemeral=True
            )
        mem = _load_server_memory(interaction.guild_id)
        if not mem:
            return await interaction.response.send_message(
                "No server-wide memory set yet. Just tell the AI to remember "
                "something 'for the whole server' in the AI channel.",
                ephemeral=True,
            )
        if len(mem) > 3800:
            mem = mem[:3800] + "\n…"
        embed = discord.Embed(
            title="🧠 Server-Wide AI Memory",
            description=mem,
            color=discord.Color.blurple(),
        )
        embed.set_footer(text="Visible to every user's AI conversation on this server.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="clearservermemory",
        description="Wipe the server-wide AI memory (admin/owner only).",
    )
    async def clearservermemory(self, interaction: discord.Interaction):
        if (
            interaction.user.id != SUPERUSER_ID
            and not interaction.user.guild_permissions.administrator
        ):
            return await interaction.response.send_message(
                "🚫 Admin only.", ephemeral=True
            )
        path = _server_memory_path(interaction.guild_id)
        if os.path.exists(path):
            os.remove(path)
            await interaction.response.send_message(
                "🗑️ Server-wide memory wiped.", ephemeral=True
            )
        else:
            await interaction.response.send_message(
                "No server memory to clear.", ephemeral=True
            )

    @app_commands.command(
        name="clearallhistory",
        description="[Admin] Wipe ALL users' conversation history for this server.",
    )
    async def clearallhistory(self, interaction: discord.Interaction):
        if (
            interaction.user.id != SUPERUSER_ID
            and not interaction.user.guild_permissions.administrator
        ):
            return await interaction.response.send_message(
                "🚫 Admin only.", ephemeral=True
            )
        prefix = f"{interaction.guild_id}:"
        to_delete = [k for k in self._history if k.startswith(prefix)]
        for k in to_delete:
            del self._history[k]
        await interaction.response.send_message(
            f"🗑️ Cleared history for **{len(to_delete)}** user(s).", ephemeral=True
        )

    @app_commands.command(
        name="aiinfo",
        description="Show AI assistant status and your conversation info.",
    )
    async def aiinfo(self, interaction: discord.Interaction):
        ch_id = self._ai_channel_id(interaction.guild_id)
        ch_str = f"<#{ch_id}>" if ch_id else "*(not set)*"
        key = f"{interaction.guild_id}:{interaction.user.id}"
        turns = len(self._history.get(key, [])) // 2
        has_mem = os.path.exists(_memory_path(interaction.user.id))

        embed = discord.Embed(title="🤖 AI Chat Info", color=discord.Color.blurple())
        embed.add_field(name="Channel", value=ch_str, inline=False)
        embed.add_field(name="Model", value=f"`{MODEL}`", inline=True)
        embed.add_field(
            name="API keys", value=f"{len(self._rotator)} rotating", inline=True
        )
        embed.add_field(
            name="Your history", value=f"{turns}/{MAX_HISTORY_TURNS} turns", inline=True
        )
        embed.add_field(
            name="Your memory", value="✅ Saved" if has_mem else "None yet", inline=True
        )
        embed.add_field(
            name="Commands",
            value=(
                "`/clearhistory` — reset conversation\n"
                "`/mymemory` — see saved memory\n"
                "`/clearmemory` — wipe your memory"
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)


# ── SETUP ──────────────────────────────────────────────────────────────────────


async def setup(client: commands.Bot):
    await client.add_cog(AiChat(client))