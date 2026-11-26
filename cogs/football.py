import discord
from discord import app_commands
from discord.ext import commands
import json
import os
import random
import math
from datetime import datetime, timezone
import re
import httpx
import itertools

# ── GEMINI AI KEY POOL ────────────────────────────────────────────────────────
_GEMINI_KEYS = [v for v in (
    os.environ.get("GEMINI_KEY_1",""),
    os.environ.get("GEMINI_KEY_2",""),
    os.environ.get("GEMINI_KEY_3",""),
    os.environ.get("GEMINI_KEY_4",""),
    os.environ.get("GEMINI_KEY_5",""),
) if v]
_GEMINI_KEY_CYCLE = itertools.cycle(_GEMINI_KEYS) if _GEMINI_KEYS else None
_GEMINI_MODEL     = "gemini-3.1-flash-lite"
_GEMINI_API_BASE  = "https://generativelanguage.googleapis.com/v1beta/models"

def _next_gemini_key() -> str | None:
    if _GEMINI_KEY_CYCLE is None:
        return None
    return next(_GEMINI_KEY_CYCLE)

def call_football_gemini(prompt: str, system_prompt: str = None, json_mode: bool = True, max_tokens: int = 3000) -> str:
    """Direct sync Gemini call using httpx and GEMINI_KEY_1...5 secrets pool."""
    if not _GEMINI_KEYS:
        raise ValueError("No Gemini keys found in environment (GEMINI_KEY_1 ... GEMINI_KEY_5)")

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.85,
            "maxOutputTokens": max_tokens,
        },
    }
    if json_mode:
        payload["generationConfig"]["responseMimeType"] = "application/json"
    if system_prompt:
        payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

    last_err = None
    attempts = min(3, len(_GEMINI_KEYS))
    for _ in range(attempts):
        key = _next_gemini_key()
        url = f"{_GEMINI_API_BASE}/{_GEMINI_MODEL}:generateContent?key={key}"
        try:
            with httpx.Client(timeout=30.0) as client:
                r = client.post(url, json=payload)
                r.raise_for_status()
                data = r.json()
                text = data["candidates"][0]["content"]["parts"][0]["text"]
                return text.strip()
        except Exception as e:
            last_err = e
            print(f"[Football AI] Gemini call failed ({key[:8] if key else '?'}...): {e}")
            continue

    raise RuntimeError(f"All Gemini key attempts failed. Last error: {last_err}")

# ═══════════════════════════════════════════════════════════════════════════
#  ⚽  PCM FOOTBALL CLUB  —  football.py
# ═══════════════════════════════════════════════════════════════════════════

FOOTBALL_FILE = "football.json"        # per-guild tournament state
FOOTBALL_PLAYERS_FILE = "football_players.json"  # admin-added custom players
ECONOMY_FILE  = "economy.json"          # shared 💎 wallet
SUPERUSER_ID  = 823861966664892417
POOL_CACHE_FILE = "football_pool_cache.json"

# ── TUNING ──
STARTING_BUDGET   = 50_000     # budget seeded per club
SQUAD_SIZE        = 11         # players a team fields
DRAFT_POOL_MULT   = 4          # pool size = teams * SQUAD_SIZE * mult
BOT_DIFFICULTY    = 1.00       # bots match average rating

# Match cash rewards
REWARD_WIN        = 3_000
REWARD_DRAW       = 1_200
REWARD_LOSS       = 400
BONUS_ADVANCE     = 8_000
BONUS_CHAMPION    = 50_000
BONUS_RUNNER_UP   = 20_000

POSITIONS = ["GK", "DEF", "MID", "FWD"]
FORMATION = {"GK": 1, "DEF": 4, "MID": 4, "FWD": 2}

FIRST_NAMES = [
    "Leo", "Cris", "Kyle", "Mo", "Kevin", "Luka", "Erling", "Vini", "Jude", "Harry",
    "Sadio", "Bruno", "Phil", "Trent", "Marcus", "Diogo", "Pedri", "Gavi", "Rafa", "Joao",
    "Toni", "Karim", "Robert", "Heung", "Bukayo", "Declan", "Jamal", "Florian", "Victor", "Khvicha",
]
LAST_NAMES = [
    "Silva", "Santos", "Fernandez", "Mbappe", "Haaland", "Bellingham", "Foden", "Saka", "Rice", "Kane",
    "Vinicius", "Rodri", "Modric", "Benzema", "Lewa", "Son", "Wirtz", "Osimhen", "Kvara", "Musiala",
    "Diaz", "Felix", "Leao", "Vlahovic", "Gakpo", "Nunez", "Martinez", "Gonzalez", "Kroos", "Pulisic",
]

BOT_TEAM_NAMES = [
    "FC Silicon", "Atletico Botnico", "Real Random", "Bayern Binary", "Inter Logic",
    "AC Algorithm", "Sporting Sim", "Dynamo Data", "Galactico AI", "Sevilla Synth",
    "Borussia Bot", "Napoli Neural",
]

def migrate_old_football_data(state: dict) -> dict:
    if not isinstance(state, dict):
        return {"clubs": {}, "leagues": {}, "challenges": [], "offers": []}
    if "clubs" in state and "leagues" in state:
        return state

    migrated = {
        "clubs": {},
        "leagues": {},
        "challenges": state.get("challenges", []),
        "offers": state.get("offers", [])
    }

    if "phase" in state:
        league_id = "lg_default"
        teams_list = state.get("teams", [])

        league = {
            "id": league_id,
            "name": "Default Friends League",
            "creator_id": "superuser",
            "phase": state.get("phase", "registration"),
            "registration_open": state.get("registration_open", True),
            "friend_slots": state.get("friend_slots", 4),
            "total_teams": state.get("total_teams", 8),
            "season": state.get("season", 1),
            "created_at": state.get("created_at", datetime.utcnow().isoformat()),
            "teams": [],
            "groups": state.get("groups", {}),
            "group_fixtures": state.get("group_fixtures", []),
            "group_round": state.get("group_round", 0),
            "knockout": state.get("knockout", []),
            "knockout_round_index": state.get("knockout_round_index", 0),
            "champion": state.get("champion", None),
            "market": state.get("market", [])
        }

        for t in teams_list:
            if not isinstance(t, dict):
                continue
            is_bot = t.get("is_bot", False)
            owner_id = t.get("owner_id")
            if is_bot or not owner_id:
                league["teams"].append(t)
            else:
                club_id = f"{owner_id}_league_{league_id}"
                club = {
                    "id": club_id,
                    "mode": "league",
                    "league_id": league_id,
                    "name": t.get("name", "Unknown FC"),
                    "owner_id": str(owner_id),
                    "budget": t.get("budget", STARTING_BUDGET),
                    "players": t.get("players", []),
                    "stats": t.get("stats", {"P": 0, "W": 0, "D": 0, "L": 0, "GF": 0, "GA": 0, "Pts": 0}),
                    "personal_pool": [],
                    "tactics": {
                        "formation": "4-3-3",
                        "mentality": "balanced",
                        "tempo": "normal",
                        "width": "normal",
                        "press": "medium",
                        "positions": [],
                        "presets": {},
                        "ai_chat_history": []
                    }
                }
                migrated["clubs"][club_id] = club
                league["teams"].append(club_id)

        migrated["leagues"][league_id] = league

    return migrated

# ── POOL CACHE HELPERS ──
def load_pool_cache() -> dict:
    if not os.path.exists(POOL_CACHE_FILE):
        return {}
    try:
        with open(POOL_CACHE_FILE) as f:
            return json.load(f)
    except Exception:
        return {}

def save_pool_cache(cache: dict):
    try:
        with open(POOL_CACHE_FILE, "w") as f:
            json.dump(cache, f, indent=4)
    except Exception as e:
        print(f"Failed to save pool cache: {e}")

# ── FILE HELPERS ──
def load_football() -> dict:
    if not os.path.exists(FOOTBALL_FILE):
        return {}
    try:
        with open(FOOTBALL_FILE) as f:
            data = json.load(f)
            for gid, state in list(data.items()):
                if isinstance(state, dict):
                    data[gid] = migrate_old_football_data(state)
            return data
    except Exception:
        return {}

def save_football(data: dict):
    try:
        with open(FOOTBALL_FILE, "w") as f:
            json.dump(data, f, indent=4)
    except Exception as e:
        print(f"Failed to persist football state: {e}")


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


# ──────────────────────────────────────────────────────────────────────
#  CUSTOM (ADMIN-ADDED) PLAYERS — persisted, injected into every new pool
# ──────────────────────────────────────────────────────────────────────
def load_custom_players() -> list:
    if not os.path.exists(FOOTBALL_PLAYERS_FILE):
        return []
    try:
        with open(FOOTBALL_PLAYERS_FILE) as f:
            data = json.load(f)
            return data if isinstance(data, list) else []
    except Exception:
        return []

def save_custom_players(players: list):
    try:
        with open(FOOTBALL_PLAYERS_FILE, "w") as f:
            json.dump(players, f, indent=4)
    except Exception as e:
        print(f"Failed to persist custom players: {e}")


# ─────────────────────────────────────────────────────────────────────
#  PROCEDURAL PLAYER GENERATION
# ─────────────────────────────────────────────────────────────────────
def _bell_rating(rng: random.Random) -> int:
    """Rating 10-99 on a bell curve so elite 90+ players are very rare."""
    r = int(round(rng.gauss(62, 12)))
    return max(10, min(99, r))

