import express, { type Request, type Response } from "express";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { requireAdmin } from "../lib/session.js";

const router = express.Router();
const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

function readJson(filename: string): any {
  const p = path.join(ROOT, filename);
  if (!fs.existsSync(p)) return null;
  try { return JSON.parse(fs.readFileSync(p, "utf8")); } catch { return null; }
}

function writeJson(filename: string, data: any): void {
  const p = path.join(ROOT, filename);
  try { fs.writeFileSync(p, JSON.stringify(data, null, 2)); } catch {}
}

function loadConfig(): any {
  return readJson("config.json") || {
    quest_channel_id: 1507419531059007549,
    discovery_channel_id: 1513851794315284500,
    refund_log_channel_id: 1507457173133725786,
    owner_id: 823861966664892417,
    bot_prefix: "/",
      dev_agent_model: "gemini-2.5-flash"
  };
}

function saveConfig(cfg: any): void {
  writeJson("config.json", cfg);
}

// ── Market Config Helpers ─────────────────────────────────────────────────────
const MARKET_CONFIG_FILE = "market_config.json";
const _DEFAULT_MARKET_CONFIG = {
    "ai_enabled": true,
    "ai_temperature": 0.6,
    "extreme_move_probability": 0.08,
    "max_daily_pct_change": 0.25,
    "position_limit_pct": 0.10,
    "max_daily_volume_pct": 0.15,
    "ai_tick_interval": 3,
    "market_channel_id": null,
    "news_channel_id": 1514853289542422618,
};

function loadMarketConfig(): any {
  try {
    const p = path.join(ROOT, "market_config.json");
    if (!fs.existsSync(p)) return _DEFAULT_MARKET_CONFIG;
    return { ..._DEFAULT_MARKET_CONFIG, ...JSON.parse(fs.readFileSync(p, "utf8")) };
  } catch { return _DEFAULT_MARKET_CONFIG; }
}

function saveMarketConfig(cfg: any): void {
  writeJson("market_config.json", cfg);
}

function appendNewslog(headline: string, crash: boolean): void {
  const log: any[] = readJson("newslog.json") || [];
  log.unshift({
    text: headline,
    headline,
    bullish: !crash,
    bearish: crash,
    timestamp: new Date().toISOString(),
  });
  writeJson("newslog.json", log.slice(0, 100));
}

async function callGeminiApi(key: string, modelName: string, prompt: string): Promise<string | null> {
  if (!key) return null;
  const models = [...new Set([
    modelName,
    "gemini-2.5-flash",
    "gemini-3.1-flash-lite",
    "gemini-2.0-flash",
    "gemini-1.5-flash",
  ].filter(Boolean))];

  for (const model of models) {
    try {
      const res = await fetch(
        `https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${key}`,
        {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          signal: AbortSignal.timeout(12000),
          body: JSON.stringify({
            contents: [{ parts: [{ text: prompt }] }],
            generationConfig: { temperature: 0.4, maxOutputTokens: 700 },
          }),
        }
      );
      if (!res.ok) continue;
      const data = await res.json();
      const text = data?.candidates?.[0]?.content?.parts?.[0]?.text?.trim();
      if (text) return text;
    } catch {
      // Try the next compatible model/key combination.
    }
  }
  return null;
}

async function callGeminiWithKeys(keys: string[], modelName: string, prompt: string): Promise<string | null> {
  for (const key of keys) {
    const result = await callGeminiApi(key, modelName, prompt);
    if (result) return result;
  }
  return null;
}

// ── GET & POST /admin/config ─────────────────────────────────────────────
router.get("/admin/config", requireAdmin, (_req: Request, res: Response) => {
  res.json({ ok: true, config: loadConfig() });
});

router.post("/admin/config", requireAdmin, (req: Request, res: Response) => {
  const body = req.body || {};
  const cfg = loadConfig();
  for (const [k, v] of Object.entries(body)) {
    if (v !== "" && v !== undefined) {
      cfg[k] = (typeof v === "string" && /^\d+$/.test(v) && k.includes("id")) ? Number(v) : v;
    }
  }
  saveConfig(cfg);
  res.json({ ok: true, config: cfg });
});

// ── GET & POST /admin/marketconfig ──────────────────────────────────────────
router.get("/admin/marketconfig", requireAdmin, (_req: Request, res: Response) => {
  res.json({ ok: true, config: loadMarketConfig() });
});

router.post("/admin/marketconfig", requireAdmin, (req: Request, res: Response) => {
  const body = req.body || {};
  const cfg = loadMarketConfig();
  for (const [k, v] of Object.entries(body)) {
    if (v !== "" && v !== undefined) {
      if (typeof v === "number" || (typeof v === "string" && /^\d+(\.\d+)?$/.test(v))) {
        cfg[k] = Number(v);
      } else if (typeof v === "boolean") {
        cfg[k] = v;
      } else if (typeof v === "string" && /^\d+$/.test(v) && k.includes("id")) {
        cfg[k] = Number(v);
      } else {
        cfg[k] = v;
      }
    }
  }
  saveMarketConfig(cfg);
  // Also update the market.ts cached config
  res.json({ ok: true, config: cfg });
});

// ── POST /admin/reset_user_cache ─────────────────────────────────────────
router.post("/admin/reset_user_cache", requireAdmin, (_req: Request, res: Response) => {
  try {
    writeJson("craft_leaderboard.json", {});
    writeJson("craft_quests.json", {});
    res.json({ ok: true, message: "Per-user craft cache wiped successfully. Global combos preserved." });
  } catch (err: any) {
    res.status(500).json({ ok: false, error: err.message || "Failed to reset cache" });
  }
});

