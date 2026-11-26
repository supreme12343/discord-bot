import discord
from discord import app_commands, ui
from discord.ext import commands, tasks
import json
import os
import random
import asyncio
import itertools
from datetime import datetime, timedelta, timezone
from collections import deque, defaultdict

import httpx

# Timezone: DXB / Oman (GST - Gulf Standard Time, UTC+4) — matches main.py
GST_TZ = timezone(timedelta(hours=4))

# ── PERMISSIONS ────────────────────────────────────────────────────────────
SUPERUSER_ID    = 823861966664892417
SECOND_ADMIN_ID = 1072509046235598929


def admin_or_superuser():
    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.user.id in (SUPERUSER_ID, SECOND_ADMIN_ID):
            return True
        if interaction.guild and interaction.user.guild_permissions.administrator:
            return True
        raise app_commands.MissingPermissions(["administrator"])
    return app_commands.check(predicate)


# ── FILES ──────────────────────────────────────────────────────────────────
# Plain relative paths on purpose — this matches stocks.py's convention so
# every cog reads/writes the same files regardless of which cog "owns" them.
SANCTIONS_FILE   = "sanctions.json"
POOL_FILE        = "server_pool.json"
ECONOMY_FILE     = "economy.json"
WEEKLY_TAX_FILE  = "weekly_tax_state.json"

MONITOR_BUFFER_MAXLEN = 30     # cap on messages held in memory per sanctioned user between scans
SCAN_INTERVAL_MINUTES  = 15    # matches stocks.py's AI market cadence (5-min ticks, AI every 3rd)
CONFISCATION_SEVERITY_MIN = 4  # 0-10 scale; below this, no punishment action is taken at all
ESCALATION_SEVERITY   = 7      # 0-10 scale; >= this ALSO raises the ongoing tax rate, on top of seizure
ESCALATION_STEP        = 10.0  # percentage points added to tax rate on escalation
CONFISCATION_MAX_PCT   = 100.0 # hard cap on how much of a portfolio/balance can be seized in one hit
MAX_TAX_RATE            = 90.0

# ── GEMINI KEY POOL (same round-robin pattern used elsewhere in the bot) ────
_GEMINI_KEYS = [v for v in (
    os.environ.get("GEMINI_KEY_1", ""),
    os.environ.get("GEMINI_KEY_2", ""),
    os.environ.get("GEMINI_KEY_3", ""),
    os.environ.get("GEMINI_KEY_4", ""),
    os.environ.get("GEMINI_KEY_5", ""),
) if v]
_GEMINI_KEY_CYCLE = itertools.cycle(_GEMINI_KEYS) if _GEMINI_KEYS else None
_GEMINI_MODEL     = "gemini-3.1-flash-lite"
_GEMINI_API_BASE  = "https://generativelanguage.googleapis.com/v1beta/models"


def _next_key():
    return next(_GEMINI_KEY_CYCLE) if _GEMINI_KEY_CYCLE else None


# ── BASIC JSON HELPERS ───────────────────────────────────────────────────
def _load(path, default):
    if not os.path.exists(path):
        return default
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def _save(path, data):
    with open(path, "w") as f:
        json.dump(data, f, indent=2)


def load_sanctions() -> dict:
    return _load(SANCTIONS_FILE, {})


def save_sanctions(data: dict):
    _save(SANCTIONS_FILE, data)


def load_pool() -> dict:
    return _load(POOL_FILE, {"gems": 0, "stocks": {}})


def save_pool(data: dict):
    _save(POOL_FILE, data)


def load_economy() -> dict:
    return _load(ECONOMY_FILE, {})


def save_economy(data: dict):
    _save(ECONOMY_FILE, data)


def get_balance(user_id) -> int:
    return load_economy().get(str(user_id), {}).get("balance", 0)


def update_balance(user_id, delta: int) -> int:
    data = load_economy()
    uid = str(user_id)
    if uid not in data:
        data[uid] = {"balance": 0}
    data[uid]["balance"] = data[uid].get("balance", 0) + delta
    save_economy(data)
    return data[uid]["balance"]