def generate_player(pid: int, rng: random.Random) -> dict:
    return {
        "id": pid,
        "name": f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}",
        "age": rng.randint(17, 36),
        "pos": rng.choice(POSITIONS),
        "ovr": _bell_rating(rng),
        "custom": False,
        "flavor": "Procedurally scouted prospect."
    }

def generate_ai_player_pool(seed: str, count: int) -> list:
    """Generate a player pool. Check cache first, then try Gemini, then fallback to procedural."""
    cache = load_pool_cache()
    if seed in cache:
        cached_pool = cache[seed]
        rng = random.Random(seed)
        for i, p in enumerate(cached_pool):
            p["ovr"] = _bell_rating(rng)
            p["id"] = i + 1
        return cached_pool

    pool_data = []
    gemini_failed = False
    try:
        prompt = (
            f"Generate exactly {count} fictional, highly flavorful football (soccer) players. "
            "Return a JSON array of objects. Each object MUST have these keys: "
            "'name' (a fun/creative fictional name or pun on real players, e.g. 'Lionel Messy', 'Kylian Mbotpe'), "
            "'age' (an integer between 17 and 36), "
            "'pos' (one of 'GK', 'DEF', 'MID', 'FWD'), "
            "'flavor' (a one-sentence funny or flavorful description highlighting their playstyle/personality). "
            "Make sure the positions are somewhat balanced (e.g. roughly 5-10 GK, 15 DEF, 15 MID, 10-15 FWD). "
            "Do not include any wrapper text, markdown formatting or markdown code blocks - return ONLY the raw JSON array."
        )

        res_text = call_football_gemini(
            prompt=prompt,
            system_prompt="You are a creative football manager game assistant. You generate funny, pun-filled, and flavorful football players in JSON format.",
            json_mode=True,
            max_tokens=3000
        )
        players_list = json.loads(res_text)
        if isinstance(players_list, list) and len(players_list) > 0:
            for p in players_list:
                name = str(p.get("name", "")).strip()[:40]
                age = int(p.get("age", 24))
                pos = str(p.get("pos", "MID")).upper().strip()
                if pos not in POSITIONS:
                    pos = "MID"
                flavor = str(p.get("flavor", "")).strip()[:120]
                pool_data.append({
                    "name": name,
                    "age": max(17, min(36, age)),
                    "pos": pos,
                    "flavor": flavor
                })
        if len(pool_data) < count // 2:
            raise ValueError("Too few players returned")
    except Exception as e:
        print(f"[football] Gemini pool generation failed: {e}. Falling back to procedural.")
        gemini_failed = True

    if gemini_failed or not pool_data:
        rng = random.Random(seed)
        pool_data = []
        for i in range(count):
            name = f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}"
            age = rng.randint(17, 36)
            pos = rng.choice(POSITIONS)
            flavor = "Procedurally scouted prospect."
            pool_data.append({
                "name": name,
                "age": age,
                "pos": pos,
                "flavor": flavor
            })

    gks = [p for p in pool_data if p["pos"] == "GK"]
    needed_gk = max(3, count // 10)
    if len(gks) < needed_gk:
        gk_converted = 0
        for p in pool_data:
            if p["pos"] != "GK":
                p["pos"] = "GK"
                gk_converted += 1
                if len(gks) + gk_converted >= needed_gk:
                    break

    if len(pool_data) > count:
        pool_data = pool_data[:count]
    elif len(pool_data) < count:
        rng = random.Random(seed)
        while len(pool_data) < count:
            pool_data.append({
                "name": f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}",
                "age": rng.randint(17, 36),
                "pos": rng.choice(POSITIONS),
                "flavor": "Procedurally scouted prospect."
            })

    rng = random.Random(seed)
    custom_players = load_custom_players()
    custom_injected = []
    for cp in sorted(custom_players, key=lambda p: (p.get("name", ""), p.get("ovr", 0))):
        custom_injected.append({
            "name": cp.get("name", "Custom Player"),
            "age": cp.get("age", 24),
            "pos": cp.get("pos", "MID"),
            "flavor": cp.get("flavor", "Custom player legend."),
            "custom": True
        })

    final_players = custom_injected + [p for p in pool_data if p.get("name") not in [cp["name"] for cp in custom_injected]]
    final_players = final_players[:count]

    for i, p in enumerate(final_players):
        p["id"] = i + 1
        if p.get("custom"):
            matching_catalog = next((cp for cp in custom_players if cp.get("name") == p["name"]), None)
            p["ovr"] = matching_catalog.get("ovr", 70) if matching_catalog else _bell_rating(rng)
        else:
            p["ovr"] = _bell_rating(rng)
            p["custom"] = False

    final_players.sort(key=lambda p: p["ovr"], reverse=True)
    for i, p in enumerate(final_players):
        p["id"] = i + 1

    cache[seed] = final_players
    save_pool_cache(cache)
    return final_players

def generate_pool(size: int, seed=None) -> list:
    """Helper bridge for player pool generation."""
    return generate_ai_player_pool(seed or f"league-{random.randint(1000,9999)}", size)


# ─────────────────────────────────────────────────────────────────────
#  TEAM RATING + MATCH SIMULATION
# ─────────────────────────────────────────────────────────────────────
def squad_rating(players: list) -> int:
    """Mean overall of the best SQUAD_SIZE players."""
    if not players:
        return 0
    best = sorted(players, key=lambda p: p["ovr"], reverse=True)[:SQUAD_SIZE]
    return int(round(sum(p["ovr"] for p in best) / len(best)))

def top_attackers(players: list, n: int = 4) -> list:
    """Most likely scorers: bias toward FWD/MID and high rating."""
    weighted = []
    for p in players:
        w = p["ovr"]
        if p["pos"] == "FWD":
            w *= 2.2
        elif p["pos"] == "MID":
            w *= 1.3
        elif p["pos"] == "DEF":
            w *= 0.4
        else:
            w *= 0.05
        weighted.append((p, w))
    return weighted

def pick_scorer(players: list):
    weighted = top_attackers(players)
    if not weighted:
        return None
    total = sum(w for _, w in weighted)
    if total <= 0:
        return random.choice(players) if players else None
    r = random.uniform(0, total)
    upto = 0
    for p, w in weighted:
        upto += w
        if upto >= r:
            return p
    return weighted[-1][0]

def get_tactics_modifiers(tactics: dict) -> tuple[float, float]:
    """Returns (attack_mod, defense_mod) where positive means better."""
    if not tactics:
        return 1.0, 1.0

    formation = tactics.get("formation", "4-4-2")
    mentality = tactics.get("mentality", "balanced")
    tempo = tactics.get("tempo", "normal")
    press = tactics.get("press", "medium")

    att = 1.0
    dfn = 1.0

    if mentality == "attacking":
        att *= 1.20
        dfn *= 0.85
    elif mentality == "defensive":
        att *= 0.85
        dfn *= 1.20

    if formation == "3-4-3":
        att *= 1.10
        dfn *= 0.90
    elif formation == "3-5-2":
        att *= 1.05
        dfn *= 1.05
    elif formation == "4-2-3-1":
        att *= 0.95
        dfn *= 1.10
    elif formation in ("5-4-1", "5-3-2", "5-2-3"):
        att *= 0.80
        dfn *= 1.25

    if tempo == "fast":
        att *= 1.05
        dfn *= 0.95
    elif tempo == "slow":
        att *= 0.95
        dfn *= 1.05

    if press == "high":
        att *= 1.05
        dfn *= 1.02
    elif press == "low":
        att *= 0.95
        dfn *= 0.98

    return att, dfn

def simulate_match(team_a: dict, team_b: dict) -> dict:
    """Simulate a single match. Returns score + scorer ids for each side.

    Tactics apply modifiers to base expectations, with OVR still dominant.
    """
    ra = squad_rating(team_a.get("players", []))
    rb = squad_rating(team_b.get("players", []))

    diff = (ra - rb) / 100.0
    xg_a = max(0.15, 1.4 + diff * 2.0)
    xg_b = max(0.15, 1.4 - diff * 2.0)

    # Apply tactics swing (up to ±15-20%)
    att_a, def_a = get_tactics_modifiers(team_a.get("tactics", {}))
    att_b, def_b = get_tactics_modifiers(team_b.get("tactics", {}))

    xg_a = max(0.15, xg_a * att_a / def_b)
    xg_b = max(0.15, xg_b * att_b / def_a)

    def poisson(lam: float) -> int:
        l = math.exp(-lam)
        k = 0
        p = 1.0
        while True:
            k += 1
            p *= random.random()
            if p <= l:
                return k - 1

    goals_a = min(7, poisson(xg_a))
    goals_b = min(7, poisson(xg_b))

    scorers_a = [s["id"] for s in (pick_scorer(team_a.get("players", [])) for _ in range(goals_a)) if s]
    scorers_b = [s["id"] for s in (pick_scorer(team_b.get("players", [])) for _ in range(goals_b)) if s]
    return {"a": goals_a, "b": goals_b, "scorers_a": scorers_a, "scorers_b": scorers_b}


# ─────────────────────────────────────────────────────────────────────
#  TOURNAMENT STRUCTURE HELPERS
# ─────────────────────────────────────────────────────────────────────
def _registration_open(t: dict) -> bool:
    """Whether new friends can currently join. Defaults to the old
    phase-locked behavior for tournaments saved before this flag existed,
    but an admin can override it independently of `phase` via
    /football reopenregistration and /football closeregistration."""
    if "registration_open" in t:
        return bool(t["registration_open"])
    return t.get("phase") == "registration"

