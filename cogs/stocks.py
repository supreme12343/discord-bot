import discord
from discord import app_commands
from discord.ext import commands, tasks
import json
import os
import random
import math
import asyncio
import secrets
from datetime import datetime, timedelta, timezone

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

import httpx          # for async Gemini calls (pip install httpx)
import itertools

# ── NEWS CHANNEL CONFIG ───────────────────────────────────────────────────────
NEWS_CHANNEL_ID = 1514853289542422618  # Default Discord channel for market news announcements
ROASTER_MAX_WORDS = 250

# ── SANCTION / TAX SYSTEM HOOK ────────────────────────────────────────────
# Optional import — stocks.py works fine standalone if cogs/taxes.py isn't
# loaded yet (or at all). When present, a sanctioned user's stock purchases
# get a % of the SHARES (not gems) confiscated straight to the server pool,
# instead of a gem tax — see /tax issue in taxes.py.
try:
    from cogs.taxes import apply_stock_purchase_tax, add_stock_to_pool
except ImportError:
    apply_stock_purchase_tax = None
    add_stock_to_pool = None

# ── GEMINI AI KEY POOL ────────────────────────────────────────────────────────
# Keys are read from GEMINI_KEY_1 … GEMINI_KEY_5 env vars.
# Round-robin rotation so rate limits on one key don't break the tick.
_GEMINI_KEYS = [v for v in (
    os.environ.get("GEMINI_KEY_1",""),
    os.environ.get("GEMINI_KEY_2",""),
    os.environ.get("GEMINI_KEY_3",""),
    os.environ.get("GEMINI_KEY_4",""),
    os.environ.get("GEMINI_KEY_5",""),
) if v]
_GEMINI_KEY_CYCLE = itertools.cycle(_GEMINI_KEYS) if _GEMINI_KEYS else None
# Hardcoded on purpose — DEV_AGENT_MODEL is used by a different part of the
# project, so the market controller doesn't read from it.
_GEMINI_MODEL     = "gemini-3.1-flash-lite"
_GEMINI_API_BASE  = "https://generativelanguage.googleapis.com/v1beta/models"
_AI_MAX_KEY_ATTEMPTS = 3  # how many keys to try before giving up on one call

# ── MARKET AI CONFIG ────────────────────────────────────────────────────────────
# All tunable via config.json (see load_market_config / save_market_config)
_DEFAULT_MARKET_CONFIG = {
    "ai_enabled": True,
    "ai_temperature": 0.6,
    "extreme_move_probability": 0.08,
    "max_daily_pct_change": 0.25,
    "position_limit_pct": 0.10,
    "max_daily_volume_pct": 0.15,
    "ai_tick_interval": 3,
    "market_channel_id": None,
    "news_channel_id": NEWS_CHANNEL_ID,
}
MARKET_CONFIG_FILE = "market_config.json"

def load_market_config() -> dict:
    if not os.path.exists(MARKET_CONFIG_FILE):
        return _DEFAULT_MARKET_CONFIG.copy()
    try:
        with open(MARKET_CONFIG_FILE) as f:
            data = json.load(f)
        return {**_DEFAULT_MARKET_CONFIG, **data}
    except Exception:
        return _DEFAULT_MARKET_CONFIG.copy()

def save_market_config(config: dict):
    with open(MARKET_CONFIG_FILE, "w") as f:
        json.dump(config, f, indent=2)

def _limit_words(text: str, limit: int = ROASTER_MAX_WORDS) -> str:
    words = str(text or "").split()
    if len(words) <= limit:
        return " ".join(words)
    return " ".join(words[:limit]).rstrip(".,;:") + "…"

def _usable_news_text(text: str | None) -> bool:
    if not text or not text.strip():
        return False
    lowered = text.strip().lower()
    return not lowered.startswith(("❌", "error:", "critical error", "out of ammo"))

# Load once at import time (will be refreshed by admin commands)
_market_config = load_market_config()
_AI_TICK_INTERVAL = max(1, int(_market_config.get("ai_tick_interval", 3)))

def _next_gemini_key() -> str | None:
    if _GEMINI_KEY_CYCLE is None:
        return None
    return next(_GEMINI_KEY_CYCLE)


# ── MARKET "MOOD" STATE ───────────────────────────────────────────────────────
# Real markets don't roll fresh dice every tick — a bull run tends to keep
# bulling, a crash tends to keep bleeding for a bit before it reverts. We
# track a persistent sentiment score (-1 panic … +1 euphoria) plus a streak
# counter and the last few tickers the AI touched, and feed all of it back
# into the prompt so consecutive AI ticks read as one coherent narrative
# instead of independent random events.
MARKET_STATE_FILE = "market_state.json"
_DEFAULT_MARKET_STATE = {"sentiment": 0.0, "streak": 0, "recent_tickers": []}


def load_market_state() -> dict:
    if not os.path.exists(MARKET_STATE_FILE):
        return _DEFAULT_MARKET_STATE.copy()
    try:
        with open(MARKET_STATE_FILE) as f:
            data = json.load(f)
        return {**_DEFAULT_MARKET_STATE, **data}
    except Exception:
        return _DEFAULT_MARKET_STATE.copy()


def save_market_state(state: dict):
    with open(MARKET_STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)


def _clamp_multiplier(volatility: float, multiplier: float, extreme: bool) -> float:
    """
    Server-side safety net on top of whatever the AI proposes.
    Bounds scale with the stock's own volatility and config limits.
    """
    config = load_market_config()
    max_daily = config.get("max_daily_pct_change", 0.25)

    if extreme:
        # Extreme moves: wider range but capped by max_daily_pct_change
        base_span = 0.15 + volatility * 1.5  # 50% vol → span=0.9
        lo, hi = max(0.25, 1 - base_span), min(1 + max_daily, 1 + base_span)
    else:
        # Normal moves: tight range scaled by volatility
        base_span = 0.05 + volatility * 0.5   # 50% vol → span=0.3
        lo, hi = max(0.85, 1 - base_span), min(1 + max_daily * 0.5, 1 + base_span)
    return max(lo, min(hi, multiplier))


async def ai_market_decision(stocks: dict, market_state: dict | None = None) -> dict | None:
    """
    Ask Gemini to act as market controller. Returns AI decision dict or None.
    The AI sees every stock's full state, the current market "mood"/streak,
    which tickers it touched recently (so it doesn't just spam the same 1-2
    names), and is instructed to produce realistic, momentum-aware moves
    plus a headline. Retries across the key pool on transient failures.
    """
    if not _GEMINI_KEYS:
        return None

    market_state = market_state or _DEFAULT_MARKET_STATE.copy()
    sentiment = float(market_state.get("sentiment", 0.0))
    streak    = int(market_state.get("streak", 0))
    recent    = market_state.get("recent_tickers", [])[:6]

    lines = []
    for ticker, s in stocks.items():
        hist  = s.get("history", [s["price"]])
        hi    = max(hist); lo = min(hist)
        start = hist[0] if hist else s["price"]
        pct   = (s["price"] - start) / start * 100 if start else 0
        default_price = DEFAULT_STOCKS.get(ticker, {}).get("price", start)
        reversion_gap = ((default_price - s["price"]) / default_price * 100) if default_price else 0
        # short-term momentum: trend over the last few ticks
        tail = hist[-4:] if len(hist) >= 2 else hist
        momentum = ((tail[-1] - tail[0]) / tail[0] * 100) if len(tail) >= 2 and tail[0] else 0
        lines.append(
            f"  {ticker} ({s['name']}) | price={s['price']:.4f} | "
            f"vol={int(s.get('volatility',0.15)*100)}% | "
            f"all_time_chg={pct:+.1f}% | recent_momentum={momentum:+.1f}% | "
            f"hi={hi:.4f} lo={lo:.4f} | "
            f"ipo_reversion_gap={reversion_gap:+.1f}% | "
            f"shares_avail={s.get('shares_available',0):,} | "
            f"desc={s.get('desc','')[:40]}"
        )
    snapshot = "\n".join(lines)
    mood_word = (
        "euphoric" if sentiment > 0.6 else
        "bullish" if sentiment > 0.2 else
        "neutral/choppy" if sentiment >= -0.2 else
        "bearish" if sentiment >= -0.6 else
        "panicked"
    )
    recent_str = ", ".join(recent) if recent else "none"

    prompt = f"""You are the AI market controller for PCM Meme Stock Exchange — a fun fictional Discord server economy.

CURRENT MARKET STATE (all prices in diamonds 💎):
{snapshot}

CURRENT MARKET MOOD: {sentiment:+.2f} on a scale of -1.00 (total panic) to +1.00 (euphoric mania). Currently {mood_word}, riding a {streak}-tick {"bullish" if sentiment >= 0 else "bearish"} streak.
Tickers you already moved recently (avoid repeating these unless there's a genuinely strong reason — real markets rotate their attention): {recent_str}

YOUR RULES:
- Adjust 1-3 tickers per tick (not all at once — realistic markets move selectively).
- Let the CURRENT MARKET MOOD bias your picks: in a bullish/euphoric mood favor more green moves (but still allow occasional red — no market goes up forever), in a bearish/panicked mood favor more red moves (but allow relief bounces). This is how real momentum/regimes feel.
- Multiplier range for normal moves: roughly 0.85–1.15. Keep most moves subtle.
- Only set "extreme": true on an action for a rare, dramatic swing (~8% of the time) — those can range 0.25 (brutal crash) to 3.0 (moon). Leave "extreme" false/omitted otherwise.
- Higher volatility tickers (vol %) can move more wildly than low-vol ones. For vol=10%, keep multipliers 0.95–1.05. For vol=50%, 0.80–1.25.
- Don't move tickers where one user owns >20% of the float — let those breathe.
- Stocks with ipo_reversion_gap > +30% (fallen far below IPO) should bounce more often.
- Stocks with all_time_chg > +200% should correct more often (they're overextended).
- A ticker with strong recent_momentum in one direction is more likely to keep drifting that way for a tick or two (momentum), but occasionally reverses (mean reversion) — mix both behaviors across ticks rather than always doing one.
- Prefer tickers NOT in the recently-touched list above, to spread the story across the board over time.
- Write ONE punchy Discord news headline (max 120 chars) with emoji explaining the narrative.
- is_crash: true only if net move is mostly negative / scary.
- sentiment_delta: how much this tick should nudge the market mood, from -0.30 to +0.30. Big dramatic moves shift it more; small quiet ticks shift it little.
- Be creative and funny — reference the stock desc/lore in your headline sometimes.

Respond ONLY with valid JSON. No markdown fences, no explanation. Format:
{{
  "actions": [
    {{"ticker": "$TICKER", "multiplier": 1.08, "extreme": false, "reason": "short explanation"}},
    {{"ticker": "$OTHER",  "multiplier": 0.85, "extreme": false, "reason": "short explanation"}}
  ],
  "headline": "🚀 Emoji-rich punchy headline here — max 120 chars",
  "is_crash": false,
  "sentiment_delta": 0.05
}}"""

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.6,
            "maxOutputTokens": 700,
            "responseMimeType": "application/json",
        },
    }

    last_err = None
    attempts = min(_AI_MAX_KEY_ATTEMPTS, len(_GEMINI_KEYS))
    for _ in range(attempts):
        key = _next_gemini_key()
        url = f"{_GEMINI_API_BASE}/{_GEMINI_MODEL}:generateContent?key={key}"
        try:
            async with httpx.AsyncClient(timeout=25.0) as client:
                r = await client.post(url, json=payload)
                r.raise_for_status()
                text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                text = text.strip().lstrip("```json").lstrip("```").rstrip("```").strip()
                decision = json.loads(text)
                if not isinstance(decision, dict) or "actions" not in decision:
                    raise ValueError("malformed decision payload")
                return decision
        except Exception as e:
            last_err = e
            print(f"[AI] Gemini call failed ({key[:8] if key else '?'}...): {e}")
            continue

    print(f"[AI] All {attempts} attempt(s) exhausted. Last error: {last_err}")
    return None