# ── PUBLIC HELPERS ───────────────────────────────────────────────────────
# These are what other cogs (stocks.py, businesses.py, etc.) should import
# to make sanctioned users' money/purchases actually get taxed.
def get_sanction(user_id) -> dict | None:
    """Returns the active sanction dict for a user, or None. Auto-expires
    sanctions whose duration has passed."""
    s = load_sanctions().get(str(user_id))
    if not s or not s.get("active"):
        return None
    expires_at = s.get("expires_at")
    if expires_at:
        try:
            if datetime.now(GST_TZ) >= datetime.fromisoformat(expires_at):
                return None
        except Exception:
            pass
    return s


def get_tax_rate(user_id) -> float:
    s = get_sanction(user_id)
    return float(s["tax_rate"]) if s else 0.0


def add_gems_to_pool(amount: int):
    if amount <= 0:
        return
    pool = load_pool()
    pool["gems"] = pool.get("gems", 0) + amount
    save_pool(pool)


def add_stock_to_pool(symbol: str, shares: int):
    if shares <= 0:
        return
    pool = load_pool()
    stocks = pool.setdefault("stocks", {})
    stocks[symbol] = stocks.get(symbol, 0) + shares
    save_pool(pool)


def get_pool_balance() -> dict:
    return load_pool()


def apply_income_tax(user_id, gross_amount: int) -> tuple[int, int]:
    """Call when crediting a sanctioned user's earnings (work, daily, sales,
    etc). Returns (net_amount_to_credit, taxed_amount_sent_to_pool)."""
    rate = get_tax_rate(user_id)
    if rate <= 0 or gross_amount <= 0:
        return gross_amount, 0
    taxed = round(gross_amount * (rate / 100))
    taxed = max(0, min(taxed, gross_amount))
    add_gems_to_pool(taxed)
    return gross_amount - taxed, taxed


def apply_stock_purchase_tax(user_id, shares: int) -> tuple[int, int]:
    """Call when a sanctioned user buys shares. Returns
    (shares_actually_credited_to_them, shares_confiscated_to_pool)."""
    rate = get_tax_rate(user_id)
    if rate <= 0 or shares <= 0:
        return shares, 0
    confiscated = int(shares * (rate / 100))
    confiscated = max(0, min(confiscated, shares))
    return shares - confiscated, confiscated


# ── UI: /tax issue flow (select member → modal for offence/rate/monitor) ───
class SanctionUserSelect(ui.UserSelect):
    def __init__(self, cog: "Taxes"):
        super().__init__(placeholder="Select the member to sanction...", min_values=1, max_values=1)
        self.cog = cog

    async def callback(self, interaction: discord.Interaction):
        target = self.values[0]
        if target.bot:
            return await interaction.response.send_message("❌ Can't sanction a bot.", ephemeral=True)
        if target.id in (SUPERUSER_ID, SECOND_ADMIN_ID):
            return await interaction.response.send_message("❌ Can't sanction the owner/superuser.", ephemeral=True)
        await interaction.response.send_modal(SanctionModal(self.cog, target))


class SanctionUserSelectView(ui.View):
    def __init__(self, cog: "Taxes"):
        super().__init__(timeout=120)
        self.add_item(SanctionUserSelect(cog))