def _new_team(team_id: str, name: str, is_bot: bool, owner_id=None) -> dict:
    return {
        "id": team_id,
        "name": name,
        "is_bot": is_bot,
        "owner_id": owner_id,        # discord user id (str) for friend teams
        "players": [],
        "budget": STARTING_BUDGET,
        "stats": {"P": 0, "W": 0, "D": 0, "L": 0, "GF": 0, "GA": 0, "Pts": 0},
    }

def _round_robin(team_ids: list) -> list:
    """Single round-robin fixtures (everyone plays everyone once)."""
    ids = list(team_ids)
    if len(ids) % 2:
        ids.append(None)  # bye marker
    n = len(ids)
    rounds = []
    for _ in range(n - 1):
        pairs = []
        for i in range(n // 2):
            a, b = ids[i], ids[n - 1 - i]
            if a is not None and b is not None:
                pairs.append([a, b])
        rounds.append(pairs)
        ids.insert(1, ids.pop())  # rotate
    return rounds

def _balanced_groups(team_ids: list, group_size: int = 4) -> dict:
    shuffled = list(team_ids)
    random.shuffle(shuffled)
    num_groups = max(1, math.ceil(len(shuffled) / group_size))
    groups = {}
    for i in range(num_groups):
        label = chr(ord("A") + i)
        groups[label] = []
    # Snake-distribute so groups stay balanced in count.
    gi = 0
    direction = 1
    labels = list(groups.keys())
    for tid in shuffled:
        groups[labels[gi]].append(tid)
        gi += direction
        if gi == len(labels):
            gi = len(labels) - 1
            direction = -1
        elif gi < 0:
            gi = 0
            direction = 1
    return groups


# ═══════════════════════════════════════════════════════════════════════════
#  WEB STATE (read by football.ts / football.html)
# ═══════════════════════════════════════════════════════════════════════════
# ═══════════════════════════════════════════════════════════════════════════
#  WEB ACTIONS AND ROUTING CONTROLLERS
# ═══════════════════════════════════════════════════════════════════════════
def _web_market_price(player: dict) -> int:
    """Price scales steeply with rating."""
    return int(200 * (player["ovr"] ** 1.6) / 50)

def _web_round_name(num_matches: int) -> str:
    return {1: "Final", 2: "Semifinals", 4: "Quarterfinals", 8: "Round of 16"}.get(
        num_matches, f"Round ({num_matches} ties)"
    )

def get_league_teams(t_guild: dict, league: dict) -> list:
    """Returns a list of complete team dictionaries (bot dicts and human club dicts)."""
    teams = []
    for team_ref in league.get("teams", []):
        if isinstance(team_ref, dict):
            teams.append(team_ref)
        elif isinstance(team_ref, str):
            club = t_guild.get("clubs", {}).get(team_ref)
            if club:
                teams.append(club)
    return teams

def format_league_state(t_guild: dict, league: dict, user_id: str) -> dict:
    by_id = {}
    for team_ref in league.get("teams", []):
        if isinstance(team_ref, dict):
            by_id[team_ref["id"]] = team_ref
        elif isinstance(team_ref, str):
            club = t_guild.get("clubs", {}).get(team_ref)
            if club:
                by_id[team_ref] = {
                    "id": club["id"],
                    "name": club["name"],
                    "is_bot": False,
                    "owner_id": club["owner_id"],
                    "players": club["players"],
                    "budget": club["budget"],
                    "stats": club["stats"]
                }

    tables = {}
    for label, ids in (league.get("groups") or {}).items():
        teams = [by_id[i] for i in ids if i in by_id]
        standing = sorted(
            teams,
            key=lambda tm: (tm["stats"].get("Pts", 0), tm["stats"].get("GF", 0) - tm["stats"].get("GA", 0), tm["stats"].get("GF", 0)),
            reverse=True
        )
        rows = []
        for pos, tm in enumerate(standing, 1):
            s = tm["stats"]
            rows.append({
                "pos": pos,
                "name": tm["name"],
                "is_bot": tm.get("is_bot", False),
                "P": s.get("P", 0),
                "W": s.get("W", 0),
                "D": s.get("D", 0),
                "L": s.get("L", 0),
                "GD": s.get("GF", 0) - s.get("GA", 0),
                "Pts": s.get("Pts", 0)
            })
        tables[label] = rows

    def name_of(tid):
        tm = by_id.get(tid)
        return tm["name"] if tm else "?"

    bracket = []
    for rnd in league.get("knockout", []):
        ties = []
        for m in rnd:
            tie = {"a": name_of(m["a"]), "b": name_of(m["b"]), "played": bool(m["played"])}
            if m["played"] and m.get("result"):
                res = m["result"]
                tie["score"] = f"{res['a']}–{res['b']}"
                tie["winner"] = name_of(res.get("winner"))
            ties.append(tie)
        bracket.append({"name": _web_round_name(len(rnd)), "ties": ties})

    tally = {}
    def add(ids):
        for pid in ids:
            tally[pid] = tally.get(pid, 0) + 1

    for f in league.get("group_fixtures", []):
        if f["played"] and f.get("result"):
            add(f["result"].get("scorers_a", []))
            add(f["result"].get("scorers_b", []))
    for rnd in league.get("knockout", []):
        for m in rnd:
            if m["played"] and m.get("result"):
                add(m["result"].get("scorers_a", []))
                add(m["result"].get("scorers_b", []))

    lookup = {}
    for tid, tm in by_id.items():
        for p in tm.get("players", []):
            lookup[p["id"]] = (p["name"], tm["name"])
    ranked = sorted(tally.items(), key=lambda kv: kv[1], reverse=True)[:15]
    scorers = [{"name": lookup.get(pid, ("Unknown", "?"))[0],
                "team": lookup.get(pid, ("Unknown", "?"))[1],
                "goals": goals} for pid, goals in ranked]

    friend_teams = [tm for tm in by_id.values() if not tm.get("is_bot")]
    friend_count = len(friend_teams)

    champ_name = name_of(league.get("champion")) if league.get("champion") else None

    return {
        "id": league["id"],
        "name": league["name"],
        "phase": league["phase"],
        "creator_id": league["creator_id"],
        "total_teams": league["total_teams"],
        "friend_slots": league["friend_slots"],
        "friend_count": friend_count,
        "champion": champ_name,
        "tables": tables,
        "bracket": bracket,
        "scorers": scorers,
        "market": [{
            "id": p["id"], "name": p["name"], "pos": p["pos"],
            "ovr": p["ovr"], "age": p["age"], "price": _web_market_price(p)
        } for p in league.get("market", [])[:25]]
    }

def get_formatted_offers(t: dict, user_id: str) -> tuple[list, list]:
    offers_in = []
    offers_out = []

    players_lookup = {}
    clubs_lookup = t.get("clubs", {})
    for cid, c in clubs_lookup.items():
        for p in c.get("players", []):
            players_lookup[p["id"]] = p

    uid = str(user_id)
    for o in t.setdefault("offers", []):
        pid = o["player_id"]
        player = players_lookup.get(pid)
        pname = player["name"] if player else f"player #{pid}"

        frm_club = clubs_lookup.get(o["from_team"])
        to_club = clubs_lookup.get(o["to_team"])

        offer_fmt = {
            "id": o["id"],
            "player_id": pid,
            "player_name": pname,
            "amount": o["amount"],
            "from_team": frm_club["name"] if frm_club else "?",
            "to_team": to_club["name"] if to_club else "?"
        }

        if str(o.get("to_user")) == uid:
            offers_in.append(offer_fmt)
        if str(o.get("from_user")) == uid:
            offers_out.append(offer_fmt)

    return offers_in, offers_out

def web_state(guild_id: str, user_id: str = "", active_club_id: str = None) -> dict:
    try:
        return _web_state_impl(guild_id, user_id, active_club_id)
    except Exception as e:
        import traceback
        print(f"[football] web_state error for guild {guild_id}: {e}")
        traceback.print_exc()
        return {"ok": False, "error": f"Server error: {e}", "exists": False}


def _web_state_impl(guild_id: str, user_id: str = "", active_club_id: str = None) -> dict:
    data = load_football()
    t = data.setdefault(str(guild_id), {"clubs": {}, "leagues": {}, "challenges": [], "offers": []})

    user_clubs = {}
    for cid, club in t.setdefault("clubs", {}).items():
        if club.get("owner_id") == str(user_id):
            user_clubs[cid] = club

    if active_club_id and active_club_id in t["clubs"] and t["clubs"][active_club_id].get("owner_id") == str(user_id):
        act_cid = active_club_id
    else:
        career_cid = f"{user_id}_career"
        if career_cid in user_clubs:
            act_cid = career_cid
        elif user_clubs:
            act_cid = list(user_clubs.keys())[0]
        else:
            act_cid = None

    active_club = t["clubs"].get(act_cid) if act_cid else None

    active_club_formatted = None
    active_league_formatted = None

    if active_club:
        players = sorted(
            active_club.get("players", []),
            key=lambda p: (POSITIONS.index(p["pos"]) if p["pos"] in POSITIONS else 99, -p.get("ovr", 0))
        )
        active_club_formatted = {
            "id": active_club["id"],
            "name": active_club["name"],
            "mode": active_club["mode"],
            "league_id": active_club.get("league_id"),
            "budget": active_club.get("budget", 0),
            "rating": squad_rating(active_club.get("players", [])),
            "record": active_club.get("stats", {}),
            "players": players,
            "personal_pool": active_club.get("personal_pool", [])[:40],
            "tactics": active_club.setdefault("tactics", {
                "formation": "4-3-3",
                "mentality": "balanced",
                "tempo": "normal",
                "width": "normal",
                "press": "medium",
                "positions": [],
                "presets": {},
                "ai_chat_history": []
            }),
            "ai_ladder_tier": active_club.get("ai_ladder_tier", 1)
        }

        if active_club["mode"] == "career":
            opponents = active_club.setdefault("career_opponents", [])
            all_career_teams = [active_club] + opponents
            table_rows = []
            standing = sorted(
                all_career_teams,
                key=lambda tm: (tm["stats"].get("Pts", 0), tm["stats"].get("GF", 0) - tm["stats"].get("GA", 0), tm["stats"].get("GF", 0)),
                reverse=True
            )
            for pos, tm in enumerate(standing, 1):
                s = tm["stats"]
                table_rows.append({
                    "pos": pos,
                    "name": tm["name"],
                    "is_bot": tm.get("is_bot", False),
                    "P": s.get("P", 0),
                    "W": s.get("W", 0),
                    "D": s.get("D", 0),
                    "L": s.get("L", 0),
                    "GD": s.get("GF", 0) - s.get("GA", 0),
                    "Pts": s.get("Pts", 0)
                })

            active_club_formatted["career_table"] = table_rows
            active_club_formatted["career_fixtures"] = active_club.get("fixtures", [])
            active_club_formatted["current_matchday"] = active_club.get("current_matchday", 0)

            # Seed career market if not seeded
            market = active_club.setdefault("market", [])
            if not market:
                active_club["market"] = active_club.get("personal_pool", [])[:20]
            active_club_formatted["market"] = [{
                "id": p["id"], "name": p["name"], "pos": p["pos"],
                "ovr": p["ovr"], "age": p["age"], "price": _web_market_price(p)
            } for p in active_club.get("market", [])[:25]]

        elif active_club["mode"] == "league":
            lg_id = active_club["league_id"]
            league = t.setdefault("leagues", {}).get(lg_id)
            if league:
                active_league_formatted = format_league_state(t, league, user_id)

    leagues_list = []
    for lid, lg in t.setdefault("leagues", {}).items():
        leagues_list.append({
            "id": lid,
            "name": lg.get("name"),
            "creator_id": lg.get("creator_id"),
            "phase": lg.get("phase"),
            "friend_count": len([tm for tm in lg.get("teams", []) if isinstance(tm, str)]),
            "friend_slots": lg.get("friend_slots", 4)
        })

    challenges_formatted = []
    for ch in t.setdefault("challenges", []):
        if ch.get("from_club").startswith(user_id) or ch.get("to_club").startswith(user_id):
            challenges_formatted.append(ch)

    offers_in, offers_out = get_formatted_offers(t, user_id)

    return {
        "ok": True,
        "exists": True,
        "user_clubs": [{"id": cid, "name": c["name"], "mode": c["mode"]} for cid, c in user_clubs.items()],
        "active_club": active_club_formatted,
        "active_league": active_league_formatted,
        "leagues": leagues_list,
        "challenges": challenges_formatted,
        "offers_in": offers_in,
        "offers_out": offers_out,
        "economy_balance": get_balance(int(user_id)) if str(user_id).isdigit() else 0
    }

def generate_career_opponents(tier: int, seed_prefix: str) -> list:
    """Generates 3 bot opponents for the mini-league at the given tier."""
    rng = random.Random(f"{seed_prefix}-t{tier}")
    opponents = []

    baseline = 50 + tier * 5
    bot_names = rng.sample(BOT_TEAM_NAMES, min(3, len(BOT_TEAM_NAMES)))
    while len(bot_names) < 3:
        bot_names.append(f"AI Rival {len(bot_names)+1}")

    for i, name in enumerate(bot_names):
        bot_id = f"bot_c_{i+1}"
        bot = {
            "id": bot_id,
            "name": name,
            "is_bot": True,
            "players": [],
            "stats": {"P": 0, "W": 0, "D": 0, "L": 0, "GF": 0, "GA": 0, "Pts": 0},
            "tactics": {
                "formation": rng.choice(["4-4-2", "4-3-3", "3-5-2", "4-2-3-1", "3-4-3"]),
                "mentality": rng.choice(["defensive", "balanced", "attacking"]),
                "tempo": rng.choice(["slow", "normal", "fast"]),
                "press": rng.choice(["low", "medium", "high"]),
                "width": rng.choice(["narrow", "normal", "wide"]),
            }
        }
        for p_idx in range(SQUAD_SIZE):
            p_rating = max(10, min(99, int(round(rng.gauss(baseline, 5)))))
            bot["players"].append({
                "id": 1000 + i * 20 + p_idx,
                "name": f"{rng.choice(FIRST_NAMES)} {rng.choice(LAST_NAMES)}",
                "pos": rng.choice(POSITIONS),
                "ovr": p_rating
            })
        opponents.append(bot)
    return opponents

def generate_career_fixtures(club_id: str, opponents: list) -> list:
    """Generates a double round-robin fixture list (6 matchdays) for 4 teams."""
    tids = [club_id] + [bot["id"] for bot in opponents]
    fixtures = [
        {"matchday": 1, "a": tids[0], "b": tids[1], "played": False, "result": None},
        {"matchday": 1, "a": tids[2], "b": tids[3], "played": False, "result": None},

        {"matchday": 2, "a": tids[0], "b": tids[2], "played": False, "result": None},
        {"matchday": 2, "a": tids[3], "b": tids[1], "played": False, "result": None},

        {"matchday": 3, "a": tids[0], "b": tids[3], "played": False, "result": None},
        {"matchday": 3, "a": tids[1], "b": tids[2], "played": False, "result": None},

        {"matchday": 4, "a": tids[1], "b": tids[0], "played": False, "result": None},
        {"matchday": 4, "a": tids[3], "b": tids[2], "played": False, "result": None},

        {"matchday": 5, "a": tids[2], "b": tids[0], "played": False, "result": None},
        {"matchday": 5, "a": tids[1], "b": tids[3], "played": False, "result": None},

        {"matchday": 6, "a": tids[3], "b": tids[0], "played": False, "result": None},
        {"matchday": 6, "a": tids[2], "b": tids[1], "played": False, "result": None},
    ]
    return fixtures

def web_create_career(guild_id: str, user_id: str, username: str, team_name: str) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}

    data = load_football()
    t = data.setdefault(str(guild_id), {"clubs": {}, "leagues": {}, "challenges": [], "offers": []})

    club_id = f"{user_id}_career"
    if club_id in t["clubs"]:
        return {"ok": False, "error": "You already have a Career club in this server."}

    name = (team_name or "").strip()[:40] or f"{username}'s Career FC"

    seed = f"career-{guild_id}-{user_id}-s1"
    pool = generate_ai_player_pool(seed, 40)

    opponents = generate_career_opponents(1, seed)
    fixtures = generate_career_fixtures(club_id, opponents)

    club = {
        "id": club_id,
        "mode": "career",
        "league_id": None,
        "name": name,
        "owner_id": str(user_id),
        "budget": STARTING_BUDGET,
        "players": [],
        "stats": {"P": 0, "W": 0, "D": 0, "L": 0, "GF": 0, "GA": 0, "Pts": 0},
        "personal_pool": pool,
        "tactics": {
            "formation": "4-3-3",
            "mentality": "balanced",
            "tempo": "normal",
            "width": "normal",
            "press": "medium",
            "positions": [],
            "presets": {},
            "ai_chat_history": []
        },
        "ai_ladder_tier": 1,
        "career_opponents": opponents,
        "fixtures": fixtures,
        "current_matchday": 0,
        "market": []
    }

    t["clubs"][club_id] = club
    save_username(int(user_id), username or name)
    data[str(guild_id)] = t
    save_football(data)

    return {"ok": True, "message": f"Career Mode started! Welcome to {name}. Head over to the Hire tab to sign your squad."}

