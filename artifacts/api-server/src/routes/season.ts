import { Router, type Request, type Response } from "express";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { requireSession, requireAdmin } from "../lib/session.js";
import { calculateLevel, grantXp } from "../lib/leveling.js";

const router = Router();
const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

function readJson(file: string): any {
  const p = path.join(ROOT, file);
  if (!fs.existsSync(p)) return null;
  try { return JSON.parse(fs.readFileSync(p, "utf8")); } catch { return null; }
}

function writeJson(file: string, data: unknown) {
  const p = path.join(ROOT, file);
  try { fs.writeFileSync(p, JSON.stringify(data, null, 2)); } catch {}
}

export interface SeasonTier {
  level: number;
  xp_required: number;
  title: string;
  type: "gems" | "badge" | "title" | "booster" | "vehicle" | "cosmetic" | "pet";
  category?: string;
  reward_id: string;
  reward_name: string;
  reward_icon: string;
  reward_value: any;
  desc: string;
  image_url?: string;
  is_grand_prize?: boolean;
}

export const DEFAULT_SEASON_TIERS: SeasonTier[] = [
  {
    level: 1,
    xp_required: 0,
    title: "Street Initiate",
    type: "gems",
    category: "currency",
    reward_id: "s1_tier_1_gems",
    reward_name: "1,000 💎 Starter Stash",
    reward_icon: "💎",
    reward_value: 1000,
    desc: "Initial season signing bonus to get your trading started.",
  },
  {
    level: 2,
    xp_required: 250,
    title: "Neon Novice",
    type: "badge",
    category: "cosmetic",
    reward_id: "badge_s1_neon",
    reward_name: "Neon Syndicate Pin",
    reward_icon: "🥇",
    reward_value: { badge_id: "badge_s1_neon", name: "Neon Syndicate Pin" },
    desc: "Permanent profile badge proving your early Season 1 involvement.",
  },
  {
    level: 3,
    xp_required: 600,
    title: "Market Hustler",
    type: "gems",
    category: "currency",
    reward_id: "s1_tier_3_gems",
    reward_name: "5,000 💎 Bonus",
    reward_icon: "💎",
    reward_value: 5000,
    desc: "Liquid cash injection for meme stock margin or business fuel.",
  },
  {
    level: 4,
    xp_required: 1100,
    title: "Underworld Enforcer",
    type: "booster",
    category: "booster",
    reward_id: "s1_tier_4_booster",
    reward_name: "+2% Permanent Passive Booster",
    reward_icon: "⚡",
    reward_value: 2.0,
    desc: "Permanent +2% multiplier to all business and job income that stays across seasons!",
  },
  {
    level: 5,
    xp_required: 1800,
    title: "Syndicate Associate",
    type: "title",
    category: "cosmetic",
    reward_id: "title_s1_syndicate",
    reward_name: "Title: [Neon Syndicate]",
    reward_icon: "👑",
    reward_value: "Neon Syndicate",
    desc: "Exclusive seasonal title displayed next to your username in chat & leaderboards.",
  },
  {
    level: 6,
    xp_required: 2700,
    title: "High Roller",
    type: "gems",
    category: "currency",
    reward_id: "s1_tier_6_gems",
    reward_name: "25,000 💎 High-Roller Bag",
    reward_icon: "💎",
    reward_value: 25000,
    desc: "Major gem cache for high-volume trading and business acquisitions.",
  },
  {
    level: 7,
    xp_required: 3800,
    title: "Crime Boss",
    type: "title",
    category: "cosmetic",
    reward_id: "title_s1_shadow_tycoon",
    reward_name: "Title: [Shadow Tycoon]",
    reward_icon: "🕶️",
    reward_value: "Shadow Tycoon",
    desc: "Prestigious title proving dominance over the underworld economy.",
  },
  {
    level: 8,
    xp_required: 5100,
    title: "Apex Operator",
    type: "booster",
    category: "booster",
    reward_id: "s1_tier_8_booster",
    reward_name: "+5% Permanent Passive Booster",
    reward_icon: "🚀",
    reward_value: 5.0,
    desc: "Permanent +5% income multiplier that stacks forever across every future season!",
  },
  {
    level: 9,
    xp_required: 6600,
    title: "The Mastermind",
    type: "gems",
    category: "currency",
    reward_id: "s1_tier_9_gems",
    reward_name: "100,000 💎 War Chest",
    reward_icon: "💎",
    reward_value: 100000,
    desc: "Elite gem bankroll to cement your position on the Season 1 Hall of Fame.",
  },
  {
    level: 10,
    xp_required: 8500,
    title: "Underworld Legend",
    type: "vehicle",
    category: "vehicle",
    reward_id: "vehicle_cyber_phantom",
    reward_name: "⚡ Cyber-Phantom Hypercar (Grand Prize)",
    reward_icon: "🏎️",
    reward_value: {
      asset_key: "cyber_phantom",
      name: "Cyber-Phantom Hypercar",
      type: "hypercar",
      rarity: "Limited Seasonal",
      perk: "+15% Business Speed & Trade Prestige",
      is_seasonal: true,
      season: 1
    },
    desc: "LIMITED SEASON 1 GRAND PRIZE! Permanent vehicle added directly to your Garage. Can never be bought with gems — tradeable forever!",
    is_grand_prize: true,
  },
];