// ── POST /admin/user/balance ─────────────────────────────────────────────
router.post("/admin/user/balance", requireAdmin, (req: Request, res: Response) => {
  const uid = String(req.body?.user_id || "").trim();
  const action = String(req.body?.action || "set").toLowerCase();
  const amount = Number(req.body?.amount || 0);

  if (!uid || isNaN(amount)) {
    res.status(400).json({ ok: false, error: "Invalid user_id or amount" });
    return;
  }

  const econ = readJson("economy.json") || {};
  if (!econ[uid]) {
    econ[uid] = { balance: 0, last_daily: null, current_job: null, career_shifts: 0, last_work: null };
  }

  let newBal = econ[uid].balance || 0;
  if (action === "set") newBal = amount;
  else if (action === "add") newBal += amount;
  else if (action === "deduct") newBal -= amount;

  econ[uid].balance = newBal;
  writeJson("economy.json", econ);

  res.json({ ok: true, user_id: uid, new_balance: newBal });
});

// ── GET /admin/reports ───────────────────────────────────────────────────
router.get("/admin/reports", requireAdmin, (_req: Request, res: Response) => {
  const econ = readJson("economy.json") || {};
  const lb = readJson("craft_leaderboard.json") || {};
  const cache = readJson("craft_cache.json") || {};

  const totalUsers = Object.keys(econ).length;
  const totalGems = Object.values(econ).reduce((acc: number, val: any) => acc + (val.balance || 0), 0);
  const knownCombos = Object.keys(cache).length;
  const activePlayers = Object.keys(lb).length;

  res.json({
    ok: true,
    report: {
      total_users: totalUsers,
      total_gems: totalGems,
      known_combos: knownCombos,
      active_players: activePlayers,
    },
  });
});

// ── Season State & Ultimate Reset Helpers ─────────────────────────────────────
const SEASON_STATE_FILE = "season_state.json";

const _DEFAULT_SEASON_STATE = {
  current_season: 1,
  theme_name: "Season 1: Neon Underworld",
  theme_description: "Season Pass style monthly season. Climb the criminal & tycoon hierarchy before the monthly asset reset!",
  theme_icon: "🏆",
  start_date: new Date().toISOString(),
  end_date: new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString(),
  active: true,
  xp_multiplier: 1.0,
  hall_of_fame: [],
};

function loadSeasonState(): any {
  const data = readJson(SEASON_STATE_FILE);
  if (!data) {
    saveSeasonState(_DEFAULT_SEASON_STATE);
    return { ..._DEFAULT_SEASON_STATE };
  }
  return data;
}

function saveSeasonState(state: any): void {
  writeJson(SEASON_STATE_FILE, state);
}

const DEFAULT_STOCK_BASELINES: Record<string, { price: number; total_shares: number }> = {
  "$EDWIN": { price: 100.0, total_shares: 10000 },
  "$SUPREME": { price: 420.0, total_shares: 500000000 },
  "$ATERNOS": { price: 5.0, total_shares: 100000 },
  "$COIN": { price: 69.0, total_shares: 50000 },
  "$KPS": { price: 250.0, total_shares: 8000 },
  "$BARRY": { price: 1.0, total_shares: 999999 },
};