def web_sim_career_match(guild_id: str, user_id: str, active_club_id: str) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}

    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No tournament exists."}

    club = t.get("clubs", {}).get(active_club_id)
    if not club or club.get("owner_id") != str(user_id) or club.get("mode") != "career":
        return {"ok": False, "error": "Invalid career club."}

    if len(club.get("players", [])) < SQUAD_SIZE:
        return {"ok": False, "error": f"You must sign at least {SQUAD_SIZE} players before simulating a match."}

    current_md = club.get("current_matchday", 0) + 1
    if current_md > 6:
        return {"ok": False, "error": "Season complete. Advance or replay the tier."}

    md_fixtures = [f for f in club.get("fixtures", []) if f["matchday"] == current_md]
    if not md_fixtures:
        return {"ok": False, "error": "No fixtures found for this matchday."}

    opponents_lookup = {bot["id"]: bot for bot in club["career_opponents"]}
    opponents_lookup[club["id"]] = club

    lines = []
    for f in md_fixtures:
        team_a = opponents_lookup[f["a"]]
        team_b = opponents_lookup[f["b"]]
        res = simulate_match(team_a, team_b)
        f["played"] = True
        f["result"] = res

        apply_career_result(team_a, team_b, res)

        if f["a"] == club["id"]:
            pay_career_reward(user_id, res["a"], res["b"])
        elif f["b"] == club["id"]:
            pay_career_reward(user_id, res["b"], res["a"])

        lines.append(f"**{team_a['name']}** {res['a']}–{res['b']} **{team_b['name']}**")

    club["current_matchday"] = current_md

    data[str(guild_id)] = t
    save_football(data)

    msg = f"Matchday {current_md} simulated:\n" + "\n".join(lines)
    return {"ok": True, "message": msg}