def apply_ai_decision(stocks: dict, decision: dict, market_state: dict | None = None) -> tuple[dict, str, bool, dict]:
    """
    Apply AI decision dict to live stocks. Returns
    (stocks, headline, is_crash, updated_market_state).
    Enforces daily volume caps and position limits from config.
    """
    config = load_market_config()
    max_daily_pct = config.get("max_daily_pct_change", 0.25)
    max_daily_vol_pct = config.get("max_daily_volume_pct", 0.15)
    position_limit_pct = config.get("position_limit_pct", 0.10)

    now = datetime.utcnow().isoformat()
    today = datetime.utcnow().date().isoformat()
    market_state = market_state or _DEFAULT_MARKET_STATE.copy()

    # Initialize daily volume tracking if needed
    if "daily_volumes" not in market_state:
        market_state["daily_volumes"] = {}
    if market_state.get("volume_date") != today:
        market_state["daily_volumes"] = {}
        market_state["volume_date"] = today

    daily_volumes = market_state["daily_volumes"]
    touched = []

    for action in decision.get("actions", []):
        ticker = str(action.get("ticker", "")).upper()
        if ticker not in stocks:
            continue
        try:
            raw_mult = float(action.get("multiplier", 1.0))
        except (TypeError, ValueError):
            raw_mult = 1.0
        extreme    = bool(action.get("extreme", False))
        volatility = stocks[ticker].get("volatility", 0.15)
        multiplier = _clamp_multiplier(volatility, raw_mult, extreme)

        # Check daily volume cap
        current_vol = daily_volumes.get(ticker, 0)
        total_shares = stocks[ticker].get("total_shares", 10000)
        max_daily_volume = int(total_shares * max_daily_vol_pct)

        # Estimate volume from price change magnitude
        estimated_volume = int(abs(multiplier - 1.0) * total_shares * 0.1)
        if current_vol + estimated_volume > max_daily_volume:
            # Scale down the move to stay within daily volume cap
            remaining = max(0, max_daily_volume - current_vol)
            if remaining <= 0:
                continue  # Skip this ticker, daily cap reached
            # Reduce multiplier proportionally
            scale = remaining / max(1, estimated_volume)
            multiplier = 1 + (multiplier - 1) * scale

        daily_volumes[ticker] = current_vol + estimated_volume

        # Check position limit (no single user > position_limit_pct of float)
        # This is enforced at trade time, but we can also limit AI moves
        # if a single user dominates the float
        owners = stocks[ticker].get("owners", {})
        max_position = max(owners.values()) if owners else 0
        if max_position > total_shares * position_limit_pct:
            # Dampen moves on heavily concentrated stocks
            multiplier = 1 + (multiplier - 1) * 0.5

        stocks[ticker]["price"] = max(0.01, round(stocks[ticker]["price"] * multiplier, 4))
        _ts_push(stocks[ticker], stocks[ticker]["price"], now)
        touched.append(ticker)

    headline = str(decision.get("headline", "📊 AI-controlled price adjustment."))[:200]
    is_crash = bool(decision.get("is_crash", False))

    try:
        delta = float(decision.get("sentiment_delta", 0.0))
    except (TypeError, ValueError):
        delta = 0.0
    delta = max(-0.30, min(0.30, delta))

    prev_sentiment = float(market_state.get("sentiment", 0.0))
    new_sentiment  = max(-1.0, min(1.0, prev_sentiment + delta))
    prev_sign = 1 if prev_sentiment >= 0 else -1
    new_sign  = 1 if new_sentiment >= 0 else -1
    prev_streak = int(market_state.get("streak", 0))
    new_streak  = prev_streak + 1 if new_sign == prev_sign else 1

    recent_tickers = (touched + market_state.get("recent_tickers", []))[:6]

    new_state = {
        "sentiment": round(new_sentiment, 3),
        "streak": new_streak,
        "recent_tickers": recent_tickers,
        "daily_volumes": daily_volumes,
        "volume_date": today,
    }
    return stocks, headline, is_crash, new_state