class SanctionModal(ui.Modal, title="Issue a Sanction"):
    offence = ui.TextInput(
        label="Offence / Reason",
        style=discord.TextStyle.paragraph,
        placeholder="e.g. Spamming NSFW links in general chat",
        max_length=300,
        required=True,
    )
    tax_rate = ui.TextInput(
        label="Tax Rate % (0-100)",
        placeholder="e.g. 25",
        max_length=5,
        required=True,
    )
    ai_monitor = ui.TextInput(
        label="AI Monitoring? (yes/no)",
        default="yes",
        max_length=5,
        required=True,
    )
    duration = ui.TextInput(
        label="Duration in days (0 = indefinite)",
        default="0",
        max_length=5,
        required=False,
    )

    def __init__(self, cog: "Taxes", target: discord.Member):
        super().__init__()
        self.cog = cog
        self.target = target
        self.title = f"Sanction: {target.display_name}"[:45]

    async def on_submit(self, interaction: discord.Interaction):
        try:
            rate = float(self.tax_rate.value.strip())
            rate = max(0.0, min(100.0, rate))
        except ValueError:
            return await interaction.response.send_message("❌ Tax rate must be a number.", ephemeral=True)

        try:
            dur_days = int((self.duration.value or "0").strip())
        except ValueError:
            dur_days = 0

        monitor_on = self.ai_monitor.value.strip().lower() in ("yes", "y", "true", "1")

        sanctions = load_sanctions()
        uid = str(self.target.id)
        existing = sanctions.get(uid)
        history = existing.get("history", []) if existing else []
        if existing:
            history.append({
                "offence": existing.get("offence"),
                "tax_rate": existing.get("tax_rate"),
                "timestamp": existing.get("issued_at"),
                "admin": existing.get("issued_by"),
                "superseded_at": datetime.now(GST_TZ).isoformat(),
            })

        now = datetime.now(GST_TZ)
        expires_at = (now + timedelta(days=dur_days)).isoformat() if dur_days > 0 else None

        sanctions[uid] = {
            "offence": self.offence.value.strip(),
            "tax_rate": rate,
            "issued_by": interaction.user.id,
            "issued_by_name": interaction.user.display_name,
            "issued_at": now.isoformat(),
            "expires_at": expires_at,
            "active": True,
            "ai_monitor": monitor_on,
            "escalations": 0,
            "history": history,
        }
        save_sanctions(sanctions)
        self.cog._monitor_buffers.pop(self.target.id, None)

        embed = discord.Embed(
            title="⚖️  Sanction Issued",
            color=discord.Color.dark_red(),
            timestamp=now,
        )
        embed.add_field(name="Member", value=self.target.mention, inline=True)
        embed.add_field(name="Tax Rate", value=f"{rate:g}%", inline=True)
        embed.add_field(name="AI Monitoring", value="✅ On" if monitor_on else "❌ Off", inline=True)
        embed.add_field(name="Offence", value=self.offence.value.strip(), inline=False)
        if expires_at:
            embed.add_field(name="Expires", value=expires_at[:10], inline=True)
        embed.set_footer(text=f"Issued by {interaction.user.display_name}")
        await interaction.response.send_message(embed=embed)

        system_prompt = (
            f"[SYSTEM: {self.target.display_name} has just been formally SANCTIONED by server admins for: "
            f"'{self.offence.value.strip()}'. A {rate:g}% tax has been placed on their earnings and stock "
            f"purchases as punishment. Deliver this news to them directly, brutally and mockingly, in under "
            f"60 words. Make it clear this is a real punishment, not a joke.]"
        )
        fallback = (
            f"⚖️ **You have been sanctioned.**\nOffence: {self.offence.value.strip()}\n"
            f"A **{rate:g}%** tax has been placed on your earnings and stock purchases until lifted."
        )
        await self.cog._dm_via_roaster(self.target, system_prompt, fallback, seed_text="sanction issued")