def apply_career_result(ta: dict, tb: dict, res: dict):
    ta["stats"]["P"] = ta["stats"].get("P", 0) + 1
    tb["stats"]["P"] = tb["stats"].get("P", 0) + 1
    ta["stats"]["GF"] = ta["stats"].get("GF", 0) + res["a"]
    ta["stats"]["GA"] = ta["stats"].get("GA", 0) + res["b"]
    tb["stats"]["GF"] = tb["stats"].get("GF", 0) + res["b"]
    tb["stats"]["GA"] = tb["stats"].get("GA", 0) + res["a"]

    if res["a"] > res["b"]:
        ta["stats"]["W"] = ta["stats"].get("W", 0) + 1
        ta["stats"]["Pts"] = ta["stats"].get("Pts", 0) + 3
        tb["stats"]["L"] = tb["stats"].get("L", 0) + 1
    elif res["a"] < res["b"]:
        tb["stats"]["W"] = tb["stats"].get("W", 0) + 1
        tb["stats"]["Pts"] = tb["stats"].get("Pts", 0) + 3
        ta["stats"]["L"] = ta["stats"].get("L", 0) + 1
    else:
        ta["stats"]["D"] = ta["stats"].get("D", 0) + 1
        ta["stats"]["Pts"] = ta["stats"].get("Pts", 0) + 1
        tb["stats"]["D"] = tb["stats"].get("D", 0) + 1
        tb["stats"]["Pts"] = tb["stats"].get("Pts", 0) + 1

def pay_career_reward(user_id: str, user_goals: int, opp_goals: int):
    if user_goals > opp_goals:
        update_balance(int(user_id), REWARD_WIN)
    elif user_goals < opp_goals:
        update_balance(int(user_id), REWARD_LOSS)
    else:
        update_balance(int(user_id), REWARD_DRAW)

def web_advance_career_tier(guild_id: str, user_id: str, active_club_id: str) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}

    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No tournament exists."}

    club = t.get("clubs", {}).get(active_club_id)
    if not club or club.get("owner_id") != str(user_id) or club.get("mode") != "career":
        return {"ok": False, "error": "Invalid career club."}

    if club.get("current_matchday", 0) < 6:
        return {"ok": False, "error": "Simulate all 6 matches first."}

    all_teams = [club] + club["career_opponents"]
    standing = sorted(
        all_teams,
        key=lambda tm: (tm["stats"].get("Pts", 0), tm["stats"].get("GF", 0) - tm["stats"].get("GA", 0), tm["stats"].get("GF", 0)),
        reverse=True
    )

    if standing[0]["id"] != club["id"]:
        return {"ok": False, "error": "You must finish 1st in the table to advance to the next tier."}

    old_tier = club.setdefault("ai_ladder_tier", 1)
    new_tier = old_tier + 1
    club["ai_ladder_tier"] = new_tier

    update_balance(int(user_id), BONUS_CHAMPION)
    club["stats"] = {"P": 0, "W": 0, "D": 0, "L": 0, "GF": 0, "GA": 0, "Pts": 0}

    seed = f"career-{guild_id}-{user_id}-s{new_tier}"
    opponents = generate_career_opponents(new_tier, seed)
    fixtures = generate_career_fixtures(club["id"], opponents)

    club["career_opponents"] = opponents
    club["fixtures"] = fixtures
    club["current_matchday"] = 0

    data[str(guild_id)] = t
    save_football(data)

    return {"ok": True, "message": f"Congratulations! You won Tier {old_tier} and received {BONUS_CHAMPION:,} 💎! Advanced to Tier {new_tier}."}

def web_replay_career_tier(guild_id: str, user_id: str, active_club_id: str) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}

    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No tournament exists."}

    club = t.get("clubs", {}).get(active_club_id)
    if not club or club.get("owner_id") != str(user_id) or club.get("mode") != "career":
        return {"ok": False, "error": "Invalid career club."}

    if club.get("current_matchday", 0) < 6:
        return {"ok": False, "error": "Simulate all 6 matches first."}

    tier = club.setdefault("ai_ladder_tier", 1)
    club["stats"] = {"P": 0, "W": 0, "D": 0, "L": 0, "GF": 0, "GA": 0, "Pts": 0}
    for bot in club["career_opponents"]:
        bot["stats"] = {"P": 0, "W": 0, "D": 0, "L": 0, "GF": 0, "GA": 0, "Pts": 0}

    fixtures = generate_career_fixtures(club["id"], club["career_opponents"])
    club["fixtures"] = fixtures
    club["current_matchday"] = 0

    data[str(guild_id)] = t
    save_football(data)

    return {"ok": True, "message": f"Tier {tier} restarted. Good luck!"}

def web_save_tactics(guild_id: str, user_id: str, active_club_id: str, formation: str, mentality: str, tempo: str, width: str, press: str, positions: list) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}

    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No state exists."}

    club = t.get("clubs", {}).get(active_club_id)
    if not club or club.get("owner_id") != str(user_id):
        return {"ok": False, "error": "Club not found or not owned by you."}

    if formation not in ("4-4-2", "4-3-3", "3-5-2", "4-2-3-1", "3-4-3"):
        formation = "4-4-2"
    if mentality not in ("defensive", "balanced", "attacking"):
        mentality = "balanced"
    if tempo not in ("slow", "normal", "fast"):
        tempo = "normal"
    if width not in ("narrow", "normal", "wide"):
        width = "normal"
    if press not in ("low", "medium", "high"):
        press = "medium"

    tactics = club.setdefault("tactics", {})
    tactics["formation"] = formation
    tactics["mentality"] = mentality
    tactics["tempo"] = tempo
    tactics["width"] = width
    tactics["press"] = press
    tactics["positions"] = positions or []

    data[str(guild_id)] = t
    save_football(data)
    return {"ok": True, "message": "Tactics saved successfully!"}

def web_ai_tactics(guild_id: str, user_id: str, active_club_id: str, message: str) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}

    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No state exists."}

    club = t.get("clubs", {}).get(active_club_id)
    if not club or club.get("owner_id") != str(user_id):
        return {"ok": False, "error": "Club not found or not owned by you."}

    players_desc = ", ".join([f"{p['name']} ({p['pos']}, OVR {p['ovr']})" for p in club.get("players", [])])
    chat_history = club.setdefault("tactics", {}).setdefault("ai_chat_history", [])

    history_str = ""
    for chat in chat_history[-6:]:
        history_str += f"{chat['role'].capitalize()}: {chat['content']}\n"

    prompt = (
        f"You are the Assistant Manager for the user's football club, '{club['name']}'.\n"
        f"Squad roster: {players_desc}\n\n"
        f"Chat History:\n{history_str}"
        f"User instructions: \"{message}\"\n\n"
        "Provide a tactical recommendation that matches their request and suits their squad composition. "
        "Return a JSON object containing exactly these fields:\n"
        "1. 'formation': Choose one of '4-4-2', '4-3-3', '3-5-2', '4-2-3-1', '3-4-3'.\n"
        "2. 'mentality': Choose one of 'defensive', 'balanced', 'attacking'.\n"
        "3. 'tempo': Choose one of 'slow', 'normal', 'fast'.\n"
        "4. 'width': Choose one of 'narrow', 'normal', 'wide'.\n"
        "5. 'press': Choose one of 'low', 'medium', 'high'.\n"
        "6. 'explanation': A short (1-2 sentences) encouraging response explaining why this configuration fits their request and players.\n\n"
        "Do not include any markdown wrappers or comments. Return only the JSON object."
    )

    try:
        res_text = call_football_gemini(
            prompt=prompt,
            system_prompt="You are a professional football tactics assistant coach. You analyze rosters and user queries to suggest formations and team sliders in JSON format.",
            json_mode=True,
            max_tokens=1000
        )

        match = re.search(r"\{.*\}", res_text, re.DOTALL)
        if match:
            rec = json.loads(match.group(0))
        else:
            rec = json.loads(res_text)

        chat_history.append({"role": "user", "content": message})
        chat_history.append({"role": "assistant", "content": rec.get("explanation", "Suggested tactical settings.")})
        club["tactics"]["ai_chat_history"] = chat_history[-10:]

        data[str(guild_id)] = t
        save_football(data)

        return {"ok": True, "recommendation": rec}
    except Exception as e:
        print(f"[football] AI tactics helper error: {e}")
        return {"ok": False, "error": f"AI was unable to process request: {e}"}