def parse_dt(value: str) -> datetime:
    """Parse an ISO timestamp and return a naive UTC datetime."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt

# ── AUTH TOKEN STORE ──────────────────────────────────────────────────────────
# Tokens are written to auth_tokens.json so Express can verify them without
# a Python round-trip.  One-time use, expire after 10 minutes.
_AUTH_FILE = os.path.join(os.path.dirname(os.path.dirname(__file__)), "auth_tokens.json")

def _load_auth_tokens() -> dict:
    try:
        with open(_AUTH_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}

def _save_auth_tokens(tokens: dict):
    with open(_AUTH_FILE, "w") as f:
        json.dump(tokens, f)

def generate_auth_token(user_id: int, username: str) -> str:
    """Create a short-lived one-time token tied to a Discord user."""
    tokens = _load_auth_tokens()
    now = datetime.utcnow()
    # Purge expired or malformed tokens safely
    expired = []
    for t, v in list(tokens.items()):
        if not isinstance(v, dict) or "expires_at" not in v:
            expired.append(t)
        else:
            try:
                if parse_dt(v["expires_at"]) < now:
                    expired.append(t)
            except Exception:
                expired.append(t)
    for t in expired:
        tokens.pop(t, None)

    token = secrets.token_urlsafe(24)
    tokens[token] = {
        "user_id": str(user_id),
        "username": username,
        "expires_at": (now + timedelta(days=7)).isoformat(),
    }
    _save_auth_tokens(tokens)
    return token

def verify_auth_token(token: str) -> dict | None:
    """Verify a token. Returns {user_id, username} if valid, None otherwise."""
    tokens = _load_auth_tokens()
    entry = tokens.get(token)
    if not entry or not isinstance(entry, dict):
        return None
    exp_str = entry.get("expires_at")
    if not exp_str:
        tokens.pop(token, None)
        _save_auth_tokens(tokens)
        return None
    try:
        if datetime.utcnow() > parse_dt(exp_str):
            tokens.pop(token, None)
            _save_auth_tokens(tokens)
            return None
    except Exception:
        tokens.pop(token, None)
        _save_auth_tokens(tokens)
        return None
    tokens.pop(token, None)   # one-time use
    _save_auth_tokens(tokens)
    return {"user_id": str(entry.get("user_id", "")), "username": str(entry.get("username", ""))}

# ══════════════════════════════════════════════════════════════════════════════
#  📈  PCM MEME STOCK MARKET  —  stocks.py
#  Drop this file into your /cogs/ folder. Done.
# ══════════════════════════════════════════════════════════════════════════════

STOCKS_FILE   = "stocks.json"
PORTFOLIO_FILE = "portfolios.json"
ECONOMY_FILE  = "economy.json"
NEWSLOG_FILE  = "newslog.json"

SUPERUSER_ID  = 823861966664892417

# ──────────────────────────────────────────────────────────────────────────────
#  DEFAULT TICKER DEFINITIONS
#  To add your own: use /addstock or just edit stocks.json after first run.
#  image_url: direct link to any image/gif (optional, shows in the market board)
# ──────────────────────────────────────────────────────────────────────────────
DEFAULT_STOCKS = {
    "$EDWIN": {
        "name": "Edwin's Meat Co.",
        "emoji": "🥩",
        "price": 100.0,
        "history": [100.0],
        "volatility": 0.18,
        "image_url": "",
        "desc": "Vertically integrated. Horizontally unhinged.",
        "total_shares": 10000,
        "shares_available": 10000,
        "owners": {},
    },
    "$SUPREME": {
        "name": "Supreme Enterprises",
        "emoji": "👑",
        "price": 420.0,
        "history": [420.0],
        "volatility": 0.12,
        "image_url": "",
        "desc": "The only blue-chip on this exchange.",
        "total_shares": 5000,
        "shares_available": 5000,
        "owners": {},
    },
    "$ATERNOS": {
        "name": "Aternos Server Lag Futures",
        "emoji": "🐌",
        "price": 5.0,
        "history": [5.0],
        "volatility": 0.35,
        "image_url": "",
        "desc": "Buy during uptime. Sell before the crash.",
        "total_shares": 100000,
        "shares_available": 100000,
        "owners": {},
    },
    "$COIN": {
        "name": "PCM MemeToken",
        "emoji": "🪙",
        "price": 69.0,
        "history": [69.0],
        "volatility": 0.28,
        "image_url": "",
        "desc": "Deflationary. Probably.",
        "total_shares": 50000,
        "shares_available": 50000,
        "owners": {},
    },
    "$KPS": {
        "name": "KPS Holdings",
        "emoji": "🤡",
        "price": 250.0,
        "history": [250.0],
        "volatility": 0.22,
        "image_url": "",
        "desc": "The market follows his mood.",
        "total_shares": 8000,
        "shares_available": 8000,
        "owners": {},
    },
    "$BARRY": {
        "name": "Black Barry Ventures",
        "emoji": "⚫",
        "price": 1.0,
        "history": [1.0],
        "volatility": 0.50,
        "image_url": "",
        "desc": "No-black-barry but on the exchange somehow.",
        "total_shares": 999999,
        "shares_available": 999999,
        "owners": {},
    },
}

# ──────────────────────────────────────────────────────────────────────────────
#  RANDOM MARKET EVENT TEMPLATES
# ──────────────────────────────────────────────────────────────────────────────
MARKET_EVENTS = [
    # (headline, affected_ticker_or_None, price_multiplier, is_crash)
    ("🚨 MARKET CRASH: Edwin was seen with a competitor's meat. $EDWIN tanks.", "$EDWIN", 0.45, True),
    ("🚀 MOON: Someone bought $COIN with their rent money. Price skyrockets.", "$COIN", 3.2, False),
    ("😴 ATERNOS SERVER DOWN AGAIN. $ATERNOS free falls.", "$ATERNOS", 0.20, True),
    ("👑 Supreme posted an L take. $SUPREME dips hard.", "$SUPREME", 0.60, True),
    ("🐌 Aternos uptime exceeded 10 minutes. $ATERNOS pumps on surprise.", "$ATERNOS", 4.5, False),
    ("📉 GLOBAL MEME RECESSION: All tickers bleed.", None, 0.65, True),
    ("🎉 BULL RUN: PCM server hits 100 members. Everything pumps.", None, 1.6, False),
    ("🤡 KPS made a financial decision. Market reacts violently.", "$KPS", 0.30, True),
    ("🔮 Analyst upgrades $BARRY to STRONG BUY. Institutions pile in.", "$BARRY", 8.0, False),
    ("⚡ Elon tweets about $COIN (it's not real but the market doesn't care).", "$COIN", 2.5, False),
    ("🧻 PAPER HANDS: Mass sell-off detected. Market-wide correction.", None, 0.75, True),
    ("💎 DIAMOND HANDS RALLY: HODLers win. Everything bounces.", None, 1.4, False),
    ("📰 Edwin's Meat Co. announces IPO of new subsidiary. $EDWIN spikes.", "$EDWIN", 2.1, False),
    ("🏳️ Barry declares bankruptcy (again). $BARRY goes to 0.01.", "$BARRY", 0.02, True),
    ("🎰 Random volatility event. Spin the wheel.", None, None, False),  # special — handled in code
]

# ──────────────────────────────────────────────────────────────────────────────
#  HELPERS
# ──────────────────────────────────────────────────────────────────────────────
def load_stocks() -> dict:
    if not os.path.exists(STOCKS_FILE):
        save_stocks(DEFAULT_STOCKS)
        return DEFAULT_STOCKS
    try:
        with open(STOCKS_FILE) as f:
            data = json.load(f)
        changed = False
        for k, v in DEFAULT_STOCKS.items():
            if k not in data:
                data[k] = v
                changed = True
        data, owners_added = backfill_owners(data)
        if changed or owners_added:
            save_stocks(data)
        return data
    except:
        return DEFAULT_STOCKS.copy()

def save_stocks(data: dict):
    with open(STOCKS_FILE, "w") as f:
        json.dump(data, f, indent=4)

def load_portfolios() -> dict:
    if not os.path.exists(PORTFOLIO_FILE):
        return {}
    try:
        with open(PORTFOLIO_FILE) as f:
            return json.load(f)
    except:
        return {}

def save_portfolios(data: dict):
    with open(PORTFOLIO_FILE, "w") as f:
        json.dump(data, f, indent=4)

def load_economy() -> dict:
    if not os.path.exists(ECONOMY_FILE):
        return {}
    try:
        with open(ECONOMY_FILE) as f:
            return json.load(f)
    except:
        return {}

def save_economy(data: dict):
    with open(ECONOMY_FILE, "w") as f:
        json.dump(data, f, indent=4)

def save_username(user_id: int, username: str):
    data = load_economy()
    uid = str(user_id)
    if uid not in data:
        data[uid] = {"balance": 0}
    data[uid]["username"] = username
    save_economy(data)

def load_newslog() -> list:
    if not os.path.exists(NEWSLOG_FILE):
        return []
    try:
        with open(NEWSLOG_FILE) as f:
            return json.load(f)
    except:
        return []

def append_newslog(headline: str, is_crash: bool):
    log = load_newslog()
    log.insert(0, {
        "text": headline,
        "headline": headline,
        "bullish": not is_crash,
        "bearish": is_crash,
        "time": datetime.utcnow().strftime("%H:%M UTC"),
        "timestamp": datetime.utcnow().isoformat(),
    })
    if len(log) > 100:
        log = log[:100]
    with open(NEWSLOG_FILE, "w") as f:
        json.dump(log, f, indent=2)

def backfill_owners(stocks: dict) -> dict:
    """Ensure every stock entry has an owners dict."""
    changed = False
    for s in stocks.values():
        if "owners" not in s:
            s["owners"] = {}
            changed = True
    return stocks, changed

def get_balance(user_id: int) -> int:
    data = load_economy()
    return data.get(str(user_id), {}).get("balance", 0)

def update_balance(user_id: int, delta: int):
    data = load_economy()
    uid = str(user_id)
    if uid not in data:
        data[uid] = {"balance": 0}
    data[uid]["balance"] = data[uid].get("balance", 0) + delta
    save_economy(data)

def fmt_price(p: float) -> str:
    if p >= 1000:
        return f"{p:,.1f}"
    elif p >= 1:
        return f"{p:.2f}"
    else:
        return f"{p:.4f}"

def price_arrow(history: list) -> str:
    if len(history) < 2:
        return "➡️"
    diff = history[-1] - history[-2]
    if diff > 0:   return "📈"
    elif diff < 0: return "📉"
    else:          return "➡️"

def pct_change(history: list) -> str:
    if len(history) < 2 or history[-2] == 0:
        return "+0.00%"
    pct = (history[-1] - history[-2]) / history[-2] * 100
    sign = "+" if pct >= 0 else ""
    return f"{sign}{pct:.2f}%"

def sparkline(history: list, length: int = 10) -> str:
    """ASCII sparkline from the last `length` price points."""
    bars = "▁▂▃▄▅▆▇█"
    recent = history[-length:] if len(history) >= length else history
    if len(recent) < 2:
        return "—"
    lo, hi = min(recent), max(recent)
    rng = hi - lo if hi != lo else 1
    return "".join(bars[min(7, int((p - lo) / rng * 7))] for p in recent)

def get_portfolio(user_id: int) -> dict:
    ports = load_portfolios()
    uid = str(user_id)
    if uid not in ports:
        ports[uid] = {}
    return ports[uid]

def save_user_portfolio(user_id: int, portfolio: dict):
    ports = load_portfolios()
    ports[str(user_id)] = portfolio
    save_portfolios(ports)


# ══════════════════════════════════════════════════════════════════════════════
#  MARKET ENGINE — price tick logic
# ══════════════════════════════════════════════════════════════════════════════
def _ts_push(s: dict, price: float, now: str):
    """Push a price + timestamp onto a stock, trimming both to 50 ticks."""
    s["history"].append(round(price, 4))
    if "timestamps" not in s:
        s["timestamps"] = [now] * len(s["history"])
    else:
        s["timestamps"].append(now)
    if len(s["history"]) > 50:
        s["history"]    = s["history"][-50:]
        s["timestamps"] = s["timestamps"][-50:]


def tick_prices(stocks: dict) -> dict:
    """
    Simulate one price tick for all stocks.
    Uses a biased Gaussian walk so prices feel volatile but recoverable.
    Keeps prices above 0.01.
    """
    now = datetime.utcnow().isoformat()
    for ticker, s in stocks.items():
        vol = s.get("volatility", 0.15)
        price = s["price"]

        # Mean-reversion pull toward starting price (gentle drift back)
        start_price = DEFAULT_STOCKS.get(ticker, {}).get("price", price)
        reversion_strength = 0.03
        drift = reversion_strength * math.log(start_price / price) if price > 0 else 0

        # Random component
        noise = random.gauss(drift, vol)
        new_price = max(0.01, price * math.exp(noise))

        s["price"] = round(new_price, 4)
        _ts_push(s, new_price, now)

    return stocks


def apply_event(stocks: dict, event: tuple) -> tuple[dict, str]:
    """Apply a market event. Returns updated stocks + headline string."""
    now = datetime.utcnow().isoformat()
    headline, ticker, multiplier, is_crash = event

    if multiplier is None:
        # Random volatility event
        for s in stocks.values():
            s["price"] = max(0.01, round(s["price"] * random.uniform(0.4, 2.5), 4))
            _ts_push(s, s["price"], now)
        return stocks, "🎲 **WILD CARD EVENT**: All prices went completely insane."

    if ticker:
        if ticker in stocks:
            old = stocks[ticker]["price"]
            stocks[ticker]["price"] = max(0.01, round(old * multiplier, 4))
            _ts_push(stocks[ticker], stocks[ticker]["price"], now)
    else:
        # Market-wide
        for s in stocks.values():
            s["price"] = max(0.01, round(s["price"] * multiplier, 4))
            _ts_push(s, s["price"], now)

    return stocks, headline


# ══════════════════════════════════════════════════════════════════════════════
#  THE COG
# ══════════════════════════════════════════════════════════════════════════════
class Stocks(commands.Cog):
    def __init__(self, client: commands.Bot):
        self.client = client
        market_config = load_market_config()
        self.market_channel_id: int | None = self._as_channel_id(market_config.get("market_channel_id"))
        self.news_channel_id: int | None = (
            self._as_channel_id(market_config.get("news_channel_id")) or NEWS_CHANNEL_ID
        )
        self._last_event_tick = 0
        self._tick_count = 0

        # ── DOWNTIME CATCH-UP FOR STOCK MARKET ──
        self._catchup_downtime()

        self.price_loop.start()
        ai_status = f"{len(_GEMINI_KEYS)} key(s) loaded, model={_GEMINI_MODEL}" if _GEMINI_KEYS else "NO KEYS — using random events only"
        print(f"[Stocks] AI market controller: {ai_status}")

    def _catchup_downtime(self):
        try:
            hb_path = os.path.join(BASE_DIR, "stocks_heartbeat.json")
            now_ts = int(datetime.now().timestamp())
            if os.path.exists(hb_path):
                with open(hb_path) as f:
                    data = json.load(f)
                last_ts = data.get("last_ts", now_ts)
                diff_sec = now_ts - last_ts
                if diff_sec > 300:
                    missed_ticks = min(int(diff_sec // 300), 100)
                    if missed_ticks > 0:
                        print(f"[Stocks] Catching up {missed_ticks} missed market ticks from {round(diff_sec / 3600, 2)}h bot offline time...")
                        stocks = load_stocks()
                        for _ in range(missed_ticks):
                            stocks = tick_prices(stocks)
                        save_stocks(stocks)
            with open(hb_path, "w") as f:
                json.dump({"last_ts": now_ts}, f)
        except Exception as ex:
            print(f"[Stocks] Downtime catchup error: {ex}")

    def cog_unload(self):
        self.price_loop.cancel()

    @staticmethod
    def _as_channel_id(value) -> int | None:
        try:
            channel_id = int(value)
            return channel_id if channel_id > 0 else None
        except (TypeError, ValueError):
            return None

    async def _resolve_channel(self, channel_id: int):
        if not channel_id:
            return None
        channel = self.client.get_channel(channel_id)
        if channel:
            return channel
        try:
            return await self.client.fetch_channel(channel_id)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException) as exc:
            print(f"[Stocks] Could not resolve channel {channel_id}: {exc}")
            return None

    async def _gemini_news_fallback(self, event_msg: str, stocks: dict, is_crash: bool) -> str | None:
        if not _GEMINI_KEYS:
            return None

        movers = []
        for ticker, stock in stocks.items():
            history = stock.get("history", [])
            if len(history) >= 2 and history[-2]:
                pct = (stock["price"] - history[-2]) / history[-2] * 100
                movers.append(f"{ticker} {pct:+.2f}% at {fmt_price(stock['price'])}")
        movers = ", ".join(sorted(movers, key=lambda value: abs(float(value.split()[1].replace("%", ""))), reverse=True)[:5])
        prompt = (
            "Write a concise Discord market bulletin for the PCM Exchange. "
            f"Event: {event_msg[:180]}. Movers: {movers[:500]}. "
            "Use plain text, be energetic but factual, no @everyone, max 180 words."
        )
        payload = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.6, "maxOutputTokens": 350},
        }

        for _ in range(min(_AI_MAX_KEY_ATTEMPTS, len(_GEMINI_KEYS))):
            key = _next_gemini_key()
            try:
                async with httpx.AsyncClient(timeout=20.0) as client:
                    response = await client.post(
                        f"{_GEMINI_API_BASE}/{_GEMINI_MODEL}:generateContent?key={key}",
                        json=payload,
                    )
                    response.raise_for_status()
                    text = response.json()["candidates"][0]["content"]["parts"][0]["text"]
                    if _usable_news_text(text):
                        return _limit_words(text, ROASTER_MAX_WORDS)
            except Exception as exc:
                print(f"[Stocks] Gemini news fallback failed: {type(exc).__name__}: {exc}")
        return None

    async def _generate_news_announcement(self, event_msg: str, stocks: dict, is_crash: bool) -> tuple[str, str]:
        """Use Roaster for the bulletin, then Gemini, then the raw headline."""
        compact_event = " ".join(str(event_msg).split())[:120]
        roaster = self.client.get_cog("Roaster")
        if roaster:
            try:
                roaster_text = await roaster.fetch_roast(
                    SUPERUSER_ID,
                    f"Market event: {compact_event}",
                    "PCM Exchange",
                    custom_system=(
                        "Write a factual, energetic PCM Exchange Discord news bulletin. "
                        "No insults, no user targeting, under 180 words."
                    ),
                    save_history=False,
                )
                if _usable_news_text(roaster_text):
                    return _limit_words(roaster_text, ROASTER_MAX_WORDS), "Roaster"
                print("[Stocks] Roaster returned unusable news; using Gemini fallback.")
            except Exception as exc:
                print(f"[Stocks] Roaster news failed; using Gemini fallback: {type(exc).__name__}: {exc}")

        gemini_text = await self._gemini_news_fallback(event_msg, stocks, is_crash)
        if gemini_text:
            return gemini_text, "Gemini fallback"
        return _limit_words(event_msg, ROASTER_MAX_WORDS), "raw headline fallback"

    async def _announce_event(self, event_msg: str, stocks: dict, is_crash: bool, use_ai: bool):
        announcement, source = await self._generate_news_announcement(event_msg, stocks, is_crash)
        # Pick up admin-panel channel changes without requiring a bot restart.
        market_config = load_market_config()
        self.market_channel_id = self._as_channel_id(market_config.get("market_channel_id"))
        self.news_channel_id = (
            self._as_channel_id(market_config.get("news_channel_id")) or NEWS_CHANNEL_ID
        )
        title = "🤖 AI MARKET CONTROL" if use_ai else "🗞️ BREAKING MARKET NEWS"
        color = discord.Color.red() if is_crash else discord.Color.green()

        movers = []
        for ticker, stock in stocks.items():
            history = stock.get("history", [])
            if len(history) >= 2 and history[-2]:
                pct = (stock["price"] - history[-2]) / history[-2] * 100
                if abs(pct) > 0.1:
                    movers.append((abs(pct), f"{stock.get('emoji', '📊')} **{ticker}** {'📈' if pct > 0 else '📉'} `{pct:+.2f}%` — `{fmt_price(stock['price'])} 💎`"))
        movers_text = "\n".join(line for _, line in sorted(movers, reverse=True)[:5])

        embed = discord.Embed(
            title=title,
            description=announcement,
            color=color,
            timestamp=datetime.utcnow(),
        )
        if movers_text:
            embed.add_field(name="🏃 Top Movers", value=movers_text, inline=False)
        embed.set_footer(text=f"PCM Exchange • News by {source} • Use /market for full board")

        channel_ids = []
        for channel_id in (self.market_channel_id, self.news_channel_id):
            if channel_id and channel_id not in channel_ids:
                channel_ids.append(channel_id)
        if not channel_ids:
            print("[Stocks] No market/news channel configured; announcement was saved to newslog only.")
            return

        for channel_id in channel_ids:
            channel = await self._resolve_channel(channel_id)
            if not channel:
                print(f"[Stocks] Announcement skipped; channel {channel_id} is unavailable.")
                continue
            try:
                await channel.send(content="@here" if channel_id == self.news_channel_id else None, embed=embed)
                print(f"[Stocks] Sent {source} announcement to channel {channel_id}.")
            except (discord.Forbidden, discord.HTTPException) as exc:
                print(f"[Stocks] Failed to send announcement to channel {channel_id}: {exc}")


    # ─────────────────────────────────────────────
    #  BACKGROUND TASK — ticks every 5 minutes
    #  Events fire roughly every 6–10 ticks (~30–50 min)
    # ─────────────────────────────────────────────
    @tasks.loop(minutes=5)
    async def price_loop(self):
        self._tick_count += 1
        stocks    = load_stocks()
        event_msg = None
        is_crash  = False

        # ── EVERY _AI_TICK_INTERVAL ticks: ask Gemini AI to control prices ──
        use_ai = (self._tick_count % _AI_TICK_INTERVAL == 0) and bool(_GEMINI_KEYS)
        if use_ai:
            market_state = load_market_state()
            decision = await ai_market_decision(stocks, market_state)
            if decision:
                stocks, event_msg, is_crash, market_state = apply_ai_decision(stocks, decision, market_state)
                save_market_state(market_state)
                # Also do the normal Gaussian walk on all OTHER tickers not touched by AI
                touched = {a.get("ticker","").upper() for a in decision.get("actions", [])}
                other_stocks = {k: v for k, v in stocks.items() if k not in touched}
                if other_stocks:
                    other_stocks = tick_prices(other_stocks)
                    stocks.update(other_stocks)
            else:
                # AI failed — fall back to normal walk + random event
                stocks = tick_prices(stocks)
                use_ai = False  # trigger fallback below

        # ── NON-AI ticks (or AI fallback): normal random walk + random event ──
        if not use_ai:
            stocks = tick_prices(stocks)
            ticks_since = self._tick_count - self._last_event_tick
            if ticks_since >= random.randint(6, 10):
                event = random.choice(MARKET_EVENTS)
                stocks, event_msg = apply_event(stocks, event)
                self._last_event_tick = self._tick_count
                is_crash = any(w in event_msg for w in
                    ["CRASH","tanks","dips","bleed","bankruptcy","0.01","RECESSION","falls","tumbles"])

        save_stocks(stocks)
        try:
            hb_path = os.path.join(BASE_DIR, "stocks_heartbeat.json")
            with open(hb_path, "w") as f:
                json.dump({"last_ts": int(datetime.now().timestamp())}, f)
        except Exception:
            pass

        if event_msg:
            append_newslog(event_msg, is_crash)

        if event_msg:
            await self._announce_event(event_msg, stocks, is_crash, use_ai)

    @price_loop.before_loop
    async def before_price_loop(self):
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
    #  /market  — full market board embed
    # ══════════════════════════════════════════════
    @app_commands.command(name="market", description="Display the full meme stock market board.")
    async def market(self, interaction: discord.Interaction):
        stocks = load_stocks()

        embed = discord.Embed(
            title="📊  PCM Meme Stock Exchange",
            description=(
                "Live(ish) prices. Updates every **5 minutes**.\n"
                "Prices fluctuate — market events fire randomly.\n"
                "Use `/buystock` and `/sellstock` to trade."
            ),
            color=discord.Color.from_rgb(0, 255, 153),
            timestamp=datetime.utcnow()
        )

        for ticker, s in stocks.items():
            arrow = price_arrow(s["history"])
            chg   = pct_change(s["history"])
            spark = sparkline(s["history"])
            price_str = fmt_price(s["price"])

            # Color indicator
            if "+" in chg:
                indicator = "🟢"
            elif chg == "+0.00%":
                indicator = "⬜"
            else:
                indicator = "🔴"

            field_val = (
                f"{indicator} **{price_str} 💎** {arrow}  `{chg}`\n"
                f"`{spark}`\n"
                f"*{s['desc']}*\n"
                f"Shares available: `{s.get('shares_available', '∞'):,}`"
            )

            name_str = f"{s['emoji']}  {ticker}  —  {s['name']}"
            embed.add_field(name=name_str, value=field_val, inline=False)

        embed.set_footer(text="⚡ Price ticks every 5 min | Random events fire every ~30–50 min")

        # Generate a personal dashboard link for the invoking user
        token = generate_auth_token(interaction.user.id, interaction.user.display_name)
        personal_url = f"{DASHBOARD_URL}?token={token}"
        view = MarketPanelView(personal_url)
        await interaction.response.send_message(embed=embed, view=view)

    # ══════════════════════════════════════════════
    #  /ticker  — single ticker detail
    # ══════════════════════════════════════════════
    @app_commands.command(name="ticker", description="Get detailed info on a single stock ticker.")
    @app_commands.describe(symbol="Ticker symbol e.g. $EDWIN")
    async def ticker_cmd(self, interaction: discord.Interaction, symbol: str):
        symbol = symbol.upper()
        if not symbol.startswith("$"):
            symbol = "$" + symbol
        stocks = load_stocks()
        if symbol not in stocks:
            return await interaction.response.send_message(f"❌ Ticker `{symbol}` not found. Use `/market` to see all.", ephemeral=True)

        s = stocks[symbol]
        history = s["history"]
        price = s["price"]

        # Stats
        high  = max(history) if history else price
        low   = min(history) if history else price
        start = history[0]   if history else price
        all_time_chg = ((price - start) / start * 100) if start else 0
        sign = "+" if all_time_chg >= 0 else ""
        spark = sparkline(history, 20)

        embed = discord.Embed(
            title=f"{s['emoji']}  {symbol}  —  {s['name']}",
            description=f"*{s['desc']}*",
            color=discord.Color.green() if all_time_chg >= 0 else discord.Color.red(),
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="💰 Current Price",  value=f"**{fmt_price(price)} 💎**", inline=True)
        embed.add_field(name="📈 Session High",   value=fmt_price(high),              inline=True)
        embed.add_field(name="📉 Session Low",    value=fmt_price(low),               inline=True)
        embed.add_field(name="🔄 All-Time Change",value=f"{sign}{all_time_chg:.1f}%", inline=True)
        embed.add_field(name="📦 Shares Available",value=f"{s.get('shares_available', 0):,}", inline=True)
        embed.add_field(name="💹 Volatility",     value=f"{int(s.get('volatility',0.15)*100)}%", inline=True)
        embed.add_field(name=f"📊 Price Chart (last {min(len(history),20)} ticks)",
                        value=f"```{spark}```", inline=False)

        if s.get("image_url"):
            embed.set_thumbnail(url=s["image_url"])

        embed.set_footer(text=f"Volatility index: {s.get('volatility',0.15):.0%} | Use /buystock {symbol} <amount>")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /buystock
    # ══════════════════════════════════════════════
    @app_commands.command(name="buystock", description="Buy shares of a meme stock.")
    @app_commands.describe(symbol="Ticker e.g. $EDWIN", shares="Number of shares to buy")
    @app_commands.checks.cooldown(1, 8, key=lambda i: i.user.id)
    async def buystock(self, interaction: discord.Interaction, symbol: str, shares: int):
        symbol = symbol.upper()
        if not symbol.startswith("$"):
            symbol = "$" + symbol

        if shares <= 0:
            return await interaction.response.send_message("❌ Shares must be positive.", ephemeral=True)

        stocks = load_stocks()
        if symbol not in stocks:
            return await interaction.response.send_message(f"❌ Unknown ticker `{symbol}`.", ephemeral=True)

        s = stocks[symbol]
        total_cost = round(s["price"] * shares)

        if s.get("shares_available", 0) < shares:
            return await interaction.response.send_message(
                f"❌ Only **{s.get('shares_available', 0):,}** shares available.", ephemeral=True)

        bal = get_balance(interaction.user.id)
        if bal < total_cost:
            return await interaction.response.send_message(
                f"❌ You need **{total_cost:,} 💎** but only have **{bal:,} 💎**.", ephemeral=True)

        # Deduct balance — buyer always pays full price for the full amount,
        # even if a chunk of the shares get confiscated as sanction tax below.
        update_balance(interaction.user.id, -total_cost)
        save_username(interaction.user.id, interaction.user.display_name)

        # ── Sanction tax: a sanctioned buyer has a % of the SHARES (not
        # gems) confiscated straight to the server pool. See cogs/taxes.py.
        shares_credited = shares
        taxed_shares = 0
        if apply_stock_purchase_tax:
            shares_credited, taxed_shares = apply_stock_purchase_tax(interaction.user.id, shares)
            if taxed_shares > 0 and add_stock_to_pool:
                add_stock_to_pool(symbol, taxed_shares)

        # Update portfolio (only the non-confiscated shares are credited)
        port = get_portfolio(interaction.user.id)
        if symbol not in port:
            port[symbol] = {"shares": 0, "avg_cost": 0.0}

        existing_shares = port[symbol]["shares"]
        existing_cost   = port[symbol]["avg_cost"]
        new_shares = existing_shares + shares_credited
        new_avg    = (
            ((existing_cost * existing_shares) + (s["price"] * shares_credited)) / new_shares
            if new_shares else existing_cost
        )
        port[symbol] = {"shares": new_shares, "avg_cost": round(new_avg, 4)}
        save_user_portfolio(interaction.user.id, port)

        # Reduce available shares (the full amount leaves the market, taxed or not)
        stocks[symbol]["shares_available"] = max(0, s.get("shares_available", shares) - shares)
        save_stocks(stocks)

        embed = discord.Embed(
            title=f"✅  Bought {symbol}",
            color=discord.Color.green()
        )
        embed.add_field(name="📦 Shares Purchased", value=f"{shares:,}", inline=True)
        embed.add_field(name="💰 Price Per Share",  value=fmt_price(s["price"]) + " 💎", inline=True)
        embed.add_field(name="💸 Total Cost",       value=f"{total_cost:,} 💎",  inline=True)
        embed.add_field(name="📊 Your Avg Cost",    value=fmt_price(new_avg) + " 💎", inline=True)
        embed.add_field(name="💎 Balance Left",     value=f"{bal - total_cost:,} 💎", inline=True)
        if taxed_shares > 0:
            embed.add_field(name="⚖️ Sanction Tax", value=f"-{taxed_shares:,} shares → server pool", inline=True)
            embed.add_field(name="✅ Shares Credited", value=f"{shares_credited:,}", inline=True)
        embed.set_footer(text=f"Total {symbol} holdings: {new_shares:,} shares")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /sellstock
    # ══════════════════════════════════════════════
    @app_commands.command(name="sellstock", description="Sell shares of a meme stock.")
    @app_commands.describe(symbol="Ticker e.g. $COIN", shares="Shares to sell (or 'all')")
    @app_commands.checks.cooldown(1, 8, key=lambda i: i.user.id)
    async def sellstock(self, interaction: discord.Interaction, symbol: str, shares: int):
        symbol = symbol.upper()
        if not symbol.startswith("$"):
            symbol = "$" + symbol

        if shares <= 0:
            return await interaction.response.send_message("❌ Shares must be positive.", ephemeral=True)

        stocks = load_stocks()
        if symbol not in stocks:
            return await interaction.response.send_message(f"❌ Unknown ticker `{symbol}`.", ephemeral=True)

        port = get_portfolio(interaction.user.id)
        if symbol not in port or port[symbol]["shares"] < shares:
            held = port.get(symbol, {}).get("shares", 0)
            return await interaction.response.send_message(
                f"❌ You only have **{held:,}** shares of {symbol}.", ephemeral=True)

        s = stocks[symbol]
        proceeds = round(s["price"] * shares)
        avg_cost  = port[symbol]["avg_cost"]
        gain_per  = s["price"] - avg_cost
        total_gain = round(gain_per * shares)
        pnl_str    = f"+{total_gain:,}" if total_gain >= 0 else f"{total_gain:,}"
        pnl_emoji  = "🟢" if total_gain >= 0 else "🔴"

        # Update portfolio
        port[symbol]["shares"] -= shares
        if port[symbol]["shares"] == 0:
            del port[symbol]
        save_user_portfolio(interaction.user.id, port)

        # Credit balance
        update_balance(interaction.user.id, proceeds)
        save_username(interaction.user.id, interaction.user.display_name)

        # Restore available shares
        stocks[symbol]["shares_available"] = stocks[symbol].get("shares_available", 0) + shares
        save_stocks(stocks)

        embed = discord.Embed(
            title=f"💸  Sold {symbol}",
            color=discord.Color.green() if total_gain >= 0 else discord.Color.red()
        )
        embed.add_field(name="📦 Shares Sold",    value=f"{shares:,}",            inline=True)
        embed.add_field(name="💰 Sell Price",      value=fmt_price(s["price"]) + " 💎", inline=True)
        embed.add_field(name="💵 Proceeds",        value=f"{proceeds:,} 💎",      inline=True)
        embed.add_field(name=f"{pnl_emoji} P&L",  value=f"{pnl_str} 💎",         inline=True)
        embed.add_field(name="📊 Avg Cost Was",    value=fmt_price(avg_cost) + " 💎", inline=True)
        remaining = port.get(symbol, {}).get("shares", 0)
        embed.add_field(name="📦 Shares Left",     value=f"{remaining:,}",         inline=True)
        embed.set_footer(text="Nice trade. Or a disaster. Only time will tell.")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /portfolio
    # ══════════════════════════════════════════════
    @app_commands.command(name="portfolio", description="View your stock portfolio and unrealized P&L.")
    async def portfolio(self, interaction: discord.Interaction, member: discord.Member = None):
        target = member or interaction.user
        port   = get_portfolio(target.id)
        stocks = load_stocks()

        if not port:
            return await interaction.response.send_message(
                embed=discord.Embed(
                    description=f"📂 {target.display_name} has no stock holdings. Use `/buystock` to get started.",
                    color=discord.Color.greyple()
                )
            )

        total_value = 0
        total_cost  = 0
        lines = []

        for symbol, holding in port.items():
            s = stocks.get(symbol)
            if not s:
                continue
            cur_price  = s["price"]
            avg_cost   = holding["avg_cost"]
            shares     = holding["shares"]
            cur_value  = cur_price * shares
            cost_basis = avg_cost * shares
            pnl        = cur_value - cost_basis
            pnl_pct    = (pnl / cost_basis * 100) if cost_basis > 0 else 0
            pnl_emoji  = "🟢" if pnl >= 0 else "🔴"
            sign       = "+" if pnl >= 0 else ""

            total_value += cur_value
            total_cost  += cost_basis

            lines.append(
                f"{s['emoji']} **{symbol}** — {shares:,} shares\n"
                f"  Avg: `{fmt_price(avg_cost)}` → Now: `{fmt_price(cur_price)}` 💎\n"
                f"  Value: `{cur_value:,.0f} 💎` {pnl_emoji} `{sign}{pnl:,.0f}` ({sign}{pnl_pct:.1f}%)\n"
                f"  `{sparkline(s['history'])}`"
            )

        total_pnl     = total_value - total_cost
        total_pnl_pct = (total_pnl / total_cost * 100) if total_cost > 0 else 0
        sign = "+" if total_pnl >= 0 else ""

        embed = discord.Embed(
            title=f"📂  {target.display_name}'s Portfolio",
            description="\n\n".join(lines),
            color=discord.Color.green() if total_pnl >= 0 else discord.Color.red(),
            timestamp=datetime.utcnow()
        )
        embed.add_field(name="💼 Portfolio Value", value=f"{total_value:,.0f} 💎", inline=True)
        embed.add_field(name=f"{'🟢' if total_pnl>=0 else '🔴'} Total P&L",
                        value=f"{sign}{total_pnl:,.0f} 💎 ({sign}{total_pnl_pct:.1f}%)", inline=True)
        embed.add_field(name="💰 Cash Balance",    value=f"{get_balance(target.id):,} 💎", inline=True)
        embed.set_thumbnail(url=target.display_avatar.url)
        embed.set_footer(text="P&L is unrealized until you sell.")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /stockleaders  — richest portfolios
    # ══════════════════════════════════════════════
    @app_commands.command(name="stockleaders", description="Top investors ranked by portfolio value.")
    async def stockleaders(self, interaction: discord.Interaction):
        ports  = load_portfolios()
        stocks = load_stocks()

        rankings = []
        for uid, port in ports.items():
            total = sum(
                stocks.get(sym, {}).get("price", 0) * h["shares"]
                for sym, h in port.items()
            )
            rankings.append((uid, total))

        rankings.sort(key=lambda x: x[1], reverse=True)
        top = rankings[:10]

        medals = ["🥇", "🥈", "🥉"] + ["🏅"] * 7
        lines = []
        for i, (uid, val) in enumerate(top):
            lines.append(f"{medals[i]} <@{uid}> — **{val:,.0f} 💎**")

        embed = discord.Embed(
            title="🏆  Top Investors — Portfolio Value",
            description="\n".join(lines) if lines else "No portfolios yet.",
            color=discord.Color.gold()
        )
        embed.set_footer(text="Portfolio value doesn't include cash balance.")
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /addstock  — admin: add a custom ticker
    # ══════════════════════════════════════════════
    @app_commands.command(name="addstock", description="[Admin] Add a custom meme stock ticker.")
    @app_commands.describe(
        symbol="Ticker symbol (e.g. $TRITI)",
        name="Full company name",
        emoji="Emoji icon",
        price="Starting price in 💎",
        volatility="Volatility 0.05–0.99 (higher = wilder)",
        desc="Short description",
        image_url="Optional image/gif URL for the coin",
        shares="Total shares available (default 10000)"
    )
    async def addstock(
        self,
        interaction: discord.Interaction,
        symbol: str,
        name: str,
        emoji: str,
        price: float,
        volatility: float,
        desc: str,
        image_url: str = "",
        shares: int = 10000,
    ):
        if interaction.user.id != SUPERUSER_ID and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)

        symbol = symbol.upper()
        if not symbol.startswith("$"):
            symbol = "$" + symbol

        volatility = max(0.05, min(0.99, volatility))
        stocks = load_stocks()
        if symbol in stocks:
            return await interaction.response.send_message(f"❌ `{symbol}` already exists.", ephemeral=True)

        stocks[symbol] = {
            "name": name,
            "emoji": emoji,
            "price": round(price, 2),
            "history": [round(price, 2)],
            "volatility": round(volatility, 2),
            "image_url": image_url,
            "desc": desc,
            "total_shares": shares,
            "shares_available": shares,
        }
        save_stocks(stocks)

        embed = discord.Embed(
            title=f"✅  New Stock Listed: {symbol}",
            description=f"{emoji} **{name}**\n{desc}",
            color=discord.Color.blurple()
        )
        embed.add_field(name="💰 IPO Price",   value=f"{price:,.2f} 💎", inline=True)
        embed.add_field(name="💹 Volatility",  value=f"{int(volatility*100)}%",  inline=True)
        embed.add_field(name="📦 Shares",      value=f"{shares:,}",      inline=True)
        if image_url:
            embed.set_thumbnail(url=image_url)
        await interaction.response.send_message(embed=embed)

    # ══════════════════════════════════════════════
    #  /removestock  — admin
    # ══════════════════════════════════════════════
    @app_commands.command(name="removestock", description="[Admin] Delist a stock from the exchange.")
    async def removestock(self, interaction: discord.Interaction, symbol: str):
        if interaction.user.id != SUPERUSER_ID and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        symbol = symbol.upper()
        if not symbol.startswith("$"):
            symbol = "$" + symbol
        stocks = load_stocks()
        if symbol not in stocks:
            return await interaction.response.send_message(f"❌ `{symbol}` not found.", ephemeral=True)
        del stocks[symbol]
        save_stocks(stocks)
        await interaction.response.send_message(f"🗑️ `{symbol}` delisted.", ephemeral=True)

    # ══════════════════════════════════════════════
    #  /setmarketchannel  — admin
    # ══════════════════════════════════════════════
    @app_commands.command(name="setmarketchannel", description="[Admin] Set the channel for market event announcements.")
    async def setmarketchannel(self, interaction: discord.Interaction, channel: discord.TextChannel):
        if interaction.user.id != SUPERUSER_ID and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        self.market_channel_id = channel.id
        config = load_market_config()
        config["market_channel_id"] = channel.id
        save_market_config(config)
        await interaction.response.send_message(f"✅ Market events will broadcast to {channel.mention}.", ephemeral=True)

    # ══════════════════════════════════════════════
    #  /forceevent  — admin / debug
    # ══════════════════════════════════════════════
    @app_commands.command(name="forceevent", description="[Admin] Manually trigger a random market event right now.")
    async def forceevent(self, interaction: discord.Interaction):
        if interaction.user.id != SUPERUSER_ID and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)
        stocks = load_stocks()
        event  = random.choice(MARKET_EVENTS)
        stocks, headline = apply_event(stocks, event)
        save_stocks(stocks)
        is_crash = any(w in headline for w in ["CRASH", "tanks", "dips", "bleed", "bankruptcy", "0.01"])
        append_newslog(headline, is_crash)
        embed = discord.Embed(
            title="🗞️  MANUAL MARKET EVENT",
            description=headline,
            color=discord.Color.red() if is_crash else discord.Color.green()
        )
        await interaction.response.send_message(embed=embed)
        await self._announce_event(headline, stocks, is_crash, use_ai=False)

    # ══════════════════════════════════════════════
    #  /market_ai_run  — admin: trigger an AI-controlled
    #  price move right now, outside the normal 5-min loop.
    # ══════════════════════════════════════════════
    @app_commands.command(name="market_ai_run", description="[Admin] Let the AI market controller move prices right now.")
    @app_commands.describe(announce="Also post the result in the configured market channel?")
    @app_commands.checks.cooldown(1, 20, key=lambda i: i.guild_id)
    async def market_ai_run(self, interaction: discord.Interaction, announce: bool = True):
        if interaction.user.id != SUPERUSER_ID and not interaction.user.guild_permissions.administrator:
            return await interaction.response.send_message("🚫 Admin only.", ephemeral=True)

        if not _GEMINI_KEYS:
            return await interaction.response.send_message(
                "❌ No Gemini API keys configured. Set `GEMINI_KEY_1` (through `GEMINI_KEY_5`) and restart the bot.",
                ephemeral=True
            )

        await interaction.response.defer()

        stocks        = load_stocks()
        market_state  = load_market_state()
        decision      = await ai_market_decision(stocks, market_state)

        if not decision:
            return await interaction.followup.send(
                f"❌ AI market call failed (model `{_GEMINI_MODEL}` didn't return a usable response — "
                f"could be rate-limited or a bad model name). Try again shortly."
            )

        stocks, headline, is_crash, market_state = apply_ai_decision(stocks, decision, market_state)
        save_stocks(stocks)
        save_market_state(market_state)
        append_newslog(headline, is_crash)
        # Don't let the normal loop immediately fire a random event right after this
        self._last_event_tick = self._tick_count

        moved_tickers = [
            str(a.get("ticker", "")).upper()
            for a in decision.get("actions", [])
            if str(a.get("ticker", "")).upper() in stocks
        ]

        embed = discord.Embed(
            title="🤖  AI MARKET CONTROL — Manual Trigger",
            description=headline,
            color=discord.Color.red() if is_crash else discord.Color.green(),
            timestamp=datetime.utcnow()
        )
        if moved_tickers:
            lines = []
            for t in moved_tickers:
                s = stocks[t]
                lines.append(
                    f"{s['emoji']} **{t}** → {fmt_price(s['price'])} 💎  "
                    f"{price_arrow(s['history'])} `{pct_change(s['history'])}`"
                )
            embed.add_field(name="📊 Tickers Moved", value="\n".join(lines), inline=False)
        mood_word = (
            "euphoric" if market_state["sentiment"] > 0.6 else
            "bullish" if market_state["sentiment"] > 0.2 else
            "neutral/choppy" if market_state["sentiment"] >= -0.2 else
            "bearish" if market_state["sentiment"] >= -0.6 else
            "panicked"
        )
        embed.add_field(
            name="🧭 Market Mood",
            value=f"{market_state['sentiment']:+.2f} ({mood_word}, {market_state['streak']}-tick streak)",
            inline=False
        )
        embed.set_footer(text=f"⚡ Manual AI trigger by {interaction.user.display_name} | model: {_GEMINI_MODEL}")

        await interaction.followup.send(embed=embed)

        if announce:
            await self._announce_event(headline, stocks, is_crash, use_ai=True)

    # ══════════════════════════════════════════════
    #  /marketpanel  — launches the web UI via button
    # ══════════════════════════════════════════════
    @app_commands.command(name="marketpanel", description="Open the interactive market dashboard in your browser.")
    async def marketpanel(self, interaction: discord.Interaction):
        token = generate_auth_token(interaction.user.id, interaction.user.display_name)
        personal_url = f"{DASHBOARD_URL}?token={token}"

        embed = discord.Embed(
            title="📊  PCM Interactive Market Dashboard",
            description=(
                "Click the button below to open the **live market panel** in your browser.\n\n"
                "⚠️ **This link is personal — do not share it.** It logs you in automatically (single-use).\n\n"
                "The panel shows real-time charts, your portfolio P&L, and lets you watch prices move."
            ),
            color=discord.Color.from_rgb(0, 255, 153)
        )
        embed.set_footer(text="Link is single-use and personal — don't share it. Run /marketpanel for a new one.")
        view = MarketPanelView(personal_url)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    # ══════════════════════════════════════════════
    #  /resetmarket  — ULTIMATE RESET (superuser only)
    #  Wipes ALL balances, portfolios, newslog.
    #  Resets every stock price to its IPO default.
    #  Requires typing "CONFIRM RESET" to prevent accidents.
    # ══════════════════════════════════════════════
    @app_commands.command(
        name="resetmarket",
        description="[SUPERUSER] Ultimate reset — wipes all balances, portfolios & resets stock prices to IPO."
    )
    @app_commands.describe(
        confirm="Type exactly: CONFIRM RESET",
        starting_balance="💎 each user gets on reset (default 0 = broke)",
        announce="Post a dramatic reset announcement in the market channel?"
    )
    async def resetmarket(
        self,
        interaction: discord.Interaction,
        confirm: str,
        starting_balance: int = 0,
        announce: bool = True,
    ):
        # Superuser-only guard
        if interaction.user.id != SUPERUSER_ID:
            return await interaction.response.send_message(
                "🚫 This command is restricted to the server owner.", ephemeral=True)

        if confirm.strip() != "CONFIRM RESET":
            return await interaction.response.send_message(
                "❌ Safety check failed. You must type exactly: `CONFIRM RESET`", ephemeral=True)

        await interaction.response.defer(ephemeral=True)

        # ── 1. Reset all stock prices to IPO defaults ──────────────────────
        stocks = load_stocks()
        now = datetime.utcnow().isoformat()
        for ticker, s in stocks.items():
            default = DEFAULT_STOCKS.get(ticker)
            ipo_price = default["price"] if default else s.get("history", [s["price"]])[0]
            s["price"]            = ipo_price
            s["history"]          = [ipo_price]
            s["timestamps"]       = [now]
            s["shares_available"] = s.get("total_shares", 10000)
            s["owners"]           = {}
        save_stocks(stocks)

        # ── 2. Wipe all portfolios ─────────────────────────────────────────
        save_portfolios({})

        # ── 3. Reset economy (balances) ────────────────────────────────────
        econ = load_economy()
        fresh_econ = {}
        for uid, data in econ.items():
            # Preserve username but zero the balance (or give starting_balance)
            fresh_econ[uid] = {
                "username": data.get("username", ""),
                "balance":  starting_balance,
            }
        save_economy(fresh_econ)

        # ── 4. Clear newslog ───────────────────────────────────────────────
        with open(NEWSLOG_FILE, "w") as f:
            json.dump([], f)

        # ── 5. Reset internal tick counters + AI mood state ────────────────
        self._tick_count       = 0
        self._last_event_tick  = 0
        save_market_state(_DEFAULT_MARKET_STATE.copy())

        # ── 6. Log the reset ──────────────────────────────────────────────
        reset_note = (
            f"♻️ **MARKET RESET** by <@{interaction.user.id}> at {datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')} | "
            f"starting balance: {starting_balance:,} 💎"
        )
        append_newslog(reset_note, is_crash=True)

        # ── 7. Optional public announcement ───────────────────────────────
        if announce and self.market_channel_id:
            ch = self.client.get_channel(self.market_channel_id)
            if ch:
                start_line = (
                    f"Every player starts fresh with **{starting_balance:,} 💎**."
                    if starting_balance > 0 else
                    "Every player starts from **zero 💎**. No handouts."
                )
                embed = discord.Embed(
                    title="♻️  MARKET RESET — A NEW ERA BEGINS",
                    description=(
                        "The PCM Meme Stock Exchange has been **wiped clean**.\n\n"
                        "All balances, portfolios, and price history have been reset. "
                        "Every stock returns to its IPO price.\n\n"
                        f"{start_line}\n\n"
                        "**This is your second chance. Don't blow it.**"
                    ),
                    color=discord.Color.from_rgb(255, 80, 80),
                    timestamp=datetime.utcnow()
                )
                embed.add_field(
                    name="📊 IPO Prices Restored",
                    value="\n".join(
                        f"{s['emoji']} **{ticker}** → {fmt_price(s['price'])} 💎"
                        for ticker, s in stocks.items()
                    ),
                    inline=False
                )
                embed.set_footer(text="Use /market to trade. Use /buystock to get in early.")
                await ch.send("@everyone", embed=embed)

        users_reset = len(fresh_econ)
        stocks_reset = len(stocks)
        await interaction.followup.send(
            f"✅ **Market fully reset.**\n"
            f"• **{stocks_reset}** stocks reset to IPO prices\n"
            f"• **{users_reset}** player accounts zeroed (starting balance: {starting_balance:,} 💎)\n"
            f"• Portfolios wiped\n"
            f"• Newslog cleared\n"
            f"• AI market mood reset to neutral\n"
            f"{'• Announcement posted in market channel' if announce and self.market_channel_id else '• (No announcement — market channel not set)'}",
            ephemeral=True
        )




# ══════════════════════════════════════════════════════════════════════════════
#  DISCORD UI VIEWS
# ══════════════════════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════════════════════
#  GIFT STOCK UI
# ══════════════════════════════════════════════════════════════════════════════

class GiftStockSelect(discord.ui.Select):
    def __init__(self, port: dict, stocks: dict):
        options = []
        for sym, h in port.items():
            s = stocks.get(sym, {})
            emoji_str = s.get("emoji", "📈")
            options.append(discord.SelectOption(
                label=f"{sym} — {h['shares']:,} shares",
                value=sym,
                description=f"Current price: {fmt_price(s.get('price', 0))} 💎",
                emoji=emoji_str if len(emoji_str) <= 2 else None,
            ))
        super().__init__(
            placeholder="Choose a stock to gift...",
            min_values=1, max_values=1,
            options=options[:25]  # Discord limit
        )

    async def callback(self, interaction: discord.Interaction):
        self.view.selected_symbol = self.values[0]
        await interaction.response.send_modal(
            GiftAmountModal(self.view.selected_symbol, self.view.sender_id, self.view.recipient, self.view.port)
        )


class GiftStockView(discord.ui.View):
    def __init__(self, sender_id: int, recipient: discord.Member, port: dict, stocks: dict):
        super().__init__(timeout=120)
        self.sender_id = sender_id
        self.recipient = recipient
        self.port = port
        self.selected_symbol = None
        self.add_item(GiftStockSelect(port, stocks))


class GiftAmountModal(discord.ui.Modal, title="Gift Shares"):
    amount_input = discord.ui.TextInput(
        label="How many shares to gift?",
        placeholder="e.g. 10",
        required=True,
        max_length=10
    )

    def __init__(self, symbol: str, sender_id: int, recipient: discord.Member, port: dict):
        super().__init__()
        self.symbol    = symbol
        self.sender_id = sender_id
        self.recipient = recipient
        self.port      = port
        held = port.get(symbol, {}).get("shares", 0)
        self.amount_input.label = f"How many {symbol} shares to gift? (you own {held:,})"

    async def on_submit(self, interaction: discord.Interaction):
        try:
            shares = int(self.amount_input.value.strip())
        except ValueError:
            return await interaction.response.send_message("❌ Enter a valid number.", ephemeral=True)

        if shares <= 0:
            return await interaction.response.send_message("❌ Must be at least 1 share.", ephemeral=True)

        held = self.port.get(self.symbol, {}).get("shares", 0)
        if shares > held:
            return await interaction.response.send_message(
                f"❌ You only own **{held:,}** shares of {self.symbol}.", ephemeral=True)

        # ── Do the transfer directly (no HTTP, no Flask) ──
        from_uid = str(self.sender_id)
        to_uid   = str(self.recipient.id)
        symbol   = self.symbol

        ports        = load_portfolios()
        sender_port  = ports.get(from_uid, {})
        holding      = sender_port.get(symbol, {})
        avg_cost     = holding.get("avg_cost", 0)   # capture before mutating

        # Re-validate against the freshly loaded portfolio (it may have
        # changed since the modal was opened).
        held_now = holding.get("shares", 0)
        if held_now < shares:
            return await interaction.response.send_message(
                f"❌ You only own **{held_now:,}** shares of {symbol} now.", ephemeral=True)

        # Deduct sender
        sender_port[symbol]["shares"] -= shares
        if sender_port[symbol]["shares"] == 0:
            del sender_port[symbol]
        ports[from_uid] = sender_port

        # Credit recipient
        recip_port = ports.get(to_uid, {})
        if symbol not in recip_port:
            recip_port[symbol] = {"shares": 0, "avg_cost": avg_cost}
        existing  = recip_port[symbol]["shares"]
        old_avg   = recip_port[symbol]["avg_cost"]
        new_total = existing + shares
        new_avg   = ((old_avg * existing) + (avg_cost * shares)) / new_total if new_total > 0 else avg_cost
        recip_port[symbol] = {"shares": new_total, "avg_cost": round(new_avg, 4)}
        ports[to_uid] = recip_port

        save_portfolios(ports)

        # Confirm to sender
        embed = discord.Embed(
            title="🎁  Gift Sent!",
            description=f"You gifted **{shares:,} {symbol}** to {self.recipient.mention}!",
            color=discord.Color.purple()
        )
        embed.set_footer(text="No money was exchanged — pure generosity.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

        # Notify recipient
        try:
            notify = discord.Embed(
                title="🎁  You received a gift!",
                description=f"**{interaction.user.display_name}** gifted you **{shares:,} {symbol}** on the PCM Exchange!",
                color=discord.Color.purple()
            )
            await self.recipient.send(embed=notify)
        except Exception:
            pass  # DMs disabled, no big deal


DASHBOARD_URL = f"https://{os.environ.get('REPLIT_DOMAINS', 'localhost').split(',')[0]}/market"

class MarketPanelView(discord.ui.View):
    def __init__(self, dashboard_url: str = DASHBOARD_URL):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(
            label="📊 Open Dashboard",
            style=discord.ButtonStyle.link,
            url=dashboard_url
        ))


class HubPanelView(discord.ui.View):
    def __init__(self, hub_url: str):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(
            label="🏠 Open PCM Central Hub",
            style=discord.ButtonStyle.link,
            url=hub_url
        ))

    @discord.ui.button(label="🔄 Refresh Market", style=discord.ButtonStyle.secondary, custom_id="refresh_market")
    async def refresh_market(self, interaction: discord.Interaction, button: discord.ui.Button):
        stocks = load_stocks()
        embed = discord.Embed(
            title="📊  PCM Meme Stock Exchange — Refreshed",
            color=discord.Color.from_rgb(0, 255, 153),
            timestamp=datetime.utcnow()
        )
        for ticker, s in stocks.items():
            arrow = price_arrow(s["history"])
            chg   = pct_change(s["history"])
            spark = sparkline(s["history"])
            indicator = "🟢" if "+" in chg else ("⬜" if chg == "+0.00%" else "🔴")
            embed.add_field(
                name=f"{s['emoji']}  {ticker}  —  {s['name']}",
                value=(
                    f"{indicator} **{fmt_price(s['price'])} 💎** {arrow}  `{chg}`\n"
                    f"`{spark}`\n*{s['desc']}*"
                ),
                inline=False
            )
        embed.set_footer(text="⚡ Price ticks every 5 min")
        await interaction.response.edit_message(embed=embed, view=MarketPanelView())


# ══════════════════════════════════════════════════════════════════════════════
#  SETUP
# ══════════════════════════════════════════════════════════════════════════════
async def setup(client):
    await client.add_cog(Stocks(client))


# ══════════════════════════════════════════════════════════════════════════════
#  🔐 AUTH ROUTE — paste this into your main.py / app.py Flask routes
#
#  This exposes the token verification endpoint the frontend calls.
#  Make sure `from cogs.stocks import verify_auth_token` is imported there.
#
#  Example for main.py:
#
#  from cogs.stocks import verify_auth_token
#  from flask import request, jsonify
#
#  @app.route("/auth/verify", methods=["POST"])
#  def auth_verify():
#      data = request.get_json(force=True)
#      token = data.get("token", "").strip()
#      if not token:
#          return jsonify({"ok": False, "error": "No token provided"}), 400
#      result = verify_auth_token(token)
#      if result is None:
#          return jsonify({"ok": False, "error": "Invalid or expired token"}), 401
#      return jsonify({"ok": True, "user_id": result["user_id"], "username": result["username"]})
#
# ══════════════════════════════════════════════════════════════════════════════