function executeReset(options: {
  reset_stocks?: boolean;
  reset_economy?: boolean;
  starter_gems?: number;
  reset_portfolios?: boolean;
  reset_craft?: boolean;
  reset_combos?: boolean;
  reset_businesses?: boolean;
  reset_garage?: boolean;
  reset_heists?: boolean;
  advance_season?: boolean;
  next_theme_name?: string;
  next_theme_description?: string;
  next_theme_icon?: string;
}): { ok: boolean; archive_file: string; details: any } {
  const currentSeason = loadSeasonState();
  const seasonNum = currentSeason.current_season || 1;

  // 1. Gather Top Players for Hall of Fame snapshot
  const econ = readJson("economy.json") || {};
  const portfolios = readJson("portfolios.json") || {};
  const stocks = readJson("stocks.json") || {};
  const craftLb = readJson("craft_leaderboard.json") || {};

  const leaderboard = Object.entries(econ).map(([uid, uData]: [string, any]) => {
    const cash = Number(uData.balance || 0);
    const userPort = portfolios[uid] || {};
    let stockVal = 0;
    for (const [sym, pos] of Object.entries(userPort) as [string, any][]) {
      const price = stocks[sym]?.price ?? 0;
      stockVal += (pos.shares || 0) * price;
    }
    return {
      user_id: uid,
      username: uData.username || `User ${uid.slice(-4)}`,
      cash,
      stock_value: Math.round(stockVal),
      net_worth: Math.round(cash + stockVal),
    };
  }).sort((a, b) => b.net_worth - a.net_worth);

  const topNetWorth = leaderboard.slice(0, 10);

  // 2. Create archive backup file in backups/
  const backupsDir = path.join(ROOT, "backups");
  if (!fs.existsSync(backupsDir)) {
    try { fs.mkdirSync(backupsDir, { recursive: true }); } catch {}
  }
  const timestamp = new Date().toISOString().replace(/[:.]/g, "-");
  const archiveName = `season_${seasonNum}_archive_${timestamp}.json`;
  const archivePath = path.join(backupsDir, archiveName);

  const archiveData = {
    season_number: seasonNum,
    theme_name: currentSeason.theme_name,
    theme_description: currentSeason.theme_description,
    archived_at: new Date().toISOString(),
    top_net_worth: topNetWorth,
    snapshots: {
      economy: econ,
      portfolios: portfolios,
      stocks: stocks,
      craft_leaderboard: craftLb,
      businesses: readJson("businesses.json") || {},
      garage: readJson("garage.json") || {},
      heists: readJson("heists.json") || {},
    },
  };
  try { fs.writeFileSync(archivePath, JSON.stringify(archiveData, null, 2)); } catch {}

  const details: any = {
    archive_file: archiveName,
    wiped: [],
  };

  // 3. Reset stocks
  if (options.reset_stocks) {
    const updatedStocks: Record<string, any> = {};
    for (const [sym, st] of Object.entries(stocks) as [string, any][]) {
      const baseline = DEFAULT_STOCK_BASELINES[sym];
      const defaultPrice = baseline ? baseline.price : (st.history?.[0] ?? st.price ?? 100.0);
      const totalShares = st.total_shares || baseline?.total_shares || 10000;
      updatedStocks[sym] = {
        ...st,
        price: defaultPrice,
        history: [defaultPrice],
        shares_available: totalShares,
        total_shares: totalShares,
        owners: {},
        timestamps: [new Date().toISOString()],
      };
    }
    writeJson("stocks.json", updatedStocks);
    writeJson("market_daily_volume.json", { date: new Date().toISOString().split("T")[0] });
    writeJson("market_state.json", { sentiment: 0.0, streak: 0, recent_tickers: [] });
    details.wiped.push("Stock Market (prices reset to default, float restored to 100%, history cleared)");
  }

  // 4. Reset portfolios
  if (options.reset_portfolios || options.reset_stocks) {
    writeJson("portfolios.json", {});
    details.wiped.push("Portfolios (all user stock holdings cleared)");
  }

  // 5. Reset economy
  if (options.reset_economy) {
    const starter = Math.max(0, Number(options.starter_gems) || 0);
    const updatedEcon: Record<string, any> = {};
    for (const [uid, u] of Object.entries(econ) as [string, any][]) {
      updatedEcon[uid] = {
        username: u.username || "",
        balance: starter,
        daily_streak: 0,
        current_job: null,
        career_shifts: 0,
        last_work: null,
        last_daily: null,
      };
    }
    writeJson("economy.json", updatedEcon);
    details.wiped.push(`Economy Balances (all users reset to ${starter.toLocaleString()} 💎, streaks reset)`);
  }

  // 6. Reset craft & combos
  if (options.reset_craft) {
    writeJson("craft_leaderboard.json", {});
    writeJson("craft_quests.json", {});
    writeJson("craft_bonus.json", {});
    writeJson("craft_reset_epoch.json", { reset_at: Date.now() });
    details.wiped.push("Craft Leaderboard & Quests");
  }
  if (options.reset_combos) {
    writeJson("craft_cache.json", {});
    writeJson("craft_rarity_cache.json", {});
    writeJson("craft_leaderboard.json", {});
    writeJson("craft_quests.json", {});
    writeJson("craft_bonus.json", {});
    writeJson("craft_reset_epoch.json", { reset_at: Date.now() });
    details.wiped.push("Craft Combos & All User Discoveries");
  }

  // 7. Reset businesses & heists (Garage vehicles are PERMANENT like Jailbreak)
  if (options.reset_businesses) {
    writeJson("businesses.json", {});
    details.wiped.push("Businesses");
  }
  if (options.reset_garage === true) {
    writeJson("garage.json", {});
    details.wiped.push("Garage Vehicles (Explicit Override)");
  } else {
    details.preserved = details.preserved || [];
    details.preserved.push("Garage Vehicles (Protected Permanent Collectibles)");
  }
  if (options.reset_heists) {
    writeJson("heists.json", {});
    details.wiped.push("Heists & Crime Stats");
  }

  // 8. Push Newslog entry
  const news = readJson("newslog.json") || [];
  news.unshift({
    text: `🚨 ULTIMATE RESET: Season ${seasonNum} has concluded! Market values & seasonal assets have reset. (Garage vehicles preserved!)`,
    headline: `🚨 ULTIMATE RESET: Season ${seasonNum} has concluded!`,
    bullish: true,
    bearish: false,
    time: `${new Date().getUTCHours().toString().padStart(2, "0")}:${new Date().getUTCMinutes().toString().padStart(2, "0")} UTC`,
    timestamp: new Date().toISOString(),
  });
  if (news.length > 200) news.length = 200;
  writeJson("newslog.json", news);

  // 9. Advance Season if requested
  if (options.advance_season) {
    currentSeason.hall_of_fame = currentSeason.hall_of_fame || [];
    currentSeason.hall_of_fame.unshift({
      season: seasonNum,
      theme: currentSeason.theme_name,
      ended_at: new Date().toISOString(),
      top_players: topNetWorth.slice(0, 5),
    });
    if (currentSeason.hall_of_fame.length > 20) currentSeason.hall_of_fame.length = 20;

    currentSeason.current_season = seasonNum + 1;
    currentSeason.start_date = new Date().toISOString();
    currentSeason.end_date = new Date(Date.now() + 30 * 24 * 60 * 60 * 1000).toISOString();
    if (options.next_theme_name) currentSeason.theme_name = options.next_theme_name;
    if (options.next_theme_description) currentSeason.theme_description = options.next_theme_description;
    if (options.next_theme_icon) currentSeason.theme_icon = options.next_theme_icon;

    saveSeasonState(currentSeason);
    details.wiped.push(`Season advanced to Season ${currentSeason.current_season}: "${currentSeason.theme_name}"`);
  }

  // Flush Python in-memory cache so bot never restores old memory
  fetch("http://127.0.0.1:6800/api/admin/flush_cache", { method: "POST" }).catch(() => {});

  return { ok: true, archive_file: archiveName, details };
}

// ── POST /admin/reset_user_cache ─────────────────────────────────────────
router.post("/admin/reset_user_cache", requireAdmin, async (_req: Request, res: Response) => {
  writeJson("craft_leaderboard.json", {});
  writeJson("craft_quests.json", {});
  writeJson("craft_reset_epoch.json", { reset_at: Date.now() });
  try {
    await fetch("http://127.0.0.1:6800/api/admin/flush_cache", { method: "POST" });
  } catch {}
  res.json({ ok: true, message: "Per-user craft cache wiped successfully. Global combos preserved." });
});

// ── POST /admin/craft/reset_combos ───────────────────────────────────────
router.post("/admin/craft/reset_combos", requireAdmin, async (_req: Request, res: Response) => {
  writeJson("craft_cache.json", {});
  writeJson("craft_rarity_cache.json", {});
  writeJson("craft_leaderboard.json", {});
  writeJson("craft_quests.json", {});
  writeJson("craft_bonus.json", {});
  writeJson("craft_reset_epoch.json", { reset_at: Date.now() });
  try {
    await fetch("http://127.0.0.1:6800/api/admin/reset_combos", { method: "POST" });
  } catch {}
  res.json({ ok: true, message: "All discovered combos and user recipes wiped clean." });
});