def web_create_league(guild_id: str, user_id: str, username: str, league_name: str, friend_slots: int, total_teams: int) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}

    friend_slots = max(2, min(8, int(friend_slots or 4)))
    total_teams = max(friend_slots, int(total_teams or 8))
    if total_teams % 4 != 0:
        total_teams += (4 - total_teams % 4)

    data = load_football()
    t = data.setdefault(str(guild_id), {"clubs": {}, "leagues": {}, "challenges": [], "offers": []})

    league_id = f"lg_{random.randint(100000,999999)}"
    name = (league_name or "").strip()[:40] or f"Friends League {random.randint(10,99)}"

    league = {
        "id": league_id,
        "name": name,
        "creator_id": str(user_id),
        "phase": "registration",
        "registration_open": True,
        "friend_slots": friend_slots,
        "total_teams": total_teams,
        "season": 1,
        "created_at": datetime.utcnow().isoformat(),
        "teams": [],
        "groups": {},
        "group_fixtures": [],
        "group_round": 0,
        "knockout": [],
        "knockout_round_index": 0,
        "champion": None,
        "market": []
    }

    t["leagues"][league_id] = league
    data[str(guild_id)] = t
    save_football(data)

    # Run join in Flask thread context
    join_res = web_join_league(guild_id, user_id, username, league_id, f"{username}'s FC")
    if not join_res["ok"]:
        return join_res

    return {"ok": True, "message": f"League '{name}' created! Share code '{league_id}' with your friends so they can join.", "league_id": league_id}

def web_join_league(guild_id: str, user_id: str, username: str, league_id: str, team_name: str) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}

    data = load_football()
    t = data.setdefault(str(guild_id), {"clubs": {}, "leagues": {}, "challenges": [], "offers": []})

    league = t.setdefault("leagues", {}).get(league_id)
    if not league:
        return {"ok": False, "error": "League not found."}

    if not league.get("registration_open", True):
        return {"ok": False, "error": "League registration is closed."}

    club_id = f"{user_id}_league_{league_id}"
    if club_id in t["clubs"]:
        return {"ok": False, "error": "You already joined this league."}

    friend_count = len([tm for tm in league["teams"] if isinstance(tm, str)])
    if friend_count >= league["friend_slots"]:
        return {"ok": False, "error": "League is full."}

    name = (team_name or "").strip()[:40] or f"{username}'s FC"

    seed = f"league-{league_id}-{user_id}-s1"
    pool = generate_ai_player_pool(seed, 45)

    club = {
        "id": club_id,
        "mode": "league",
        "league_id": league_id,
        "name": name,
        "owner_id": str(user_id),
        "budget": STARTING_BUDGET,
        "players": [],
        "stats": {"P": 0, "W": 0, "D": 0, "L": 0, "GF": 0, "GA": 0, "Pts": 0},
        "personal_pool": pool,
        "tactics": {
            "formation": "4-3-3",
            "mentality": "balanced",
            "tempo": "normal",
            "width": "normal",
            "press": "medium",
            "positions": [],
            "presets": {},
            "ai_chat_history": []
        }
    }

    t["clubs"][club_id] = club
    league["teams"].append(club_id)

    save_username(int(user_id), username or name)
    data[str(guild_id)] = t
    save_football(data)

    return {"ok": True, "message": f"Successfully joined league '{league['name']}'! Go to Hire tab to sign players from your private pool."}

def web_start_league(guild_id: str, user_id: str, league_id: str) -> dict:
    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No state exists."}

    league = t.setdefault("leagues", {}).get(league_id)
    if not league:
        return {"ok": False, "error": "League not found."}

    if league["creator_id"] != str(user_id):
        return {"ok": False, "error": "Only the league creator can start the league."}

    if league["phase"] != "registration":
        return {"ok": False, "error": "League has already started."}

    for team_ref in league["teams"]:
        if isinstance(team_ref, str):
            club = t["clubs"].get(team_ref)
            if club and len(club.get("players", [])) < SQUAD_SIZE:
                return {"ok": False, "error": f"Manager '{club['name']}' has not finished signing their squad of 11 players."}

    league["registration_open"] = False

    human_teams = [t["clubs"][ref] for ref in league["teams"] if isinstance(ref, str)]
    avg_ovr = int(round(sum(squad_rating(c.get("players", [])) for c in human_teams) / max(1, len(human_teams))))
    target_bot_ovr = max(20, int(round(avg_ovr * BOT_DIFFICULTY)))

    bots_needed = league["total_teams"] - len(human_teams)
    bot_names = random.sample(BOT_TEAM_NAMES, min(bots_needed, len(BOT_TEAM_NAMES)))
    while len(bot_names) < bots_needed:
        bot_names.append(f"AI United {len(bot_names)+1}")

    max_pid = 1
    for c in human_teams:
        for p in c.get("players", []):
            max_pid = max(max_pid, p["id"])

    for i in range(bots_needed):
        bot_id = f"bot_l_{league_id}_{i+1}"
        bot = {
            "id": bot_id,
            "name": bot_names[i],
            "is_bot": True,
            "players": [],
            "budget": STARTING_BUDGET,
            "stats": {"P": 0, "W": 0, "D": 0, "L": 0, "GF": 0, "GA": 0, "Pts": 0},
            "tactics": {
                "formation": "4-4-2",
                "mentality": "balanced",
                "tempo": "normal",
                "width": "normal",
                "press": "medium"
            }
        }
        for p_idx in range(SQUAD_SIZE):
            p_rating = max(10, min(99, int(round(random.gauss(target_bot_ovr, 6)))))
            bot["players"].append({
                "id": max_pid + 1,
                "name": f"{random.choice(FIRST_NAMES)} {random.choice(LAST_NAMES)}",
                "pos": random.choice(POSITIONS),
                "ovr": p_rating,
                "age": random.randint(18, 34)
            })
            max_pid += 1
        league["teams"].append(bot)

    team_ids = []
    for ref in league["teams"]:
        if isinstance(ref, str):
            team_ids.append(ref)
        elif isinstance(ref, dict):
            team_ids.append(ref["id"])

    league["groups"] = _balanced_groups(team_ids, group_size=4)

    fixtures = []
    for label, ids in league["groups"].items():
        rounds = _round_robin(ids)
        for rnd_i, pairs in enumerate(rounds):
            for a, b in pairs:
                fixtures.append({"group": label, "matchday": rnd_i + 1, "a": a, "b": b, "played": False, "result": None})

    league["group_fixtures"] = fixtures
    league["group_round"] = 0
    league["phase"] = "group"

    all_leftovers = []
    for c in human_teams:
        leftovers = [p for p in c.get("personal_pool", []) if p not in c.get("players", [])]
        all_leftovers.extend(leftovers)
    all_leftovers.sort(key=lambda p: p["ovr"], reverse=True)

    for i, p in enumerate(all_leftovers):
        p["id"] = max_pid + i + 1
    league["market"] = all_leftovers[:30]

    data[str(guild_id)] = t
    save_football(data)
    return {"ok": True, "message": f"League groups drawn! Fixture calendar generated. {len(fixtures)} matches scheduled."}

def web_sim_league_round(guild_id: str, user_id: str, league_id: str) -> dict:
    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No state exists."}

    league = t.setdefault("leagues", {}).get(league_id)
    if not league:
        return {"ok": False, "error": "League not found."}

    if league["creator_id"] != str(user_id):
        return {"ok": False, "error": "Only the creator can simulate rounds."}

    teams_lookup = {}
    for ref in league["teams"]:
        if isinstance(ref, dict):
            teams_lookup[ref["id"]] = ref
        elif isinstance(ref, str):
            club = t["clubs"].get(ref)
            if club:
                teams_lookup[ref] = club

    if league["phase"] == "group":
        next_md = league["group_round"] + 1
        md_fixtures = [f for f in league["group_fixtures"] if f["matchday"] == next_md and not f["played"]]

        if not md_fixtures:
            return build_league_knockouts(guild_id, user_id, league_id, t)

        lines = []
        for f in md_fixtures:
            ta = teams_lookup[f["a"]]
            tb = teams_lookup[f["b"]]
            res = simulate_match(ta, tb)
            f["played"] = True
            f["result"] = res
            apply_career_result(ta, tb, res)

            pay_league_payouts(ta, tb, res)
            lines.append(f"Group {f['group']}: **{ta['name']}** {res['a']}–{res['b']} **{tb['name']}**")

        league["group_round"] = next_md
        data[str(guild_id)] = t
        save_football(data)
        return {"ok": True, "message": f"Matchday {next_md} simulated:\n" + "\n".join(lines)}

    elif league["phase"] == "knockout":
        idx = league["knockout_round_index"]
        current_round = league["knockout"][idx]

        lines = []
        winners = []
        for m in current_round:
            if m["played"]:
                winners.append(m["result"]["winner"])
                continue
            ta = teams_lookup[m["a"]]
            tb = teams_lookup[m["b"]]
            res = simulate_match(ta, tb)

            pens = ""
            if res["a"] == res["b"]:
                pa, pb = 0, 0
                while pa == pb:
                    pa, pb = random.randint(2, 5), random.randint(2, 5)
                winner = m["a"] if pa > pb else m["b"]
                pens = f" (pens {pa}–{pb})"
            else:
                winner = m["a"] if res["a"] > res["b"] else m["b"]

            m["played"] = True
            res["winner"] = winner
            m["result"] = res
            winners.append(winner)

            pay_league_payouts(ta, tb, res)
            lines.append(f"**{ta['name']}** {res['a']}–{res['b']} **{tb['name']}**{pens} → 🟢 {teams_lookup[winner]['name']}")

        if len(winners) == 1:
            champ_id = winners[0]
            league["champion"] = champ_id
            league["phase"] = "finished"

            champ_team = teams_lookup[champ_id]
            if not champ_team.get("is_bot") and champ_team.get("owner_id"):
                update_balance(int(champ_team["owner_id"]), BONUS_CHAMPION)

            final_match = current_round[0]
            runner_id = final_match["a"] if final_match["result"]["winner"] == final_match["b"] else final_match["b"]
            runner_team = teams_lookup[runner_id]
            if runner_team and not runner_team.get("is_bot") and runner_team.get("owner_id"):
                update_balance(int(runner_team["owner_id"]), BONUS_RUNNER_UP)

            data[str(guild_id)] = t
            save_football(data)
            return {"ok": True, "message": f"WORLD CUP CHAMPION DECIDED!\n\n🥇 **{champ_team['name']}** is crowned champion! Winner payout: {BONUS_CHAMPION:,} 💎, Runner-up payout: {BONUS_RUNNER_UP:,} 💎."}

        next_round = [{"a": winners[i], "b": winners[i+1], "played": False, "result": None} for i in range(0, len(winners), 2)]
        league["knockout"].append(next_round)
        league["knockout_round_index"] = idx + 1

        data[str(guild_id)] = t
        save_football(data)
        return {"ok": True, "message": "Knockout matches simulated:\n" + "\n".join(lines)}

    return {"ok": False, "error": "League season is finished."}

