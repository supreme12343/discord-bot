import discord
from discord import app_commands, ui
from discord.ext import commands
import json
import os
import secrets
from datetime import datetime
from aiohttp import web
import asyncio

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ACTIVE_TRADES_FILE = os.path.join(BASE_DIR, "active_trades.json")
SEASON_STATE_FILE = os.path.join(BASE_DIR, "season_state.json")
LEVELING_STATE_FILE = os.path.join(BASE_DIR, "leveling_state.json")
AUTH_TOKENS_FILE = os.path.join(BASE_DIR, "auth_tokens.json")
WISHLISTS_FILE = os.path.join(BASE_DIR, "wishlists.json")
COSMETICS_FILE = os.path.join(BASE_DIR, "cosmetics.json")

DASHBOARD_URL = os.environ.get("DASHBOARD_URL", "https://discord-bot.replit.app")
if not DASHBOARD_URL.startswith("http"):
    DASHBOARD_URL = "http://localhost:8080"


def _read_json(path_file: str) -> dict:
    if not os.path.exists(path_file):
        return {}
    try:
        with open(path_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _write_json(path_file: str, data: dict):
    try:
        with open(path_file, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def _generate_token(user_id: int, username: str) -> str:
    tokens = _read_json(AUTH_TOKENS_FILE)
    token = secrets.token_urlsafe(24)
    now = datetime.utcnow()
    tokens[token] = {
        "user_id": str(user_id),
        "username": username,
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(days=7)).isoformat(),
    }
    _write_json(AUTH_TOKENS_FILE, tokens)
    return token


class TradeSenderDMView(ui.View):
    def __init__(self, trade_id: str, sender_id: str):
        super().__init__(timeout=86400)
        self.trade_id = trade_id
        self.sender_id = sender_id
        trade_url = f"{DASHBOARD_URL}/trade?trade_id={trade_id}&user_id={sender_id}"
        self.add_item(ui.Button(label="🔵 View in Trade Dash", url=trade_url, style=discord.ButtonStyle.link))

    @ui.button(label="❌ Cancel Offer", style=discord.ButtonStyle.danger)
    async def cancel_button(self, interaction: discord.Interaction, button: ui.Button):
        if str(interaction.user.id) != self.sender_id:
            await interaction.response.send_message("❌ Only the sender can cancel this offer.", ephemeral=True)
            return

        trades = _read_json(ACTIVE_TRADES_FILE)
        trade = trades.get(self.trade_id)
        if not trade or trade.get("status") in ("completed", "cancelled"):
            await interaction.response.send_message("⚠️ This trade is no longer active.", ephemeral=True)
            return

        trade["status"] = "cancelled"
        _write_json(ACTIVE_TRADES_FILE, trades)
        button.disabled = True
        await interaction.response.edit_message(content=f"❌ **Trade #{self.trade_id} Cancelled.**", view=self)


class TradeOfferDMView(ui.View):
    def __init__(self, trade_id: str, receiver_id: str):
        super().__init__(timeout=86400)
        self.trade_id = trade_id
        self.receiver_id = receiver_id
        trade_url = f"{DASHBOARD_URL}/trade?trade_id={trade_id}&user_id={receiver_id}"
        self.add_item(ui.Button(label="🔵 View in Trade Dash", url=trade_url, style=discord.ButtonStyle.link))

    @ui.button(label="✅ Accept Offer", style=discord.ButtonStyle.success)
    async def accept_button(self, interaction: discord.Interaction, button: ui.Button):
        if str(interaction.user.id) != self.receiver_id:
            await interaction.response.send_message("❌ Only the recipient can accept this offer.", ephemeral=True)
            return

        trades = _read_json(ACTIVE_TRADES_FILE)
        trade = trades.get(self.trade_id)
        if not trade or trade.get("status") in ("completed", "cancelled", "expired"):
            await interaction.response.send_message("⚠️ This trade is no longer active.", ephemeral=True)
            return

        # Direct user to trade room to complete anti-scam review
        trade_url = f"{DASHBOARD_URL}/trade?trade_id={self.trade_id}&user_id={self.receiver_id}"
        await interaction.response.send_message(
            f"✅ **Trade offer opened!** To protect against scams, complete the 5-second final verification on your Trade Dashboard:\n{trade_url}",
            ephemeral=True
        )

    @ui.button(label="❌ Decline", style=discord.ButtonStyle.danger)
    async def decline_button(self, interaction: discord.Interaction, button: ui.Button):
        if str(interaction.user.id) != self.receiver_id:
            await interaction.response.send_message("❌ Only the recipient can decline.", ephemeral=True)
            return

        trades = _read_json(ACTIVE_TRADES_FILE)
        if self.trade_id in trades:
            trades[self.trade_id]["status"] = "cancelled"
            _write_json(ACTIVE_TRADES_FILE, trades)

        button.disabled = True
        await interaction.response.edit_message(content="❌ **Trade Offer Declined.**", view=self)


class TradeLaunchView(ui.View):
    def __init__(self, trade_url: str):
        super().__init__(timeout=300)
        self.add_item(ui.Button(label="🤝 Open Trade Floor", url=trade_url, style=discord.ButtonStyle.link))


def _format_offer_summary(offer: dict) -> str:
    lines = []
    gems = offer.get("gems", 0)
    if gems > 0:
        lines.append(f"💎 **{gems:,}** Gems")
    stocks = offer.get("stocks", {})
    for sym, sh in stocks.items():
        if sh > 0:
            lines.append(f"📈 **{sh:,}** shares of **{sym}**")
    vehicles = offer.get("vehicles", [])
    for v in vehicles:
        lines.append(f"🏎️ **{v}**")
    cosmetics = offer.get("cosmetics", [])
    for c in cosmetics:
        lines.append(f"👑 **{c.get('item_id', c)}** (x{c.get('quantity', 1)})")
    return "\n".join(lines) if lines else "_Nothing selected_"


class Trading(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.bot.loop.create_task(self.trade_expiry_monitor())

    async def trade_expiry_monitor(self):
        """Checks trades every 60s for 1h warnings and 24h auto-expiry."""
        await self.bot.wait_until_ready()
        while not self.bot.is_closed():
            try:
                trades = _read_json(ACTIVE_TRADES_FILE)
                now = datetime.utcnow()
                updated = False

                for tid, trade in list(trades.items()):
                    if trade.get("status") not in ("negotiating", "locked", "pending"):
                        continue

                    exp_str = trade.get("expires_at")
                    if not exp_str:
                        continue

                    try:
                        exp_dt = datetime.fromisoformat(exp_str.replace("Z", "+00:00")).replace(tzinfo=None)
                    except Exception:
                        continue

                    secs_left = (exp_dt - now).total_seconds()

                    # 1 Hour Reminder Notification
                    if 0 < secs_left <= 3600 and not trade.get("one_hour_warned"):
                        trade["one_hour_warned"] = True
                        updated = True
                        for uid in [trade.get("sender_id"), trade.get("receiver_id")]:
                            try:
                                u = await self.bot.fetch_user(int(uid))
                                if u:
                                    t_url = f"{DASHBOARD_URL}/trade?trade_id={tid}&user_id={uid}"
                                    embed = discord.Embed(
                                        title="⏰ Trade Offer Expiring Soon!",
                                        description=f"Your trade **#{tid}** will expire in **less than 1 hour**!\n\n[Open Trade Dashboard to finish or cancel]({t_url})",
                                        color=discord.Color.gold(),
                                    )
                                    await u.send(embed=embed)
                            except Exception:
                                pass

                    # Auto-Expiry after 24h
                    if secs_left <= 0:
                        trade["status"] = "expired"
                        updated = True
                        for uid in [trade.get("sender_id"), trade.get("receiver_id")]:
                            try:
                                u = await self.bot.fetch_user(int(uid))
                                if u:
                                    embed = discord.Embed(
                                        title="⌛ Trade Proposal Expired",
                                        description=f"Trade **#{tid}** has automatically expired after 24 hours of inactivity.",
                                        color=discord.Color.dark_gray(),
                                    )
                                    await u.send(embed=embed)
                            except Exception:
                                pass

                if updated:
                    _write_json(ACTIVE_TRADES_FILE, trades)
            except Exception as e:
                print(f"Error in trade expiry monitor: {e}")

            await asyncio.sleep(60)

    # ══════════════════════════════════════════════════════════════════════════
    #  /trade  — Open the Server Trade Directory / Browse Screen
    # ══════════════════════════════════════════════════════════════════════════
    @app_commands.command(name="trade", description="Open the Universal Trading Directory to browse players and trade anything.")
    async def trade_command(self, interaction: discord.Interaction, user: discord.Member = None):
        sender_id = str(interaction.user.id)

        # If specific user targeted
        if user and user.id != interaction.user.id and not user.bot:
            trade_id = f"TRD-{secrets.token_hex(4).upper()}"
            trades = _read_json(ACTIVE_TRADES_FILE)
            receiver_id = str(user.id)

            trades[trade_id] = {
                "trade_id": trade_id,
                "sender_id": sender_id,
                "receiver_id": receiver_id,
                "sender_username": interaction.user.display_name,
                "receiver_username": user.display_name,
                "sender_offer": {"gems": 0, "stocks": {}, "vehicles": [], "businesses": [], "cosmetics": []},
                "receiver_offer": {"gems": 0, "stocks": {}, "vehicles": [], "businesses": [], "cosmetics": []},
                "sender_locked": False,
                "receiver_locked": False,
                "locked_at": None,
                "sender_accepted": False,
                "receiver_accepted": False,
                "status": "negotiating",
                "messages": [],
                "expires_at": datetime.utcnow().isoformat(),
                "created_at": datetime.utcnow().isoformat(),
                "updated_at": datetime.utcnow().isoformat(),
            }
            _write_json(ACTIVE_TRADES_FILE, trades)

            web_url = f"{DASHBOARD_URL}/trade?trade_id={trade_id}&user_id={sender_id}"
            embed = discord.Embed(
                title="🤝 Universal Trade Initiated!",
                description=(
                    f"**{interaction.user.mention}** started a trade with **{user.mention}**!\n\n"
                    f"Both players can trade **Gems, Meme Stocks, Vehicles, Cosmetics & Pets** with full anti-scam locking.\n\n"
                    f"Trade ID: `{trade_id}`"
                ),
                color=discord.Color.from_rgb(227, 193, 130),
            )
            view = TradeLaunchView(web_url)
            await interaction.response.send_message(f"{user.mention}", embed=embed, view=view)

            # Send DM to the recipient with Accept/Decline/View buttons
            try:
                dm_view = TradeOfferDMView(trade_id, receiver_id)
                dm_embed = discord.Embed(
                    title="🤝 New Trade Offer!",
                    description=f"**{interaction.user.display_name}** wants to trade with you! Click below to view the offer.",
                    color=discord.Color.from_rgb(227, 193, 130),
                )
                await user.send(embed=dm_embed, view=dm_view)
            except Exception:
                pass
        else:
            # Open the Directory
            web_url = f"{DASHBOARD_URL}/trade?user_id={sender_id}"
            embed = discord.Embed(
                title="🤝 Universal Trade Directory",
                description=(
                    "Browse all players with tradable assets (Meme Stocks, Vehicles, Cosmetics, Gems).\n"
                    "Inspect any player's inventory and send customized trade offers directly to their DMs!"
                ),
                color=discord.Color.from_rgb(227, 193, 130),
            )
            view = TradeLaunchView(web_url)
            await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    # ══════════════════════════════════════════════════════════════════════════
    #  /season  — Season Pass Progress
    # ══════════════════════════════════════════════════════════════════════════
    @app_commands.command(name="season", description="View your Season Pass level, XP, and grand prize.")
    async def season_command(self, interaction: discord.Interaction):
        uid = str(interaction.user.id)
        season_state = _read_json(SEASON_STATE_FILE)
        level_state = _read_json(LEVELING_STATE_FILE)

        user_data = level_state.get(uid, {
            "season_xp": 0,
            "season_level": 1,
            "lifetime_xp": 0,
            "claimed_rewards": [],
            "active_title": "Initiate",
            "badges": [],
            "passive_booster_pct": 0,
        })

        s_num = season_state.get("current_season", 1)
        s_theme = season_state.get("theme_name", "Season 1: Neon Underworld")
        s_icon = season_state.get("theme_icon", "🏆")
        xp = user_data.get("season_xp", 0)
        level = user_data.get("season_level", 1)
        booster = user_data.get("passive_booster_pct", 0)

        tiers = [0, 250, 600, 1100, 1800, 2700, 3800, 5100, 6600, 8500]
        next_xp = tiers[min(level, 9)] if level < 10 else 8500
        pct = min(100, int((xp / max(1, next_xp)) * 100)) if level < 10 else 100
        filled = int(pct / 10)
        bar = "▰" * filled + "▱" * (10 - filled)

        embed = discord.Embed(
            title=f"{s_icon}  {s_theme} (Season {s_num})",
            description=(
                f"**Player**: {interaction.user.mention}\n"
                f"**Season Level**: `Level {level} / 10`\n"
                f"**Season XP**: `{xp:,}` / `{next_xp:,}` XP\n"
                f"`[{bar}]` **{pct}%**\n\n"
                f"🏎️ **Grand Prize**: **⚡ Cyber-Phantom Hypercar**\n"
                f"Permanent vehicle deposited directly to your Garage!\n\n"
                f"Earn XP by trading meme stocks, working, and completing universal trades."
            ),
            color=discord.Color.from_rgb(52, 211, 153),
            timestamp=datetime.utcnow(),
        )
        if booster > 0:
            embed.add_field(name="⚡ Active Season Booster", value=f"`+{booster}%` Permanent Income Multiplier", inline=True)

        season_url = f"{DASHBOARD_URL}/season?user_id={uid}"
        view = ui.View()
        view.add_item(ui.Button(label="🏆 Open Season Pass Ladder", url=season_url, style=discord.ButtonStyle.link))
        await interaction.response.send_message(embed=embed, view=view)

    # ══════════════════════════════════════════════════════════════════════════
    #  /wishlist  — Trade Wishlist
    # ══════════════════════════════════════════════════════════════════════════
    @app_commands.command(name="wishlist", description="Manage items you are actively looking to trade for.")
    @app_commands.describe(action="view, add, or remove", item="Name of item or vehicle")
    @app_commands.choices(action=[
        app_commands.Choice(name="view", value="view"),
        app_commands.Choice(name="add", value="add"),
        app_commands.Choice(name="remove", value="remove"),
    ])
    async def wishlist_command(self, interaction: discord.Interaction, action: str, item: str = None):
        uid = str(interaction.user.id)
        wishlists = _read_json(WISHLISTS_FILE)
        user_list = wishlists.get(uid, [])

        if action == "view":
            if not user_list:
                await interaction.response.send_message("📝 Your trade wishlist is empty. Add items using `/wishlist action:add item:Bugatti`!", ephemeral=True)
                return
            items_formatted = "\n".join([f"• **{x}**" for x in user_list])
            embed = discord.Embed(
                title="📝 Your Trade Wishlist",
                description=items_formatted,
                color=discord.Color.from_rgb(227, 193, 130),
            )
            await interaction.response.send_message(embed=embed, ephemeral=True)
        elif action == "add":
            if not item:
                await interaction.response.send_message("❌ Please specify an item name.", ephemeral=True)
                return
            if item not in user_list:
                user_list.append(item)
                wishlists[uid] = user_list
                _write_json(WISHLISTS_FILE, wishlists)
            await interaction.response.send_message(f"✅ Added **{item}** to your trade wishlist!", ephemeral=True)
        elif action == "remove":
            if not item:
                await interaction.response.send_message("❌ Please specify an item to remove.", ephemeral=True)
                return
            if item in user_list:
                user_list.remove(item)
                wishlists[uid] = user_list
                _write_json(WISHLISTS_FILE, wishlists)
                await interaction.response.send_message(f"🗑️ Removed **{item}** from your wishlist.", ephemeral=True)
            else:
                await interaction.response.send_message(f"⚠️ **{item}** was not in your wishlist.", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Trading(bot))
