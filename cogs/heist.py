import discord
from discord import app_commands
from discord.ext import commands
import json
import os
import random
import asyncio
from datetime import datetime, timedelta, timezone


def parse_dt(value: str):
    """Parse an ISO timestamp and return a naive datetime.

    Normalises any offset-aware values to naive UTC so subtraction
    against datetime.now()/utcnow() never raises a TypeError.
    """
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt

# ================== DATA UTILITIES ==================
ECONOMY_FILE = "economy.json"
HEISTS_FILE = "heists.json"

def load_economy():
    if not os.path.exists(ECONOMY_FILE):
        return {}
    try:
        with open(ECONOMY_FILE, "r") as f:
            return json.load(f)
    except:
        return {}

def save_economy(data):
    with open(ECONOMY_FILE, "w") as f:
        json.dump(data, f, indent=4)

def load_heists():
    if not os.path.exists(HEISTS_FILE):
        return {}
    try:
        with open(HEISTS_FILE, "r") as f:
            return json.load(f)
    except:
        return {}

def save_heists(data):
    try:
        with open(HEISTS_FILE, "w") as f:
            json.dump(data, f, indent=4)
    except Exception as e:
        print(f"Failed to persist heists: {e}")

def get_profile(data, user_id):
    uid = str(user_id)
    if uid not in data:
        data[uid] = {}
    p = data[uid]
    p.setdefault("balance", 0)
    p.setdefault("shifts_worked", 0)
    p.setdefault("jail_until", None)
    return p

def get_jail_time(profile):
    """Returns remaining jail time as a timedelta or None if not jailed."""
    jail_until_str = profile.get("jail_until")
    if not jail_until_str:
        return None
    try:
        jail_until = parse_dt(jail_until_str)
        now = datetime.utcnow()
        if now < jail_until:
            return jail_until - now
    except (ValueError, TypeError):
        pass
    return None