def pay_league_payouts(ta, tb, res):
    def pay_one(team, amt):
        if not team.get("is_bot") and team.get("owner_id"):
            update_balance(int(team["owner_id"]), amt)

    if res["a"] > res["b"]:
        pay_one(ta, REWARD_WIN)
        pay_one(tb, REWARD_LOSS)
    elif res["a"] < res["b"]:
        pay_one(tb, REWARD_WIN)
        pay_one(ta, REWARD_LOSS)
    else:
        pay_one(ta, REWARD_DRAW)
        pay_one(tb, REWARD_DRAW)

def build_league_knockouts(guild_id, user_id, league_id, t):
    league = t["leagues"][league_id]
    teams_lookup = {}
    for ref in league["teams"]:
        if isinstance(ref, dict):
            teams_lookup[ref["id"]] = ref
        elif isinstance(ref, str):
            club = t["clubs"].get(ref)
            if club:
                teams_lookup[ref] = club

    qualifiers = {}
    for label, ids in league["groups"].items():
        standing = sorted(
            (teams_lookup[i] for i in ids if i in teams_lookup),
            key=lambda tm: (tm["stats"].get("Pts", 0), tm["stats"].get("GF", 0) - tm["stats"].get("GA", 0), tm["stats"].get("GF", 0)),
            reverse=True
        )
        qualifiers[label] = standing[:2]

        for tm in standing[:2]:
            if not tm.get("is_bot") and tm.get("owner_id"):
                update_balance(int(tm["owner_id"]), BONUS_ADVANCE)

    labels = list(qualifiers.keys())
    seeds = []
    for i in range(0, len(labels), 2):
        g1 = labels[i]
        g2 = labels[i+1] if i+1 < len(labels) else labels[i]
        seeds.append((qualifiers[g1][0], qualifiers[g2][1] if len(qualifiers[g2]) > 1 else qualifiers[g2][0]))
        seeds.append((qualifiers[g2][0], qualifiers[g1][1] if len(qualifiers[g1]) > 1 else qualifiers[g1][0]))

    round_matches = [{"a": a["id"], "b": b["id"], "played": False, "result": None} for a, b in seeds]
    league["knockout"] = [round_matches]
    league["knockout_round_index"] = 0
    league["phase"] = "knockout"

    t["leagues"][league_id] = league
    save_football(t)

    lines = [f"**{teams_lookup[m['a']]['name']}** vs **{teams_lookup[m['b']]['name']}**" for m in round_matches]
    return {"ok": True, "message": "Group stage complete! Knockout bracket built:\n" + "\n".join(lines)}

def web_challenge_create(guild_id: str, user_id: str, active_club_id: str, target_club_id: str) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}

    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No state exists."}

    my_club = t.get("clubs", {}).get(active_club_id)
    if not my_club or my_club.get("owner_id") != str(user_id):
        return {"ok": False, "error": "Your club was not found."}

    opp_club = t.get("clubs", {}).get(target_club_id)
    if not opp_club:
        return {"ok": False, "error": "Opponent club not found."}

    if opp_club["id"] == my_club["id"]:
        return {"ok": False, "error": "You cannot challenge your own club."}

    for ch in t.setdefault("challenges", []):
        if ch["from_club"] == my_club["id"] and ch["to_club"] == opp_club["id"] and ch["status"] == "pending":
            return {"ok": False, "error": "A pending challenge already exists."}

    ch_id = max([ch["id"] for ch in t["challenges"]] + [0]) + 1
    challenge = {
        "id": ch_id,
        "from_club": my_club["id"],
        "from_name": my_club["name"],
        "to_club": opp_club["id"],
        "to_name": opp_club["name"],
        "to_user": opp_club["owner_id"],
        "status": "pending",
        "result": None,
        "created_at": datetime.utcnow().isoformat()
    }
    t["challenges"].append(challenge)

    data[str(guild_id)] = t
    save_football(data)
    return {"ok": True, "message": f"Challenge #{ch_id} sent to {opp_club['name']}!"}

def web_challenge_respond(guild_id: str, user_id: str, challenge_id: int, action: str) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}

    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No state exists."}

    challenge = next((ch for ch in t.setdefault("challenges", []) if ch["id"] == int(challenge_id)), None)
    if not challenge:
        return {"ok": False, "error": "Challenge not found."}

    if challenge["to_user"] != str(user_id):
        return {"ok": False, "error": "This challenge was not sent to you."}

    if challenge["status"] != "pending":
        return {"ok": False, "error": "This challenge is already resolved."}

    if action == "decline":
        challenge["status"] = "declined"
        data[str(guild_id)] = t
        save_football(data)
        return {"ok": True, "message": "Challenge declined."}

    elif action == "accept":
        my_club = t.get("clubs", {}).get(challenge["to_club"])
        opp_club = t.get("clubs", {}).get(challenge["from_club"])
        if not my_club or not opp_club:
            t["challenges"] = [ch for ch in t["challenges"] if ch["id"] != challenge["id"]]
            data[str(guild_id)] = t; save_football(data)
            return {"ok": False, "error": "One of the clubs no longer exists."}

        res = simulate_match(my_club, opp_club)
        challenge["status"] = "accepted"

        pay_league_payouts(my_club, opp_club, res)

        challenge["result"] = {
            "a": res["a"],
            "b": res["b"],
            "winner": my_club["name"] if res["a"] > res["b"] else (opp_club["name"] if res["a"] < res["b"] else "Draw")
        }

        data[str(guild_id)] = t
        save_football(data)

        msg = f"Match simulated! {my_club['name']} {res['a']}–{res['b']} {opp_club['name']}. "
        if res["a"] > res["b"]:
            msg += f"Winner: {my_club['name']}! Received {REWARD_WIN:,} 💎."
        elif res["a"] < res["b"]:
            msg += f"Winner: {opp_club['name']}! Received {REWARD_WIN:,} 💎."
        else:
            msg += f"Draw! Both received {REWARD_DRAW:,} 💎."

        return {"ok": True, "message": msg}

    return {"ok": False, "error": "Invalid action."}

def web_guild_state(guild_id: str) -> dict:
    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": True, "exists": False}
    return {"ok": True, "exists": True, "tournament": t}

def web_create_club(guild_id: str, user_id: str, username: str, team_name: str) -> dict:
    """Redirect to web_create_career for backwards compatibility."""
    return web_create_career(guild_id, user_id, username, team_name)

def web_pick(guild_id: str, user_id: str, player_id) -> dict:
    """Scouting pick wraps web_buy (personal pool purchase)."""
    # Simply call web_buy for active club
    data = load_football()
    t = data.get(str(guild_id), {})
    career_id = f"{user_id}_career"
    # Find active club for pick
    active_cid = career_id if career_id in t.get("clubs", {}) else None
    if not active_cid:
        for cid, c in t.get("clubs", {}).items():
            if c.get("owner_id") == str(user_id):
                active_cid = cid
                break
    return web_buy(guild_id, user_id, player_id, active_cid)