export function getSeasonTiers(): SeasonTier[] {
  const loaded = readJson("season_tiers.json");
  if (Array.isArray(loaded) && loaded.length > 0) return loaded;
  return DEFAULT_SEASON_TIERS;
}

// calculateLevel and grantXp are imported from ../lib/leveling.js
// Re-export them so old callers still work
export { calculateLevel, grantXp };

// ── GET /api/season/progress ──────────────────────────────────────────────────
router.get("/api/season/progress", requireSession, (req: Request, res: Response) => {
  const uid = String((req as any).user.user_id);
  const state = readJson("leveling_state.json") || {};
  const u = state[uid] || {
    season_xp: 0,
    season_level: 1,
    lifetime_xp: 0,
    claimed_rewards: [],
    active_title: "",
    unlocked_titles: [],
    badges: [],
    passive_booster_pct: 0,
  };

  const currentLevel = calculateLevel(u.season_xp || 0);
  const tiers = getSeasonTiers();
  const currentTier = tiers.find(t => t.level === currentLevel) || tiers[0];
  const nextTier = tiers.find(t => t.level === currentLevel + 1);

  const prevXpReq = currentTier.xp_required;
  const nextXpReq = nextTier ? nextTier.xp_required : currentTier.xp_required;
  const xpInLevel = Math.max(0, u.season_xp - prevXpReq);
  const xpNeeded = nextTier ? (nextXpReq - prevXpReq) : 1;
  const progressPct = nextTier ? Math.min(100, Math.round((xpInLevel / xpNeeded) * 100)) : 100;

  const seasonState = readJson("season_state.json") || {};

  res.json({
    ok: true,
    user_id: uid,
    season_number: seasonState.current_season || 1,
    theme_name: seasonState.theme_name || "Season 1: Neon Underworld",
    theme_icon: seasonState.theme_icon || "🏆",
    season_xp: u.season_xp || 0,
    season_level: currentLevel,
    lifetime_xp: u.lifetime_xp || 0,
    xp_to_next_level: nextTier ? Math.max(0, nextXpReq - u.season_xp) : 0,
    progress_pct: progressPct,
    claimed_rewards: u.claimed_rewards || [],
    active_title: u.active_title || "",
    unlocked_titles: u.unlocked_titles || [],
    badges: u.badges || [],
    passive_booster_pct: u.passive_booster_pct || 0,
    tiers: tiers.map(t => ({
      ...t,
      unlocked: currentLevel >= t.level,
      claimed: (u.claimed_rewards || []).includes(t.level),
    })),
  });
});

// ── GET /api/season/tiers ─────────────────────────────────────────────────────
router.get("/api/season/tiers", (_req: Request, res: Response) => {
  const seasonState = readJson("season_state.json") || {};
  res.json({
    ok: true,
    season_number: seasonState.current_season || 1,
    theme_name: seasonState.theme_name || "Season 1: Neon Underworld",
    tiers: getSeasonTiers(),
  });
});