# ── THE COG ──────────────────────────────────────────────────────────────
class Taxes(commands.Cog):
    # Grouping everything under one /tax command keeps this at ONE slot in
    # Discord's 100-global-command cap, instead of 6 separate top-level
    # commands (see stocks.py's CommandLimitReached history for why this
    # matters).
    tax_group = app_commands.Group(name="tax", description="Sanction & tax management")

    def __init__(self, client: commands.Bot):
        self.client = client
        # uid -> deque of recent message contents, drained on every AI scan
        self._monitor_buffers: dict[int, deque] = defaultdict(lambda: deque(maxlen=MONITOR_BUFFER_MAXLEN))
        self.weekly_tax_loop.start()
        self.ai_monitor_loop.start()
        status = f"{len(_GEMINI_KEYS)} key(s) loaded, scanning every {SCAN_INTERVAL_MINUTES}m" if _GEMINI_KEYS else "NO KEYS — AI monitoring disabled"
        print(f"[Taxes] Sanction/tax system armed. AI monitor: {status}")

    def cog_unload(self):
        self.weekly_tax_loop.cancel()
        self.ai_monitor_loop.cancel()

    # ── shared: send a message to a user's DMs via roaster.py's toxic voice,
    # falling back to plain text if the Roaster cog isn't loaded or fails.
    async def _dm_via_roaster(self, member: discord.Member, system_prompt: str, fallback_text: str, seed_text: str = "notice") -> bool:
        roaster = self.client.get_cog("Roaster")
        text = None
        if roaster:
            try:
                text = await roaster.fetch_roast(member.id, seed_text, member.display_name, custom_system=system_prompt, save_history=False)
            except Exception as e:
                print(f"[Taxes] Roaster DM generation failed: {e}")
        if not text:
            text = fallback_text
        try:
            await member.send(text)
            return True
        except Exception:
            return False

    # ══════════════════════════════════════════════
    #  /tax issue
    # ══════════════════════════════════════════════
    @tax_group.command(name="issue", description="[Admin] Open the sanction panel to tax/punish a member.")
    @app_commands.default_permissions(administrator=True)
    @admin_or_superuser()
    async def tax_issue(self, interaction: discord.Interaction):
        embed = discord.Embed(
            title="⚖️  Sanction Panel",
            description=(
                "Select the member you want to sanction below.\n"
                "You'll then be asked for the offence, tax rate, and AI monitoring settings."
            ),
            color=discord.Color.dark_red(),
        )
        await interaction.response.send_message(embed=embed, view=SanctionUserSelectView(self), ephemeral=True)

    # ══════════════════════════════════════════════
    #  /tax status
    # ══════════════════════════════════════════════
    @tax_group.command(name="status", description="Check a member's active sanction/tax status.")
    async def tax_status(self, interaction: discord.Interaction, member: discord.Member = None):
        target = member or interaction.user
        if target.id != interaction.user.id:
            is_admin = (
                interaction.user.id in (SUPERUSER_ID, SECOND_ADMIN_ID)
                or (interaction.guild and interaction.user.guild_permissions.administrator)
            )
            if not is_admin:
                return await interaction.response.send_message("🚫 You can only check your own tax status.", ephemeral=True)

        s = load_sanctions().get(str(target.id))
        if not s or not s.get("active"):
            return await interaction.response.send_message(f"✅ {target.display_name} has no active sanctions.", ephemeral=True)

        embed = discord.Embed(title=f"⚖️ Sanction — {target.display_name}", color=discord.Color.orange())
        embed.add_field(name="Offence", value=s.get("offence", "—"), inline=False)
        embed.add_field(name="Tax Rate", value=f"{s.get('tax_rate', 0):g}%", inline=True)
        embed.add_field(name="AI Monitoring", value="✅ On" if s.get("ai_monitor") else "❌ Off", inline=True)
        embed.add_field(name="Escalations", value=str(s.get("escalations", 0)), inline=True)
        embed.add_field(name="Issued", value=(s.get("issued_at") or "—")[:10], inline=True)
        embed.add_field(name="Issued By", value=f"<@{s.get('issued_by')}>", inline=True)
        if s.get("expires_at"):
            embed.add_field(name="Expires", value=s["expires_at"][:10], inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ══════════════════════════════════════════════
    #  /tax lift
    # ══════════════════════════════════════════════
    @tax_group.command(name="lift", description="[Admin] Remove an active sanction from a member.")
    @app_commands.default_permissions(administrator=True)
    @admin_or_superuser()
    async def tax_lift(self, interaction: discord.Interaction, member: discord.Member):
        sanctions = load_sanctions()
        uid = str(member.id)
        s = sanctions.get(uid)
        if not s or not s.get("active"):
            return await interaction.response.send_message(f"❌ {member.display_name} has no active sanction.", ephemeral=True)

        s["active"] = False
        s["lifted_at"] = datetime.now(GST_TZ).isoformat()
        s["lifted_by"] = interaction.user.id
        save_sanctions(sanctions)
        self._monitor_buffers.pop(member.id, None)

        await interaction.response.send_message(f"✅ Sanction lifted for {member.display_name}.", ephemeral=True)
        await self._dm_via_roaster(
            member,
            f"[SYSTEM: Inform {member.display_name} — in your usual toxic style — that their sanction/tax "
            f"punishment for '{s.get('offence', 'misbehaving')}' has been LIFTED and they are free again. "
            f"Keep it under 60 words.]",
            "⚖️ Your sanction has been lifted. You're off the hook — for now.",
            seed_text="sanction lifted",
        )

    # ══════════════════════════════════════════════
    #  /tax pool
    # ══════════════════════════════════════════════
    @tax_group.command(name="pool", description="[Admin] View the server sanction pool (confiscated gems/shares).")
    @app_commands.default_permissions(administrator=True)
    @admin_or_superuser()
    async def tax_pool(self, interaction: discord.Interaction):
        pool = load_pool()
        embed = discord.Embed(title="🏦 Server Sanction Pool", color=discord.Color.gold())
        embed.add_field(name="💎 Gems", value=f"{pool.get('gems', 0):,}", inline=False)
        stocks = pool.get("stocks", {})
        lines = "\n".join(f"{k}: {v:,} shares" for k, v in stocks.items()) if stocks else "—"
        embed.add_field(name="📊 Confiscated Shares", value=lines, inline=False)
        embed.set_footer(text="Use /tax give_gems or /tax give_stock to redistribute this to players in need.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    # ══════════════════════════════════════════════
    #  /tax give_gems
    # ══════════════════════════════════════════════
    @tax_group.command(name="give_gems", description="[Admin] Give gems from the sanction pool to a member.")
    @app_commands.default_permissions(administrator=True)
    @admin_or_superuser()
    async def tax_give_gems(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        if amount <= 0:
            return await interaction.response.send_message("❌ Amount must be positive.", ephemeral=True)
        pool = load_pool()
        if pool.get("gems", 0) < amount:
            return await interaction.response.send_message(f"❌ Pool only has {pool.get('gems', 0):,} 💎.", ephemeral=True)

        pool["gems"] -= amount
        save_pool(pool)
        update_balance(member.id, amount)

        await interaction.response.send_message(f"✅ Gave **{amount:,}** 💎 from the sanction pool to {member.mention}.")
        try:
            await member.send(f"🎁 An admin distributed **{amount:,}** 💎 to you from the server's sanction pool. Enjoy!")
        except Exception:
            pass

    # ══════════════════════════════════════════════
    #  /tax give_stock
    # ══════════════════════════════════════════════
    @tax_group.command(name="give_stock", description="[Admin] Give confiscated stock shares from the pool to a member.")
    @app_commands.default_permissions(administrator=True)
    @admin_or_superuser()
    async def tax_give_stock(self, interaction: discord.Interaction, member: discord.Member, symbol: str, shares: int):
        if shares <= 0:
            return await interaction.response.send_message("❌ Shares must be positive.", ephemeral=True)
        symbol = symbol.upper()
        if not symbol.startswith("$"):
            symbol = "$" + symbol

        pool = load_pool()
        pool_stocks = pool.setdefault("stocks", {})
        if pool_stocks.get(symbol, 0) < shares:
            return await interaction.response.send_message(
                f"❌ Pool only holds {pool_stocks.get(symbol, 0):,} shares of {symbol}.", ephemeral=True)

        try:
            from cogs.stocks import get_portfolio, save_user_portfolio, load_stocks
        except ImportError:
            return await interaction.response.send_message("❌ Stocks module not loaded.", ephemeral=True)

        stocks_data = load_stocks()
        if symbol not in stocks_data:
            return await interaction.response.send_message(f"❌ Unknown ticker {symbol}.", ephemeral=True)

        port = get_portfolio(member.id)
        if symbol not in port:
            port[symbol] = {"shares": 0, "avg_cost": 0.0}
        existing_shares = port[symbol]["shares"]
        existing_cost = port[symbol]["avg_cost"]
        new_shares = existing_shares + shares
        # Gifted/redistributed shares count as free (0 cost basis).
        new_avg = ((existing_cost * existing_shares) + (0 * shares)) / new_shares if new_shares else 0
        port[symbol] = {"shares": new_shares, "avg_cost": round(new_avg, 4)}
        save_user_portfolio(member.id, port)

        pool_stocks[symbol] -= shares
        if pool_stocks[symbol] <= 0:
            del pool_stocks[symbol]
        save_pool(pool)

        await interaction.response.send_message(f"✅ Gave **{shares:,} {symbol}** shares from the sanction pool to {member.mention}.")
        try:
            await member.send(f"🎁 An admin distributed **{shares:,} {symbol}** shares to you from the server's sanction pool!")
        except Exception:
            pass

    # ══════════════════════════════════════════════
    #  AI COMPLIANCE MONITOR
    #  Just collects a sanctioned+monitored user's recent messages as they
    #  come in — no evaluation happens here. The actual AI check runs on
    #  ai_monitor_loop below, on the SAME cadence as stocks.py's AI market
    #  scan, so "the AI scans" once per cycle instead of counting messages.
    # ══════════════════════════════════════════════
    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or not message.guild:
            return
        s = get_sanction(message.author.id)
        if not s or not s.get("ai_monitor"):
            return
        if not message.content:
            return
        self._monitor_buffers[message.author.id].append(message.content[:200])

    def _confiscate_punishment(self, user_id: int, pct: float) -> tuple[dict, int]:
        """Seize pct% of a user's CURRENT stock holdings (per ticker) straight
        into the server pool. If they hold no stocks, falls back to seizing
        pct% of their gem balance instead, so the punishment always lands.
        Returns (stocks_taken: {symbol: shares}, gems_taken)."""
        stocks_taken: dict = {}
        gems_taken = 0

        try:
            from cogs.stocks import get_portfolio, save_user_portfolio
        except ImportError:
            get_portfolio = None

        took_any_stock = False
        if get_portfolio:
            port = get_portfolio(user_id)
            for symbol, holding in list(port.items()):
                shares = holding.get("shares", 0)
                take = int(shares * (pct / 100))
                if take <= 0:
                    continue
                holding["shares"] = shares - take
                if holding["shares"] <= 0:
                    del port[symbol]
                stocks_taken[symbol] = take
                add_stock_to_pool(symbol, take)
                took_any_stock = True
            if took_any_stock:
                save_user_portfolio(user_id, port)

        if not took_any_stock:
            bal = get_balance(user_id)
            take = round(bal * (pct / 100))
            if take > 0:
                update_balance(user_id, -take)
                add_gems_to_pool(take)
                gems_taken = take

        return stocks_taken, gems_taken

    async def _evaluate_monitor(self, member: discord.Member, sanction: dict, messages: list):
        if not _GEMINI_KEY_CYCLE or not messages:
            return
        key = _next_key()
        joined = "\n".join(f"- {m}" for m in messages)
        prompt = (
            "You are an AI compliance monitor for a Discord server's sanction system.\n"
            f"This user was sanctioned for: '{sanction.get('offence', 'unspecified')}'.\n"
            f"Here are their {len(messages)} most recent messages:\n{joined}\n\n"
            "Rate how much these messages suggest CONTINUED rule-breaking or hostile/toxic behavior "
            "related to or similar to the original offence, on a scale of 0 (totally fine) to 10 "
            "(blatant repeat offence).\n"
            'Reply ONLY as JSON: {"severity": <0-10 integer>, "reason": "<short reason, max 20 words>"}'
        )
        url = f"{_GEMINI_API_BASE}/{_GEMINI_MODEL}:generateContent?key={key}"
        try:
            async with httpx.AsyncClient(timeout=20.0) as client:
                r = await client.post(url, json={
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": {"temperature": 0.3, "maxOutputTokens": 150, "responseMimeType": "application/json"},
                })
                r.raise_for_status()
                text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                text = text.strip().lstrip("```json").lstrip("```").rstrip("```").strip()
                result = json.loads(text)
        except Exception as e:
            print(f"[Taxes] AI monitor call failed: {e}")
            return

        try:
            severity = int(result.get("severity", 0))
        except (TypeError, ValueError):
            severity = 0
        severity = max(0, min(10, severity))
        reason = str(result.get("reason", ""))[:150]

        if severity < CONFISCATION_SEVERITY_MIN:
            return

        sanctions = load_sanctions()
        uid = str(member.id)
        cur = sanctions.get(uid)
        if not cur or not cur.get("active"):
            return

        # Punishment intensity scales with severity: severity 4 → 40%,
        # severity 10 → the full 100% cap.
        confiscate_pct = min(CONFISCATION_MAX_PCT, severity * 10.0)
        stocks_taken, gems_taken = self._confiscate_punishment(member.id, confiscate_pct)

        old_rate = float(cur.get("tax_rate", 0))
        new_rate = old_rate
        if severity >= ESCALATION_SEVERITY:
            new_rate = min(MAX_TAX_RATE, old_rate + ESCALATION_STEP)
            cur["tax_rate"] = new_rate

        cur["escalations"] = cur.get("escalations", 0) + 1
        cur.setdefault("history", []).append({
            "type": "ai_punishment",
            "severity": severity,
            "reason": reason,
            "confiscate_pct": confiscate_pct,
            "stocks_taken": stocks_taken,
            "gems_taken": gems_taken,
            "old_rate": old_rate,
            "new_rate": new_rate,
            "timestamp": datetime.now(GST_TZ).isoformat(),
        })
        save_sanctions(sanctions)

        if stocks_taken:
            loss_desc = ", ".join(f"{v:,} {k}" for k, v in stocks_taken.items())
        elif gems_taken:
            loss_desc = f"{gems_taken:,} 💎"
        else:
            loss_desc = "nothing (they had no assets left to seize)"

        rate_line = f" Their sanction tax was also raised to {new_rate:g}%." if new_rate != old_rate else ""

        await self._dm_via_roaster(
            member,
            f"[SYSTEM: AI compliance monitoring just caught continued bad behavior from "
            f"{member.display_name} ({reason}, severity {severity}/10). As punishment, {loss_desc} "
            f"was just seized directly from their account/portfolio ({confiscate_pct:g}% confiscation)."
            f"{rate_line} Deliver this news brutally, under 60 words.]",
            f"🚨 AI monitoring flagged continued violations ({reason}). Seized: {loss_desc} ({confiscate_pct:g}%).{rate_line}",
            seed_text="ai punishment",
        )

    # ══════════════════════════════════════════════
    #  AI SCAN CYCLE
    #  Runs on the same ~15-minute cadence as stocks.py's AI market scan
    #  (5-min ticks, AI decision every 3rd tick). Each cycle, every active
    #  AI-monitored sanction with buffered messages gets evaluated once.
    # ══════════════════════════════════════════════
    @tasks.loop(minutes=SCAN_INTERVAL_MINUTES)
    async def ai_monitor_loop(self):
        if not _GEMINI_KEY_CYCLE:
            return
        sanctions = load_sanctions()
        for uid, s in list(sanctions.items()):
            if not s.get("active") or not s.get("ai_monitor"):
                continue
            buf = self._monitor_buffers.get(int(uid))
            if not buf:
                continue
            messages = list(buf)
            buf.clear()

            member = None
            for guild in self.client.guilds:
                member = guild.get_member(int(uid))
                if member:
                    break
            if not member:
                continue

            await self._evaluate_monitor(member, s, messages)
            await asyncio.sleep(1)

    @ai_monitor_loop.before_loop
    async def before_ai_monitor(self):
        await self.client.wait_until_ready()

    # ══════════════════════════════════════════════
    #  WEEKLY AUTO-TAX
    #  Once every 7 days, takes tax_rate% of each sanctioned user's CURRENT
    #  balance (whatever it's from — work, daily, business, stocks, etc.)
    #  straight into the sanction pool, and notifies them via roaster.
    # ══════════════════════════════════════════════
    @tasks.loop(hours=24)
    async def weekly_tax_loop(self):
        state = _load(WEEKLY_TAX_FILE, {"last_run": None})
        now = datetime.now(GST_TZ)

        last_run = None
        if state.get("last_run"):
            try:
                last_run = datetime.fromisoformat(state["last_run"])
            except Exception:
                last_run = None

        if last_run and (now - last_run) < timedelta(days=7):
            return

        sanctions = load_sanctions()
        active = {uid: s for uid, s in sanctions.items() if s.get("active")}

        total_collected = 0
        for uid, s in active.items():
            rate = float(s.get("tax_rate", 0))
            if rate <= 0:
                continue
            bal = get_balance(uid)
            if bal <= 0:
                continue
            taxed = round(bal * (rate / 100))
            if taxed <= 0:
                continue

            update_balance(int(uid), -taxed)
            add_gems_to_pool(taxed)
            total_collected += taxed

            member = None
            for guild in self.client.guilds:
                member = guild.get_member(int(uid))
                if member:
                    break
            if member:
                await self._dm_via_roaster(
                    member,
                    f"[SYSTEM: Weekly sanction tax was just collected from {member.display_name} — "
                    f"{taxed} Gems ({rate:g}%) — for their ongoing punishment "
                    f"('{s.get('offence', 'misbehaving')}'). Mock them about it, under 50 words.]",
                    f"💸 Your weekly sanction tax of **{taxed:,}** 💎 ({rate:g}%) has been collected.",
                    seed_text="weekly tax collected",
                )
                await asyncio.sleep(1)

        state["last_run"] = now.isoformat()
        _save(WEEKLY_TAX_FILE, state)
        if active:
            print(f"[Taxes] Weekly tax run collected {total_collected:,} 💎 from {len(active)} sanctioned user(s).")

    @weekly_tax_loop.before_loop
    async def before_weekly_tax(self):
        await self.client.wait_until_ready()


async def setup(client):
    await client.add_cog(Taxes(client))