# ================== INTERACTIVE BUTTON INTERFACE ==================
class HeistJoinView(discord.ui.View):
    def __init__(self, cog, guild_id, host_id, target_name):
        super().__init__(timeout=120.0) # Matches the 2-minute window
        self.cog = cog
        self.guild_id = guild_id
        self.host_id = host_id
        self.target_name = target_name

    @discord.ui.button(label="Jump In Getaway Van 🚐", style=discord.ButtonStyle.green, custom_id="join_heist_btn")
    async def join_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        user = interaction.user
        guild_heist = self.cog.active_heists.get(self.guild_id)

        if not guild_heist:
            return await interaction.response.send_message("❌ This heist has already concluded or expired!", ephemeral=True)

        if user.id in guild_heist["crew"]:
            return await interaction.response.send_message("❌ You are already in the getaway van! Sit tight.", ephemeral=True)

        data = load_economy()
        p = get_profile(data, user.id)

        # Jail verification
        remaining_jail = get_jail_time(p)
        if remaining_jail:
            minutes_left = int(remaining_jail.total_seconds() // 60)
            return await interaction.response.send_message(f"🚨 You are strictly locked down in **Jail** for another `{minutes_left}m`. You can't escape to join this heist!", ephemeral=True)

        # Balance verification
        if p["balance"] < self.cog.ENTRY_FEE:
            return await interaction.response.send_message(f"❌ You need at least **${self.cog.ENTRY_FEE:,}** to chip into the gear and entry pool.", ephemeral=True)

        # Deduct entry fee and append to roster
        p["balance"] -= self.cog.ENTRY_FEE
        save_economy(data)

        guild_heist["crew"].append(user.id)
        self.cog._persist_heists()

        # Calculate updated metrics dynamically
        crew_count = len(guild_heist["crew"])
        success_chance = min(self.cog.BASE_CHANCE + ((crew_count - 1) * self.cog.PER_PLAYER_BOOST), self.cog.MAX_CHANCE)
        total_payout = self.cog.BASE_REWARD + (crew_count * 2500)

        # Update the public message live
        embed = interaction.message.embeds[0]
        crew_mentions = "\n".join([f"• <@{uid}>" for uid in guild_heist["crew"]])

        embed.set_field_at(0, name="👥 Active Crew Roster", value=crew_mentions, inline=False)
        embed.set_field_at(1, name="📊 Computed Analytics", value=f"📈 **Success Probability:** `{success_chance}%` (Capped at {self.cog.MAX_CHANCE}%)\n💰 **Total Target Bounty:** `${total_payout:,}`", inline=False)

        await interaction.response.edit_message(embed=embed, view=self)


# ================== CORE COG FEATURE ==================
class Heist(commands.Cog):
    def __init__(self, client):
        self.client = client
        self.active_heists = {} # Guild ID map to capture active state

        # Configurable Balance and Scaling Mechanics
        self.SETUP_FEE = 1500       # Host investment cost
        self.ENTRY_FEE = 500        # Additional companion cost
        self.BASE_REWARD = 30000    # Starting split pool money
        self.BASE_CHANCE = 20       # Base probability if solo (%)
        self.PER_PLAYER_BOOST = 15  # Percent increase per added user
        self.MAX_CHANCE = 85        # Cap constraint (%)
        self.JAIL_HOURS = 2         # Cooldown penalty for failures

        self.TARGETS = [
            "The Discord Federal Reserve Vault",
            "Edwin's Secret Underground Cold-Storage Safe",
            "The Global Decentralized Crypto Citadel",
            "The Velvet Luxury Train Cargo Hold",
            "The High-Security Casino Mint House"
        ]

        self.FAIL_STORIES = [
            "An accidental alarm was triggered when someone sneezed directly into a sound-sensitive laser grid.",
            "The escape driver was playing video games on his phone and completely missed the getaway signal.",
            "The thermal drills overheated and exploded, attracting a specialized SWAT defense squad.",
            "A security guard stumbled into the vault while looking for his lost coffee mug."
        ]

    # ─────────────────────────────────────────────
    #  PERSISTENCE + CRASH RECOVERY
    # ─────────────────────────────────────────────
    def _persist_heists(self):
        """Write the current in-memory heists to disk (keys are stringified)."""
        save_heists({str(gid): h for gid, h in self.active_heists.items()})

    async def cog_load(self):
        """On startup, recover any heists that were in progress before a restart."""
        stored = load_heists()
        if not stored:
            return
        self.client.loop.create_task(self._recover_heists(stored))

    async def _recover_heists(self, stored: dict):
        await self.client.wait_until_ready()
        now = datetime.utcnow()

        for gid_str, heist in stored.items():
            try:
                guild_id = int(gid_str)
            except (TypeError, ValueError):
                continue

            resolve_at_str = heist.get("resolve_at")
            resolve_at = None
            if resolve_at_str:
                try:
                    resolve_at = parse_dt(resolve_at_str)
                except (ValueError, TypeError):
                    resolve_at = None

            # If we can still honour the original window, reschedule resolution.
            if resolve_at and resolve_at > now:
                self.active_heists[guild_id] = heist
                delay = (resolve_at - now).total_seconds()
                self.client.loop.create_task(self._schedule_resolution(guild_id, delay))
            else:
                # Window elapsed while the bot was offline — we can't fairly
                # resume it, so refund everyone and drop it.
                await self._refund_heist(heist)

        self._persist_heists()

    async def _refund_heist(self, heist: dict):
        """Return the setup fee to the host and the entry fee to each joiner."""
        host = heist.get("host")
        crew = heist.get("crew", [])
        data = load_economy()
        for uid in crew:
            prof = get_profile(data, uid)
            refund = self.SETUP_FEE if uid == host else self.ENTRY_FEE
            prof["balance"] += refund
        save_economy(data)

        channel_id = heist.get("channel_id")
        if channel_id:
            channel = self.client.get_channel(channel_id)
            if channel:
                try:
                    await channel.send(
                        "♻️ A heist that was interrupted by a restart has been cancelled. "
                        "All entry and setup fees were refunded."
                    )
                except Exception:
                    pass

    async def _schedule_resolution(self, guild_id: int, delay: float):
        if delay > 0:
            await asyncio.sleep(delay)
        await self._resolve_heist(guild_id)

    async def _resolve_heist(self, guild_id: int):
        """Resolve a heist: roll the dice, pay out or jail the crew, clean up."""
        if guild_id not in self.active_heists:
            return

        try:
            heist_data = self.active_heists.get(guild_id, {})
            crew_ids = heist_data.get("crew", [])
            target = heist_data.get("target", "the target")
            channel_id = heist_data.get("channel_id")
            channel = self.client.get_channel(channel_id) if channel_id else None
            if channel is None:
                return

            if not crew_ids:
                try:
                    await channel.send("🚫 The heist fell apart — nobody showed up to the getaway van.")
                except Exception:
                    pass
                return

            crew_count = len(crew_ids)
            final_chance = min(self.BASE_CHANCE + ((crew_count - 1) * self.PER_PLAYER_BOOST), self.MAX_CHANCE)
            roll = random.randint(1, 100)

            status_msg = await channel.send(f"⚡ **The crew has arrived at {target}. Stealth parameters are being processed...**")
            await asyncio.sleep(3)

            data = load_economy()

            if roll <= final_chance:
                # === SUCCESS STRAT ===
                total_pot = self.BASE_REWARD + (crew_count * 2500)
                payout_per_person = total_pot // crew_count

                crew_mentions = ", ".join([f"<@{uid}>" for uid in crew_ids])

                for uid in crew_ids:
                    prof = get_profile(data, uid)
                    prof["balance"] += payout_per_person
                    prof["heists_won"] = prof.get("heists_won", 0) + 1
                    prof["total_earned"] = prof.get("total_earned", 0) + payout_per_person

                save_economy(data)

                success_embed = discord.Embed(
                    title="🏆 HEIST EXECUTION: SUCCESSFUL OUTCOME!",
                    description=f"The crew cleanly bypassed system firewalls and security patrols, escaping completely undetected!",
                    color=discord.Color.gold()
                )
                success_embed.add_field(name="💰 Loot Distribution Board", value=f"Total Extracted Value: **${total_pot:,}**\nEach Crew Member Cut: **+${payout_per_person:,}**", inline=False)
                success_embed.add_field(name="🚐 Operatives En-Route", value=crew_mentions, inline=False)
                await status_msg.edit(content=None, embed=success_embed)

            else:
                # === FAILURE STRAT ===
                story = random.choice(self.FAIL_STORIES)
                jail_expiry = (datetime.utcnow() + timedelta(hours=self.JAIL_HOURS)).isoformat()

                crew_fines = []
                for uid in crew_ids:
                    prof = get_profile(data, uid)
                    current_bal = prof["balance"]
                    fine_amount = max(1000, int(current_bal * 0.15))
                    if prof["balance"] >= fine_amount:
                        prof["balance"] -= fine_amount
                    else:
                        fine_amount = prof["balance"]
                        prof["balance"] = 0

                    prof["jail_until"] = jail_expiry
                    crew_fines.append(f"• <@{uid}>: Charged Fine of **-${fine_amount:,}** + Sentenced to Jail 👮‍♂️")

                save_economy(data)

                fail_embed = discord.Embed(
                    title="🚨 HEIST EXECUTION: BUSTED!",
                    description=f"**Operational failure!** {story}\n\nThe local task force intercepted the perimeter escape route and locked down all escape vectors.",
                    color=discord.Color.red()
                )
                fail_embed.add_field(name="📝 Police Blotter & Penalties", value="\n".join(crew_fines), inline=False)
                fail_embed.set_footer(text=f"Jail sentence lengths are locked for exactly {self.JAIL_HOURS} hours across all network systems.")
                await status_msg.edit(content=None, embed=fail_embed)
        finally:
            # Ensure the guild is never left permanently stuck in a planning state
            self.active_heists.pop(guild_id, None)
            self._persist_heists()

    heist_group = app_commands.Group(name="heist", description="Organize coordinated high-stakes operations.")

    @heist_group.command(name="start", description="Invest capital to stage a massive cooperative robbery in your server.")
    async def heist_start(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        user = interaction.user

        if guild_id in self.active_heists:
            return await interaction.response.send_message("🚨 An operation is already being planned or executed in this server! Check chat.", ephemeral=True)

        data = load_economy()
        p = get_profile(data, user.id)

        # Jail validation
        remaining_jail = get_jail_time(p)
        if remaining_jail:
            minutes_left = int(remaining_jail.total_seconds() // 60)
            return await interaction.response.send_message(f"🚨 You are stuck in **Jail** for another `{minutes_left}m`. You cannot plot a operation from a cell!", ephemeral=True)

        # Setup cost validation
        if p["balance"] < self.SETUP_FEE:
            return await interaction.response.send_message(f"❌ Setting up an operation requires **${self.SETUP_FEE:,}** to purchase insider maps and gear blueprints.", ephemeral=True)

        # Deduct setup fee and initialize the structure
        p["balance"] -= self.SETUP_FEE
        save_economy(data)

        target = random.choice(self.TARGETS)
        resolve_at = (datetime.utcnow() + timedelta(seconds=120)).isoformat()
        self.active_heists[guild_id] = {
            "host": user.id,
            "crew": [user.id],
            "target": target,
            "message_id": None,
            "channel_id": interaction.channel_id,
            "resolve_at": resolve_at,
        }
        self._persist_heists()

        # Create recruitment layout
        embed = discord.Embed(
            title=f"🕵️‍♂️ HEIST PLANNING STAGE: {target.upper()}",
            description=f"**<@{user.id}>** has invested `${self.SETUP_FEE:,}` to bypass core security blueprints. The getaway van is waiting in chat!",
            color=discord.Color.dark_purple()
        )
        embed.add_field(name="👥 Active Crew Roster", value=f"• {user.mention}", inline=False)
        embed.add_field(name="📊 Computed Analytics", value=f"📈 **Success Probability:** `{self.BASE_CHANCE}%` (Scales with crew sizes)\n💰 **Total Target Bounty:** `${self.BASE_REWARD + 2500:,}`", inline=False)
        embed.set_footer(text="Sign-up phase concludes in 2 minutes. Click below to participate!")

        view = HeistJoinView(self, guild_id, user.id, target)
        await interaction.response.send_message(embed=embed, view=view)

        # Save reference response so we can cleanly close down inputs later
        msg = await interaction.original_response()
        if guild_id in self.active_heists:
            self.active_heists[guild_id]["message_id"] = msg.id
            self._persist_heists()

        # Wait out countdown safely
        await asyncio.sleep(120)

        # Clean check inside memory array
        if guild_id not in self.active_heists:
            return

        # Handle UI teardown cleanly before resolving
        try:
            view.clear_items()
            disabled_embed = msg.embeds[0]
            disabled_embed.set_footer(text="🚨 Sign-up phase closed. Execution underway...")
            await msg.edit(embed=disabled_embed, view=None)
        except Exception:
            pass

        await self._resolve_heist(guild_id)


async def setup(client):
    await client.add_cog(Heist(client))