def web_buy(guild_id: str, user_id: str, player_id, active_club_id: str = None) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}
    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No state exists."}

    club = t.get("clubs", {}).get(active_club_id)
    if not club or club.get("owner_id") != str(user_id):
        return {"ok": False, "error": "Your active club was not found."}

    try:
        pid = int(player_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Invalid player id."}

    if len(club.get("players", [])) < SQUAD_SIZE:
        player = next((p for p in club.get("personal_pool", []) if p["id"] == pid), None)
        if not player:
            return {"ok": False, "error": "Player not found in your scouting pool."}

        price = _web_market_price(player)
        if club.get("budget", 0) < price:
            return {"ok": False, "error": f"{player['name']} costs {price:,} 💎. Your budget is {club.get('budget', 0):,} 💎."}

        club["players"].append(player)
        club["budget"] -= price
        club["personal_pool"] = [p for p in club["personal_pool"] if p["id"] != pid]

        data[str(guild_id)] = t
        save_football(data)

        msg = f"Signed {player['name']} ({player['pos']}, OVR {player['ovr']}) from your scouting pool. Budget left: {club['budget']:,} 💎."
        if len(club["players"]) == SQUAD_SIZE:
            msg += " Squad complete! You're ready to play."
        return {"ok": True, "message": msg}
    else:
        if club["mode"] == "career":
            market = club.setdefault("market", [])
            if not market:
                market = club.get("personal_pool", [])[:20]
                club["market"] = market

            player = next((p for p in market if p["id"] == pid), None)
            if not player:
                return {"ok": False, "error": "That player isn't on your Career market."}

            price = _web_market_price(player)
            if club.get("budget", 0) < price:
                return {"ok": False, "error": f"{player['name']} costs {price:,} 💎. Your budget is {club.get('budget', 0):,} 💎."}

            club["market"] = [p for p in market if p["id"] != pid]
            club["players"].append(player)
            club["budget"] -= price

            data[str(guild_id)] = t
            save_football(data)
            return {"ok": True, "message": f"Signed {player['name']} ({player['pos']}, OVR {player['ovr']}) for {price:,} 💎."}

        elif club["mode"] == "league":
            league = t.setdefault("leagues", {}).get(club["league_id"])
            if not league:
                return {"ok": False, "error": "League not found."}

            if league["phase"] not in ("group", "knockout", "drafted"):
                return {"ok": False, "error": "Transfer market is not open yet."}

            player = next((p for p in league.get("market", []) if p["id"] == pid), None)
            if not player:
                return {"ok": False, "error": "That player isn't on the league market."}

            price = _web_market_price(player)
            if club.get("budget", 0) < price:
                return {"ok": False, "error": f"{player['name']} costs {price:,} 💎. Your budget is {club.get('budget', 0):,} 💎."}

            league["market"] = [p for p in league["market"] if p["id"] != pid]
            club["players"].append(player)
            club["budget"] -= price

            data[str(guild_id)] = t
            save_football(data)
            return {"ok": True, "message": f"Signed {player['name']} ({player['pos']}, OVR {player['ovr']}) for {price:,} 💎."}

def web_rosters(guild_id: str) -> dict:
    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": True, "exists": False, "rosters": []}

    rosters = []
    for cid, club in t.setdefault("clubs", {}).items():
        players = sorted(
            club.get("players", []),
            key=lambda p: (POSITIONS.index(p["pos"]) if p["pos"] in POSITIONS else 99, -p["ovr"])
        )
        rosters.append({
            "club_id": cid,
            "team": club["name"],
            "owner_id": club["owner_id"],
            "mode": club["mode"],
            "is_bot": False,
            "players": [{"id": p["id"], "name": p["name"], "pos": p["pos"], "ovr": p["ovr"]} for p in players]
        })
    return {"ok": True, "exists": True, "rosters": rosters}

def web_offer(guild_id: str, user_id: str, player_id, amount, active_club_id: str = None) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}
    try:
        amount = int(amount); pid = int(player_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Invalid offer."}
    if amount <= 0:
        return {"ok": False, "error": "Offer must be positive."}

    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No state exists."}

    my_club = t.get("clubs", {}).get(active_club_id)
    if not my_club or my_club.get("owner_id") != str(user_id):
        return {"ok": False, "error": "Your active club was not found."}

    owner_club = None
    player = None
    for cid, c in t.get("clubs", {}).items():
        p = next((x for x in c.get("players", []) if x["id"] == pid), None)
        if p:
            owner_club = c
            player = p
            break

    if not player:
        return {"ok": False, "error": "No player with that id is owned by anyone."}

    if owner_club["id"] == my_club["id"]:
        return {"ok": False, "error": "You already own that player."}

    if get_balance(int(user_id)) < amount:
        return {"ok": False, "error": f"You only have {get_balance(int(user_id)):,} 💎 in your wallet."}

    offer_id = max([o["id"] for o in t.setdefault("offers", [])] + [0]) + 1
    t["offers"].append({
        "id": offer_id,
        "player_id": pid,
        "from_team": my_club["id"],
        "from_user": str(user_id),
        "to_team": owner_club["id"],
        "to_user": owner_club["owner_id"],
        "amount": amount,
        "created_at": datetime.utcnow().isoformat()
    })

    data[str(guild_id)] = t
    save_football(data)
    return {"ok": True, "message": f"Offer #{offer_id}: {amount:,} 💎 for {player['name']} sent to {owner_club['name']}."}

def web_accept(guild_id: str, user_id: str, offer_id) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}
    try:
        oid = int(offer_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Invalid offer id."}

    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No state exists."}

    offer = next((o for o in t.setdefault("offers", []) if o["id"] == oid), None)
    if not offer:
        return {"ok": False, "error": "No such offer."}

    if str(offer.get("to_user")) != str(user_id):
        return {"ok": False, "error": "That offer isn't for you to accept."}

    seller = t["clubs"].get(offer["to_team"])
    buyer = t["clubs"].get(offer["from_team"])
    if not seller or not buyer:
        t["offers"] = [o for o in t["offers"] if o["id"] != oid]
        data[str(guild_id)] = t; save_football(data)
        return {"ok": False, "error": "A club in this offer no longer exists."}

    player = next((p for p in seller["players"] if p["id"] == offer["player_id"]), None)
    if not player:
        t["offers"] = [o for o in t["offers"] if o["id"] != oid]
        data[str(guild_id)] = t; save_football(data)
        return {"ok": False, "error": "You no longer own that player."}

    buyer_uid = int(offer["from_user"])
    amount = offer["amount"]
    if get_balance(buyer_uid) < amount:
        t["offers"] = [o for o in t["offers"] if o["id"] != oid]
        data[str(guild_id)] = t; save_football(data)
        return {"ok": False, "error": "The bidder can no longer afford that offer. Cancelled."}

    update_balance(buyer_uid, -amount)
    update_balance(int(user_id), amount)

    seller["players"] = [p for p in seller["players"] if p["id"] != player["id"]]
    buyer["players"].append(player)

    t["offers"] = [o for o in t["offers"] if o["player_id"] != offer["player_id"]]

    data[str(guild_id)] = t
    save_football(data)
    return {"ok": True, "message": f"{player['name']} moves {seller['name']} → {buyer['name']} for {amount:,} 💎."}

def web_decline(guild_id: str, user_id: str, offer_id) -> dict:
    if not str(user_id).isdigit():
        return {"ok": False, "error": "Invalid session."}
    try:
        oid = int(offer_id)
    except (TypeError, ValueError):
        return {"ok": False, "error": "Invalid offer id."}

    data = load_football()
    t = data.get(str(guild_id))
    if not t:
        return {"ok": False, "error": "No state exists."}

    offer = next((o for o in t.setdefault("offers", []) if o["id"] == oid), None)
    if not offer:
        return {"ok": False, "error": "No such offer."}

    if str(offer.get("to_user")) != str(user_id):
        return {"ok": False, "error": "That offer isn't for you."}

    t["offers"] = [o for o in t["offers"] if o["id"] != oid]
    data[str(guild_id)] = t
    save_football(data)
    return {"ok": True, "message": "Offer declined."}

def web_admin_control(guild_id: str, user_id: str, action: str, params: dict) -> dict:
    data = load_football()
    t = data.setdefault(str(guild_id), {"clubs": {}, "leagues": {}, "challenges": [], "offers": []})

    if action == "add_custom_player":
        name = str(params.get("name", "")).strip()[:40]
        pos = str(params.get("pos", "MID")).upper().strip()
        ovr = max(10, min(99, int(params.get("ovr", 70))))
        age = max(15, min(45, int(params.get("age", 24))))
        flavor = str(params.get("flavor", "Custom legend.")).strip()[:120]

        catalog = load_custom_players()
        catalog.append({"name": name, "pos": pos, "ovr": ovr, "age": age, "flavor": flavor})
        save_custom_players(catalog)
        return {"ok": True, "message": f"Added custom player '{name}' to catalogue."}

    elif action == "clear_custom_players":
        save_custom_players([])
        return {"ok": True, "message": "Cleared custom player catalogue."}

    elif action == "reset_league":
        lid = params.get("league_id")
        if lid in t.get("leagues", {}):
            for cid in list(t["clubs"].keys()):
                if t["clubs"][cid].get("league_id") == lid:
                    t["clubs"].pop(cid)
            t["leagues"].pop(lid)
            data[str(guild_id)] = t
            save_football(data)
            return {"ok": True, "message": f"League {lid} wiped."}
        return {"ok": False, "error": "League not found."}

    elif action == "reset_guild":
        data.pop(str(guild_id), None)
        save_football(data)
        return {"ok": True, "message": "All guild tournaments and career states wiped."}

    return {"ok": False, "error": "Invalid admin action."}


# ═══════════════════════════════════════════════════════════════════════════
#  COG
# ═══════════════════════════════════════════════════════════════════════════
class Football(commands.Cog):
    def __init__(self, client: commands.Bot):
        self.client = client

    # ── internal helpers ──
    def _get(self, guild_id) -> dict:
        return load_football().get(str(guild_id))

    def _save(self, guild_id, tournament: dict):
        data = load_football()
        data[str(guild_id)] = tournament
        save_football(data)

    def _team_by_owner(self, t: dict, user_id) -> dict:
        for team in t["teams"]:
            if not team["is_bot"] and str(team.get("owner_id")) == str(user_id):
                return team
        return None

    def _team_by_id(self, t: dict, tid: str) -> dict:
        return next((tm for tm in t["teams"] if tm["id"] == tid), None)



# ═══════════════════════════════════════════════════════════════════════════
#  SETUP
# ═══════════════════════════════════════════════════════════════════════════
async def setup(client):
    await client.add_cog(Football(client))