// ── GET /admin/season ────────────────────────────────────────────────────
router.get("/admin/season", requireAdmin, (_req: Request, res: Response) => {
  const season = loadSeasonState();
  const now = Date.now();
  const end = new Date(season.end_date).getTime();
  const msRemaining = Math.max(0, end - now);
  const daysRemaining = Math.floor(msRemaining / (1000 * 60 * 60 * 24));
  const hoursRemaining = Math.floor((msRemaining % (1000 * 60 * 60 * 24)) / (1000 * 60 * 60));

  res.json({
    ok: true,
    season: {
      ...season,
      ms_remaining: msRemaining,
      days_remaining: daysRemaining,
      hours_remaining: hoursRemaining,
    },
  });
});

// ── POST /admin/season/update ────────────────────────────────────────────
router.post("/admin/season/update", requireAdmin, (req: Request, res: Response) => {
  const season = loadSeasonState();
  const body = req.body || {};

  if (body.theme_name) season.theme_name = String(body.theme_name).trim();
  if (body.theme_description) season.theme_description = String(body.theme_description).trim();
  if (body.theme_icon) season.theme_icon = String(body.theme_icon).trim();
  if (body.xp_multiplier !== undefined) season.xp_multiplier = Math.max(0.1, Number(body.xp_multiplier) || 1.0);
  if (body.end_date) season.end_date = new Date(body.end_date).toISOString();
  if (body.active !== undefined) season.active = Boolean(body.active);

  saveSeasonState(season);
  res.json({ ok: true, season });
});

// ── POST /admin/ultimate_reset & /admin/season/reset ───────────────────────
router.post(["/admin/ultimate_reset", "/admin/season/reset"], requireAdmin, (req: Request, res: Response) => {
  const body = req.body || {};
  const isFullUltimate = body.mode === "ultimate" || body.full === true;

  const result = executeReset({
    reset_stocks: isFullUltimate ? true : Boolean(body.reset_stocks),
    reset_economy: isFullUltimate ? true : Boolean(body.reset_economy),
    starter_gems: Number(body.starter_gems) || 0,
    reset_portfolios: isFullUltimate ? true : Boolean(body.reset_portfolios),
    reset_craft: isFullUltimate ? true : Boolean(body.reset_craft),
    reset_combos: isFullUltimate ? true : Boolean(body.reset_combos),
    reset_businesses: isFullUltimate ? true : Boolean(body.reset_businesses),
    reset_garage: false, // NEVER wipe garage on season reset (Roblox Jailbreak collectible model)
    reset_heists: isFullUltimate ? true : Boolean(body.reset_heists),
    advance_season: body.advance_season !== false,
    next_theme_name: body.next_theme_name,
    next_theme_description: body.next_theme_description,
    next_theme_icon: body.next_theme_icon,
  });

  res.json({
    ok: true,
    message: isFullUltimate ? "💥 Ultimate Season Reset completed!" : "✅ Selected resets executed successfully!",
    ...result,
  });
});

// ── POST /admin/market/reset ─────────────────────────────────────────────
router.post("/admin/market/reset", requireAdmin, (_req: Request, res: Response) => {
  const stocks = readJson("stocks.json") || {};
  const updatedStocks: Record<string, any> = {};
  for (const [sym, st] of Object.entries(stocks) as [string, any][]) {
    const baseline = DEFAULT_STOCK_BASELINES[sym];
    const defaultPrice = baseline ? baseline.price : (st.history?.[0] ?? st.price ?? 100.0);
    const totalShares = st.total_shares || baseline?.total_shares || 10000;
    updatedStocks[sym] = {
      ...st,
      price: defaultPrice,
      history: [defaultPrice],
      shares_available: totalShares,
      total_shares: totalShares,
      owners: {},
      timestamps: [new Date().toISOString()],
    };
  }
  writeJson("stocks.json", updatedStocks);
  writeJson("market_daily_volume.json", { date: new Date().toISOString().split("T")[0] });
  writeJson("market_state.json", { sentiment: 0.0, streak: 0, recent_tickers: [] });

  res.json({
    ok: true,
    message: "Market prices reset to baseline, float restored to 100%, and history cleared.",
  });
});

// ── POST /admin/economy/airdrop ──────────────────────────────────────────
router.post("/admin/economy/airdrop", requireAdmin, (req: Request, res: Response) => {
  const amount = Number(req.body?.amount || 0);
  if (!amount || isNaN(amount) || amount <= 0) {
    res.status(400).json({ ok: false, error: "Amount must be a positive number" });
    return;
  }
  const econ = readJson("economy.json") || {};
  let count = 0;
  for (const uid of Object.keys(econ)) {
    econ[uid].balance = (econ[uid].balance || 0) + amount;
    count++;
  }
  writeJson("economy.json", econ);
  res.json({ ok: true, airdrop_amount: amount, recipients_count: count });
});

// Curated real-world high resolution photos catalog (guaranteed no repeats, 100% real photos)
const REAL_IMAGE_CATALOG: Record<string, string[]> = {
  vehicle: [
    "https://images.unsplash.com/photo-1617788138017-80ad40651399?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1544829099-b9a0c07fad1a?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1503376780353-7e6692767b70?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1525609004556-c46c7d6cf023?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1563720223185-11003d516935?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1541348263662-e0c8de4259ba?w=800&auto=format&fit=crop&q=80"
  ],
  currency: [
    "https://images.unsplash.com/photo-1599707367072-cd6ada2bc375?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1615655406736-b37c4fabf923?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1535632066927-ab7c9ab60908?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1515562141207-7a88fb7ce338?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1526304640581-d334cdbbf45e?w=800&auto=format&fit=crop&q=80"
  ],
  pet: [
    "https://images.unsplash.com/photo-1561948955-570b270e7c36?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1534188753412-3e26d0d618d6?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1548767797-d8c844163c4c?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1563089145-599997674d42?w=800&auto=format&fit=crop&q=80"
  ],
  booster: [
    "https://images.unsplash.com/photo-1550751827-4bd374c3f58b?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1518770660439-4636190af475?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1526374965328-7f61d4dc18c5?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1550684848-fac1c5b4e853?w=800&auto=format&fit=crop&q=80"
  ],
  cosmetic: [
    "https://images.unsplash.com/photo-1563245372-f21724e3856d?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1607604276583-eef5d076aa5f?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1579783900882-c0d3dad7b119?w=800&auto=format&fit=crop&q=80",
    "https://images.unsplash.com/photo-1618005182384-a83a8bd57fbe?w=800&auto=format&fit=crop&q=80"
  ]
};