// ── POST /api/season/claim ────────────────────────────────────────────────────
router.post("/api/season/claim", requireSession, (req: Request, res: Response) => {
  const uid = String((req as any).user.user_id);
  const targetLevel = Number(req.body?.level);
  const tiers = getSeasonTiers();

  if (!targetLevel || isNaN(targetLevel) || targetLevel < 1 || targetLevel > tiers.length) {
    res.status(400).json({ ok: false, error: "Invalid tier level specified" });
    return;
  }

  const tier = tiers.find(t => t.level === targetLevel);
  if (!tier) {
    res.status(404).json({ ok: false, error: "Tier not found" });
    return;
  }

  const state = readJson("leveling_state.json") || {};
  if (!state[uid]) {
    state[uid] = {
      season_xp: 0,
      season_level: 1,
      lifetime_xp: 0,
      claimed_rewards: [],
      active_title: "",
      unlocked_titles: [],
      badges: [],
      passive_booster_pct: 0,
    };
  }

  const u = state[uid];
  const userLevel = calculateLevel(u.season_xp || 0);

  if (userLevel < tier.level) {
    res.status(400).json({
      ok: false,
      error: `Locked! You need Level ${tier.level} (${tier.xp_required} XP) to claim this, but you are Level ${userLevel}.`
    });
    return;
  }

  if (u.claimed_rewards.includes(tier.level)) {
    res.status(400).json({ ok: false, error: "Reward already claimed!" });
    return;
  }

  // Grant the reward based on type
  if (tier.type === "gems") {
    const econ = readJson("economy.json") || {};
    if (!econ[uid]) econ[uid] = { balance: 0, daily_streak: 1 };
    econ[uid].balance = (econ[uid].balance || 0) + Number(tier.reward_value);
    writeJson("economy.json", econ);
  } else if (tier.type === "title") {
    if (!u.unlocked_titles.includes(tier.reward_value)) {
      u.unlocked_titles.push(tier.reward_value);
    }
    u.active_title = tier.reward_value;
  } else if (tier.type === "badge") {
    if (!u.badges.includes(tier.reward_id)) {
      u.badges.push(tier.reward_id);
    }
  } else if (tier.type === "booster") {
    u.passive_booster_pct = (u.passive_booster_pct || 0) + Number(tier.reward_value);
  } else if (tier.type === "cosmetic") {
    const cosm = readJson("cosmetics.json") || {};
    if (!Array.isArray(cosm[uid])) cosm[uid] = [];
    const existing = cosm[uid].find((c: any) => c.item_id === tier.reward_id);
    if (existing) {
      existing.quantity = (existing.quantity || 1) + 1;
    } else {
      cosm[uid].push({
        item_id: tier.reward_id,
        category: "cosmetics",
        name: tier.reward_name,
        rarity: tier.reward_value?.rarity || "Rare",
        quantity: 1,
        image_url: tier.image_url || "",
        desc: tier.desc || "",
      });
    }
    writeJson("cosmetics.json", cosm);
  } else if (tier.type === "pet") {
    const pets = readJson("pets.json") || {};
    pets[uid] = {
      species: tier.reward_value?.species || "cyber_wolf",
      name: tier.reward_name,
      stats: { hunger: 100, happiness: 100, hygiene: 100 },
      xp: 0,
      level: 1,
      last_interaction: new Date().toISOString(),
    };
    writeJson("pets.json", pets);
  } else if (tier.type === "vehicle") {
    // Permanent vehicle deposit to garage.json (stackable duplicates allowed!)
    const garage = readJson("garage.json") || {};
    if (!Array.isArray(garage[uid])) garage[uid] = [];
    const assetKey = typeof tier.reward_value === "object" ? (tier.reward_value.asset_key || "cyber_phantom") : String(tier.reward_value);
    const customName = typeof tier.reward_value === "object" ? (tier.reward_value.name || tier.reward_name) : tier.reward_name;
    garage[uid].push({
      asset_key: assetKey,
      purchased_at: new Date().toISOString(),
      is_seasonal: true,
      season: tier.reward_value?.season || 1,
      custom_name: customName,
      image_url: tier.image_url || "",
    });
    writeJson("garage.json", garage);
  }

  u.claimed_rewards.push(tier.level);
  writeJson("leveling_state.json", state);

  res.json({
    ok: true,
    message: `🎉 Claimed Level ${tier.level} Reward: ${tier.reward_name}!`,
    tier,
    claimed_rewards: u.claimed_rewards,
  });
});

// ── POST /api/season/grant_xp ─────────────────────────────────────────────────
router.post("/api/season/grant_xp", requireAdmin, (req: Request, res: Response) => {
  const uid = String(req.body?.user_id || "").trim();
  const amount = Number(req.body?.amount || 0);
  const source = String(req.body?.source || "admin_grant");

  if (!uid || isNaN(amount) || amount <= 0) {
    res.status(400).json({ ok: false, error: "Valid user_id and positive amount required" });
    return;
  }

  const result = grantXp(uid, amount, source);
  res.json({ ok: true, user_id: uid, ...result });
});

export default router;