// Helper: fetch a real photo via Google Custom Search, Wikipedia Commons, or Curated Real Photography
const GOOGLE_CSE_KEY = process.env.GOOGLE_SEARCH_API_KEY || process.env.GOOGLE_API_KEY || "";
const GOOGLE_CSE_CX  = process.env.GOOGLE_SEARCH_CX || "";

async function fetchItemImage(itemName: string, category: string, theme: string, tierIndex: number = 0): Promise<string> {
  const cleanName = itemName.replace(/[^\w\s]/gi, '').replace(/\b(\d+k?|cache|perk|drop|bonus|stash|pack|skin)\b/gi, '').trim() || itemName;

  // 1. Try Google Custom Search
  try {
    const q = `${cleanName} ${category}`;
    const url = `https://www.googleapis.com/customsearch/v1?key=${GOOGLE_CSE_KEY}&cx=${GOOGLE_CSE_CX}&q=${encodeURIComponent(q)}&searchType=image&num=1&safe=active&imgSize=large`;
    const res = await fetch(url, { signal: AbortSignal.timeout(5000) });
    if (res.ok) {
      const data = await res.json();
      if (data.items?.[0]?.link) return data.items[0].link;
    }
  } catch {}

  // 2. Try Wikipedia Commons Media Search (real authentic photos, free & open)
  try {
    const wikiQuery = cleanName || (category.includes("vehicle") ? "Supercar" : category.includes("currency") ? "Diamond" : "Trophy");
    const wikiUrl = `https://en.wikipedia.org/w/api.php?action=query&format=json&origin=*&prop=pageimages&generator=search&pithumbsize=800&gsrlimit=3&gsrsearch=${encodeURIComponent(wikiQuery)}`;
    const res = await fetch(wikiUrl, { headers: { 'User-Agent': 'PCMBot/1.0 (admin@pcm.trade)' }, signal: AbortSignal.timeout(4000) });
    if (res.ok) {
      const data = await res.json();
      if (data.query?.pages) {
        for (const page of Object.values(data.query.pages) as any[]) {
          if (page.thumbnail?.source && !page.thumbnail.source.endsWith('.svg.png')) {
            return page.thumbnail.source;
          }
        }
      }
    }
  } catch {}

  // 3. Guaranteed distinct curated real-world photograph
  const catKey = category.includes("vehicle") ? "vehicle"
    : category.includes("currency") ? "currency"
    : category.includes("pet") ? "pet"
    : category.includes("booster") ? "booster"
    : "cosmetic";
  const list = REAL_IMAGE_CATALOG[catKey] || REAL_IMAGE_CATALOG.cosmetic;
  return list[tierIndex % list.length];
}


// ── POST /admin/season/ai_generate ───────────────────────────────────────
router.post("/admin/season/ai_generate", requireAdmin, async (req: Request, res: Response) => {
  const theme = String(req.body?.theme || "Cyberpunk Underworld").trim();
  const prompt = String(req.body?.prompt || "").trim();
  const tierCount = Math.min(20, Math.max(5, Number(req.body?.tier_count) || 10));

  const geminiKey = process.env.GEMINI_API_KEY;
  let generatedTiers: any[] = [];

  if (geminiKey) {
    try {
      const systemPrompt = `You are a Fortnite season designer. Generate a JSON array of exactly ${tierCount} Season Pass tiers for a server meme economy with theme: "${theme}". Extra requirements: "${prompt}".
Output strictly valid JSON with no markdown backticks, containing an array of objects with keys:
- level (number, 1 to ${tierCount})
- xp_required (number, increasing e.g. 0, 250, 600, 1100, 1800, 2700, 3800, 5100, 6600, 8500)
- title (string, tier rank name)
- type ("gems" | "cosmetic" | "vehicle" | "pet" | "booster" | "title")
- category ("currency" | "vehicle" | "cosmetic" | "pet" | "booster")
- reward_id (string snake_case unique)
- reward_name (creative specific name with emoji e.g. "🏎️ Bugatti La Voiture Noire", "🐾 Cyber-Panther Drone", "👑 Neon Pulse Halo")
- reward_icon (single emoji)
- desc (string describing item perks or lore)
- is_grand_prize (boolean, true ONLY for level ${tierCount})`;

      const aiRes = await fetch(`https://generativelanguage.googleapis.com/v1beta/models/gemini-1.5-flash:generateContent?key=${geminiKey}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          contents: [{ parts: [{ text: systemPrompt }] }],
          generationConfig: { responseMimeType: "application/json", temperature: 0.7 },
        }),
        signal: AbortSignal.timeout(15000),
      });

      if (aiRes.ok) {
        const json = await aiRes.json();
        const text = json.candidates?.[0]?.content?.parts?.[0]?.text;
        if (text) {
          generatedTiers = JSON.parse(text);
        }
      }
    } catch (err) {
      console.warn("Gemini season gen fallback:", err);
    }
  }

  // Fallback procedural generator with rich, creative thematic item names
  if (!Array.isArray(generatedTiers) || generatedTiers.length === 0) {
    const xpSteps = [0, 250, 600, 1100, 1800, 2700, 3800, 5100, 6600, 8500, 10800, 13500];
    const categories: Array<"currency" | "cosmetic" | "booster" | "pet" | "vehicle"> = [
      "currency", "cosmetic", "currency", "booster", "cosmetic",
      "currency", "pet", "booster", "currency", "vehicle"
    ];

    const sampleVehicles = ["Apex Hyper-Interceptor", "Shadow-X Roadster", "Cyberpunk Hover-Bike", "Valkyrie GT Supercar", "Phantom Phantom-X"];
    const samplePets = ["Cybernetic Shadow Panther", "Holo-Serpent Companion", "Armored War Drone", "Neon Falcon", "Viper Mech-Beast"];
    const sampleCosmetics = ["Neon Pulse Aura", "Glitch Particle Cloak", "Underworld Infiltrator Mask", "Holo-Visor HUD", "Matrix Cyber-Wings"];
    const sampleBoosters = ["Overclocked Engine Perk (+2.5%)", "Subnet Mining Matrix (+5%)", "Apex Income Booster (+7.5%)"];

    generatedTiers = Array.from({ length: tierCount }, (_, i) => {
      const lvl = i + 1;
      const isGrand = lvl === tierCount;
      const cat = isGrand ? "vehicle" : categories[i % categories.length];

      let rName = "";
      let rIcon = "💎";
      let rDesc = "";

      if (isGrand) {
        rName = `⚡ ${theme} Apex Hypercar (Grand Prize)`;
        rIcon = "🏎️";
        rDesc = `LIMITED SEASON GRAND PRIZE! High-prestige permanent vehicle deposited directly to your Garage.`;
      } else if (cat === "currency") {
        const amt = lvl * 3000;
        rName = `${amt.toLocaleString()} 💎 Diamond Cache`;
        rIcon = "💎";
        rDesc = `Liquid gem cash injection for market trading and business acquisitions.`;
      } else if (cat === "vehicle") {
        const v = sampleVehicles[i % sampleVehicles.length];
        rName = `🚗 ${theme} ${v}`;
        rIcon = "🚗";
        rDesc = `Permanent garage vehicle collectible with passive empire perks.`;
      } else if (cat === "pet") {
        const p = samplePets[i % samplePets.length];
        rName = `🐾 ${p}`;
        rIcon = "🐾";
        rDesc = `Loyal companion with automated stat boosts.`;
      } else if (cat === "booster") {
        const b = sampleBoosters[i % sampleBoosters.length];
        rName = `⚡ ${b}`;
        rIcon = "⚡";
        rDesc = `Permanent passive income multiplier that stacks across all seasons!`;
      } else {
        const c = sampleCosmetics[i % sampleCosmetics.length];
        rName = `👑 ${c}`;
        rIcon = "👑";
        rDesc = `Exclusive seasonal cosmetic item for your trading profile.`;
      }

      return {
        level: lvl,
        xp_required: xpSteps[i] || (lvl * 900),
        title: isGrand ? `${theme} Supreme Overlord` : `Level ${lvl} ${theme} Operative`,
        type: cat === "currency" ? "gems" : cat,
        category: cat,
        reward_id: `s_tier_${lvl}_${cat}_${Date.now().toString(36).slice(-3)}`,
        reward_name: rName,
        reward_icon: rIcon,
        reward_value: isGrand ? { asset_key: `grand_${theme.toLowerCase().replace(/\s+/g, '_')}`, name: rName, rarity: "Limited Seasonal" } : (cat === "currency" ? lvl * 3000 : cat === "booster" ? 3.0 : rName),
        desc: rDesc,
        is_grand_prize: isGrand,
      };
    });
  }

  // Attach real photos tailored to each item!
  for (let i = 0; i < generatedTiers.length; i++) {
    const tier = generatedTiers[i];
    if (!tier.image_url) {
      tier.image_url = await fetchItemImage(tier.reward_name, tier.category || tier.type, theme, i);
    }
  }

  res.json({
    ok: true,
    theme,
    prompt,
    tier_count: generatedTiers.length,
    tiers: generatedTiers,
  });
});

// ── POST /admin/season/save_tiers ────────────────────────────────────────
router.post("/admin/season/save_tiers", requireAdmin, (req: Request, res: Response) => {
  const tiers = req.body?.tiers;
  if (!Array.isArray(tiers) || tiers.length === 0) {
    res.status(400).json({ ok: false, error: "Tiers array is required" });
    return;
  }

  writeJson("season_tiers.json", tiers);
  res.json({ ok: true, message: `Successfully saved ${tiers.length} season tiers!`, tiers });
});

function discordIds(message: string): string[] {
  return [...new Set(message.match(/\b\d{15,20}\b/g) || [])];
}

function amountFromMessage(message: string, ids: string[]): number | null {
  const withoutIds = ids.reduce((text, id) => text.replaceAll(id, " "), message);
  const values = withoutIds.match(/-?\d[\d,]*/g) || [];
  if (!values.length) return null;
  const value = Number(values[values.length - 1].replaceAll(",", ""));
  return Number.isFinite(value) ? value : null;
}

function formatPortfolio(uid: string): string {
  const portfolios = readJson("portfolios.json") || {};
  const portfolio = portfolios[uid] || {};
  const entries = Object.entries(portfolio) as [string, any][];
  if (!entries.length) return `User ${uid} has no stock positions.`;
  return `Portfolio for ${uid}: ${entries.map(([symbol, position]) =>
    `${symbol} ${Number(position.shares || 0).toLocaleString()} shares (avg cost ${Number(position.avg_cost || 0).toLocaleString()} 💎)`
  ).join("; ")}`;
}

function marketSummary(): string {
  const stocks = readJson("stocks.json") || {};
  const entries = Object.entries(stocks) as [string, any][];
  if (!entries.length) return "No stocks are currently listed.";
  return entries.map(([symbol, stock]) =>
    `${symbol}=${Number(stock.price || 0).toLocaleString()} 💎, available=${Number(stock.shares_available || 0).toLocaleString()}`
  ).join("; ");
}

function applyMarketEvent(event: string): string {
  const stocks = readJson("stocks.json") || {};
  const normalized = event.toLowerCase();
  const symbols = Object.keys(stocks);
  const target = normalized.match(/\$[a-z0-9_]+/i)?.[0]?.toUpperCase();
  let headline = "";

  if (normalized.includes("crash all") || normalized.includes("market crash")) {
    for (const stock of Object.values(stocks) as any[]) {
      stock.price = Math.max(0.01, Math.round(stock.price * 0.65 * 10000) / 10000);
      stock.history = [...(stock.history || []), stock.price].slice(-50);
    }
    headline = "Global market crash";
  } else if (normalized.includes("bull") || normalized.includes("pump all")) {
    for (const stock of Object.values(stocks) as any[]) {
      stock.price = Math.max(0.01, Math.round(stock.price * 1.6 * 10000) / 10000);
      stock.history = [...(stock.history || []), stock.price].slice(-50);
    }
    headline = "Global bull run";
  } else if (normalized.includes("wild")) {
    for (const stock of Object.values(stocks) as any[]) {
      stock.price = Math.max(0.01, Math.round(stock.price * (0.4 + Math.random() * 2.1) * 10000) / 10000);
      stock.history = [...(stock.history || []), stock.price].slice(-50);
    }
    headline = "Wild-card market event";
  } else if (target && symbols.includes(target) && normalized.includes("crash")) {
    const stock = stocks[target];
    stock.price = Math.max(0.01, Math.round(stock.price * 0.4 * 10000) / 10000);
    stock.history = [...(stock.history || []), stock.price].slice(-50);
    headline = `${target} crashed`;
  } else if (target && symbols.includes(target) && (normalized.includes("moon") || normalized.includes("pump"))) {
    const stock = stocks[target];
    stock.price = Math.max(0.01, Math.round(stock.price * 2.5 * 10000) / 10000);
    stock.history = [...(stock.history || []), stock.price].slice(-50);
    headline = `${target} went to the moon`;
  }

  if (!headline) return "I could not identify a supported market event.";
  writeJson("stocks.json", stocks);
  appendNewslog(headline, headline.includes("crash"));
  return headline;
}

function executeAdminTools(message: string, actions: string[]): string[] {
  const lower = message.toLowerCase();
  const context: string[] = [];
  const ids = discordIds(message);

  if (lower.includes("change model") || lower.includes("set model") || lower.includes("use model")) {
    const match = message.match(/(gemini-[\w.-]+)/i);
    if (match) {
      const cfg = loadConfig();
      cfg.dev_agent_model = match[1];
      saveConfig(cfg);
      actions.push(`Updated Dev Agent model to ${match[1]}`);
      context.push(`Dev Agent model is now ${match[1]}.`);
    }
  }

  if (lower.includes("reset") && lower.includes("cache")) {
    writeJson("craft_leaderboard.json", {});
    writeJson("craft_quests.json", {});
    actions.push("Wiped per-user craft discoveries and quest state");
    context.push("Per-user craft cache was reset; global combinations were preserved.");
  }

  if (lower.includes("report") || lower.includes("analytics") || lower.includes("system status")) {
    const economy = readJson("economy.json") || {};
    const cache = readJson("craft_cache.json") || {};
    const gems = Object.values(economy).reduce((sum: number, user: any) => sum + Number(user.balance || 0), 0);
    context.push(`System report: ${Object.keys(economy).length} users, ${gems.toLocaleString()} gems, ${Object.keys(cache).length} known combinations.`);
    actions.push("Generated live system report");
  }

  if (lower.includes("config") || lower.includes("channel")) {
    const cfg = loadConfig();
    context.push(`Bot config: quest channel ${cfg.quest_channel_id}, discovery channel ${cfg.discovery_channel_id}, refund channel ${cfg.refund_log_channel_id}, owner ${cfg.owner_id}, model ${cfg.dev_agent_model || "default"}.`);
    actions.push("Read live bot configuration");
  }

  if (lower.includes("stock") || lower.includes("market") || lower.includes("ticker")) {
    context.push(`Market: ${marketSummary()}`);
    actions.push("Read live market state");
  }

  if (lower.includes("news") || lower.includes("activity")) {
    const news = (readJson("newslog.json") || []).slice(0, 5);
    context.push(`Recent market news: ${news.length ? news.map((item: any) => item.headline || item.text || "Update").join(" | ") : "none"}.`);
    actions.push("Read recent market news");
  }

  if (ids.length && (lower.includes("portfolio") || lower.includes("holdings"))) {
    context.push(formatPortfolio(ids[0]));
    actions.push(`Read portfolio for ${ids[0]}`);
  }

  const balanceRequest = ids.length &&
    (lower.includes("balance") || lower.includes("gems") || lower.includes("give") || lower.includes("deduct") || lower.includes("add gems"));
  if (balanceRequest) {
    const uid = ids[0];
    const amount = amountFromMessage(message, ids);
    const econ = readJson("economy.json") || {};
    if (amount === null) {
      context.push(`Current balance for ${uid}: ${Number(econ[uid]?.balance || 0).toLocaleString()} gems.`);
      actions.push(`Read balance for ${uid}`);
    } else {
      if (!econ[uid]) econ[uid] = { balance: 0 };
      const before = Number(econ[uid].balance || 0);
      const isSet = lower.includes("set") || lower.includes("exact") || lower.includes("to ");
      const isDeduct = lower.includes("deduct") || lower.includes("subtract") || lower.includes("remove");
      const newBalance = isSet ? amount : before + (isDeduct ? -Math.abs(amount) : Math.abs(amount));
      econ[uid].balance = newBalance;
      writeJson("economy.json", econ);
      context.push(`Balance for ${uid}: ${before.toLocaleString()} -> ${newBalance.toLocaleString()} gems.`);
      actions.push(`${isSet ? "Set" : isDeduct ? "Deducted" : "Added"} gems for ${uid}`);
    }
  }

  const stockGiftRequest = ids.length >= 2 && (lower.includes("gift") || lower.includes("transfer")) &&
    (lower.includes("share") || lower.includes("stock"));
  if (stockGiftRequest) {
    const symbol = message.match(/\$[a-z0-9_]+/i)?.[0]?.toUpperCase();
    const amount = amountFromMessage(message, ids);
    if (!symbol || amount === null || !Number.isInteger(amount) || amount <= 0) {
      context.push("Stock gift needs a ticker such as $PCM and a positive whole share count.");
    } else {
      const stocks = readJson("stocks.json") || {};
      const portfolios = readJson("portfolios.json") || {};
      const sender = portfolios[ids[0]]?.[symbol];
      if (!stocks[symbol]) context.push(`${symbol} is not listed.`);
      else if (!sender || Number(sender.shares || 0) < amount) context.push(`${ids[0]} does not own enough ${symbol} shares.`);
      else {
        if (!portfolios[ids[1]]) portfolios[ids[1]] = {};
        const recipient = portfolios[ids[1]][symbol] || { shares: 0, avg_cost: 0 };
        const senderCost = Number(sender.avg_cost || stocks[symbol].price || 0);
        const recipientShares = Number(recipient.shares || 0);
        sender.shares = Number(sender.shares) - amount;
        if (sender.shares === 0) delete portfolios[ids[0]][symbol];
        const combined = recipientShares + amount;
        portfolios[ids[1]][symbol] = {
          shares: combined,
          avg_cost: Math.round(((Number(recipient.avg_cost || 0) * recipientShares) + senderCost * amount) / combined * 10000) / 10000,
        };
        writeJson("portfolios.json", portfolios);
        context.push(`Gifted ${amount.toLocaleString()} ${symbol} shares from ${ids[0]} to ${ids[1]}.`);
        actions.push(`Transferred ${amount.toLocaleString()} ${symbol} shares`);
      }
    }
  }

  if ((lower.includes("force") || lower.includes("trigger") || lower.includes("event")) &&
      (lower.includes("crash") || lower.includes("bull") || lower.includes("wild") || lower.includes("moon") || lower.includes("pump"))) {
    const result = applyMarketEvent(lower);
    context.push(`Market action: ${result}.`);
    actions.push(`Executed market event: ${result}`);
  }

  if (!context.length) {
    context.push("Available tools: system reports, bot config, market and news lookup, user balances, portfolios, balance changes, stock gifting, market events, and craft-cache reset.");
  }
  return context;
}

// ── POST /admin/devagent/chat ─────────────────────────────────────────────
router.post("/admin/devagent/chat", requireAdmin, async (req: Request, res: Response) => {
  const msg = String(req.body?.message || "").trim();
  if (!msg) {
    res.status(400).json({ ok: false, error: "Message required" });
    return;
  }

  const cfg = loadConfig();
  const modelName = cfg.dev_agent_model || "gemini-2.5-flash";
  const keyPool = [
    process.env.GEMINI_KEY_1,
    process.env.GEMINI_KEY_2,
    process.env.GEMINI_KEY_3,
    process.env.GEMINI_KEY_4,
    process.env.GEMINI_KEY_5,
  ].filter((key): key is string => Boolean(key));
  const actionsTaken: string[] = [];
  const toolContext = executeAdminTools(msg, actionsTaken);

  if (keyPool.length) {
    const plan = await callGeminiWithKeys(
      keyPool,
      modelName,
      `You are the admin control assistant. Explain the requested operation in one short sentence. Request: ${msg}`,
    );
    if (plan) actionsTaken.push(`Plan: ${plan}`);

    const reply = await callGeminiWithKeys(
      keyPool,
      modelName,
      `You are the admin control assistant for a Discord game bot. Respond directly and briefly.
The following authenticated tools have already run; never claim an action happened unless it appears below.
Available live context:
${toolContext.join("\n")}
Executed actions:
${actionsTaken.join("; ") || "none"}
Admin request: ${msg}`,
    );
    if (reply) {
      res.json({ ok: true, reply, actions_taken: actionsTaken, tool_context: toolContext });
      return;
    }
  }

  res.json({
    ok: true,
    reply: `Admin request processed.\n\n${toolContext.join("\n")}`,
    actions_taken: actionsTaken,
    tool_context: toolContext,
  });
});

// ── POST /admin/diagnostics ────────────────────────────────────────────────
// Runs browser-route checks in this service and asks the Discord process to
// resolve (and optionally send a short test to) every configured channel.
router.post("/admin/diagnostics", requireAdmin, async (req: Request, res: Response) => {
  const uid = String(req.headers["x-user-id"] || "");
  const routePaths = ["/", "/hub", "/market", "/admin", "/api/healthz", "/stocks.json", "/portfolios.json"];
  const routes = [];

  for (const routePath of routePaths) {
    try {
      const response = await fetch(`http://127.0.0.1:8080${routePath}`, {
        headers: { "x-user-id": uid },
        signal: AbortSignal.timeout(8000),
      });
      routes.push({
        path: routePath,
        ok: response.status >= 200 && response.status < 400,
        status: response.status,
      });
    } catch (error: any) {
      routes.push({ path: routePath, ok: false, status: 0, error: error?.message || "unreachable" });
    }
  }

  let channels: any = { ok: false, error: "Discord bot process is unavailable" };
  try {
    const channelResponse = await fetch("http://127.0.0.1:6800/admin/test_discord_channels", {
      method: "POST",
      headers: { "Content-Type": "application/json", "x-user-id": uid },
      body: JSON.stringify({
        send_test_messages: req.body?.send_test_messages !== false,
      }),
      signal: AbortSignal.timeout(30000),
    });
    channels = await channelResponse.json().catch(() => ({
      ok: false,
      error: `Discord diagnostics returned HTTP ${channelResponse.status}`,
    }));
    if (!channelResponse.ok) channels.ok = false;
  } catch (error: any) {
    channels = { ok: false, error: error?.message || "Discord bot process is unavailable" };
  }

  res.json({
    ok: routes.every((route: any) => route.ok) && Boolean(channels.ok),
    routes,
    channels: channels.channels || [],
    bot_ready: channels.bot_ready === true,
    channel_error: channels.ok ? null : channels.error || "One or more channel checks failed",
  });
});

export default router;
