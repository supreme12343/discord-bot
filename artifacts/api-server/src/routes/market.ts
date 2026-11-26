import { Router, type Request, type Response } from "express";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import multer from "multer";
import { createSession, requireAdmin, requireSession } from "../lib/session.js";
import { grantXp } from "../lib/leveling.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

const router = Router();

const SUPERUSER_ID = "823861966664892417";

// News webhook URL (set in Replit secrets)
const NEWS_WEBHOOK_URL = process.env.NEWS_WEBHOOK_URL;

// ── Market Config ───────────────────────────────────────────────────────────────
const MARKET_CONFIG_FILE = "market_config.json";
const _DEFAULT_MARKET_CONFIG = {
    "ai_enabled": true,
    "ai_temperature": 0.6,
    "extreme_move_probability": 0.08,
    "max_daily_pct_change": 0.25,
    "position_limit_pct": 0.10,
    "max_daily_volume_pct": 0.15,
    "ai_tick_interval": 3,
};

function loadMarketConfig(): any {
    try {
        const p = path.join(ROOT, MARKET_CONFIG_FILE);
        if (!fs.existsSync(p)) return _DEFAULT_MARKET_CONFIG;
        return { ..._DEFAULT_MARKET_CONFIG, ...JSON.parse(fs.readFileSync(p, "utf8")) };
    } catch { return _DEFAULT_MARKET_CONFIG; }
}

function saveMarketConfig(cfg: any) {
    fs.writeFileSync(path.join(ROOT, MARKET_CONFIG_FILE), JSON.stringify(cfg, null, 2));
}

let _marketConfig = loadMarketConfig();

function getMarketConfig() {
    _marketConfig = loadMarketConfig();
    return _marketConfig;
}

function readJson(file: string): any {
  const p = path.join(ROOT, file);
  if (!fs.existsSync(p)) return null;
  try { return JSON.parse(fs.readFileSync(p, "utf8")); } catch { return null; }
}

function writeJson(file: string, data: unknown) {
  fs.writeFileSync(path.join(ROOT, file), JSON.stringify(data, null, 2));
}

function normSym(s: string) {
  const u = s.toUpperCase();
  return u.startsWith("$") ? u : "$" + u;
}

function appendNewslog(headline: string, crash: boolean) {
  const log: unknown[] = readJson("newslog.json") || [];
  (log as any[]).unshift({
    text: headline, headline,
    bullish: !crash, bearish: crash,
    time: new Date().toUTCString().slice(17, 22) + " UTC",
    timestamp: new Date().toISOString(),
  });
  if ((log as any[]).length > 100) (log as any[]).splice(100);
  writeJson("newslog.json", log);
}

// ── Discord Webhook News Sender ───────────────────────────────────────────────
async function sendNewsToDiscord(headline: string, crash: boolean, stocks: any = null) {
  if (!NEWS_WEBHOOK_URL) return;

  try {
    const color = crash ? 0xE5534B : 0x1F9D5C; // Red for crash, green for pump
    const title = crash ? "📉 MARKET CRASH ALERT" : "📈 MARKET UPDATE";

    // Build movers list
    let moversText = "";
    if (stocks) {
      const movers = Object.entries(stocks)
        .filter(([_, s]: [string, any]) => Array.isArray(s?.history) && s.history.length >= 2)
        .map(([ticker, s]: [string, any]) => {
          const hist = s.history;
          const pct = ((hist[hist.length - 1] - hist[hist.length - 2]) / hist[hist.length - 2]) * 100;
          return { ticker, s, pct };
        })
        .sort((a, b) => Math.abs(b.pct) - Math.abs(a.pct))
        .slice(0, 5);

      if (movers.length > 0) {
        moversText = movers.map(m => {
          const arrow = m.pct > 0 ? "📈" : "📉";
          return `${m.s.emoji || "📊"} **${m.ticker}** ${arrow} \`${m.pct.toFixed(2)}%\` — \`${m.s.price.toLocaleString()} 💎\``;
        }).join("\n");
      }
    }

    const embed: any = {
      title,
      description: headline,
      color: crash ? 0xE5534B : 0x1F9D5C,
      timestamp: new Date().toISOString(),
      footer: { text: "PCM Exchange • Use /market for full board" },
    };

    if (moversText) {
      embed.fields = [{ name: "🏃 Top Movers", value: moversText, inline: false }];
    }

    await fetch(NEWS_WEBHOOK_URL, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ content: "@here", embeds: [embed] }),
    });
  } catch (e) {
    console.error("[Market] Failed to send news to Discord:", e);
  }
}

// ── Image upload ──────────────────────────────────────────────────────────────
const uploadsDir = path.join(ROOT, "uploads");
if (!fs.existsSync(uploadsDir)) fs.mkdirSync(uploadsDir, { recursive: true });

const storage = multer.diskStorage({
  destination: (_req, _file, cb) => cb(null, uploadsDir),
  filename: (_req, file, cb) => {
    const ext = path.extname(file.originalname) || ".png";
    cb(null, `${Date.now()}${ext}`);
  },
});
const upload = multer({ storage, limits: { fileSize: 5 * 1024 * 1024 } });

router.post("/admin/upload_image", requireAdmin, upload.single("image"), (req: Request, res: Response) => {
  if (!req.file) { res.status(400).json({ ok: false, error: "No file received" }); return; }
  const url = `/uploads/${req.file.filename}`;
  res.json({ ok: true, url });
});

function nowIso(): string { return new Date().toISOString(); }

function tsPush(s: any, price: number) {
  const now = nowIso();
  if (!Array.isArray(s.timestamps)) s.timestamps = Array(s.history.length).fill(now);
  else s.timestamps.push(now);
  if (s.timestamps.length > 50) s.timestamps = s.timestamps.slice(-50);
}

// ── POST /trade/buy ────────────────────────────────────────────────────────────
router.post("/trade/buy", requireSession, (req: Request, res: Response) => {
  // Accept user_id from session (header) OR body for backward-compat with market_ui.html
  const uid = String((req as any).user?.user_id || req.body?.user_id || "").trim();
  const { symbol, shares, username } = req.body;
  const qty = parseInt(shares);
  if (!uid || !symbol || !qty || qty <= 0) {
    res.status(400).json({ ok: false, error: "Invalid parameters" }); return;
  }

  const sym = normSym(String(symbol));
  const stocks = readJson("stocks.json");
  if (!stocks?.[sym]) { res.status(404).json({ ok: false, error: `${sym} not found` }); return; }

  const s = stocks[sym];
  const cost = Math.round(s.price * qty);

  if ((s.shares_available ?? 0) < qty) {
    res.status(400).json({ ok: false, error: `Only ${s.shares_available ?? 0} shares available` }); return;
  }

  const economy = readJson("economy.json") || {};
  // IMPORTANT: portfolios must be declared here (not inside the position limit block) to avoid ReferenceError
  const portfolios = readJson("portfolios.json") || {};
  const bal = economy[uid]?.balance ?? 0;

  if (bal < cost) {
    res.status(400).json({ ok: false, error: `Need ${cost.toLocaleString()} 💎 but only have ${bal.toLocaleString()} 💎` }); return;
  }

  // ── Circuit Breakers & Position Limits ────────────────────────────────────────
  const config = getMarketConfig();
  const isSuperuser = uid === SUPERUSER_ID;
  const positionLimitPct = config.position_limit_pct ?? 0.10;
  const maxDailyVolumePct = config.max_daily_volume_pct ?? 0.15;
  const totalShares = s.total_shares ?? s.shares_available ?? 10000;

  // Position limit: user cannot own more than position_limit_pct of total shares (skipped for superuser or if limit >= 1.0 / <= 0)
  if (!isSuperuser && positionLimitPct > 0 && positionLimitPct < 1.0) {
    const currentUserShares = (portfolios[uid]?.[sym]?.shares) ?? 0;
    const maxPosition = Math.floor(totalShares * positionLimitPct);
    if (currentUserShares + qty > maxPosition) {
      res.status(400).json({ 
        ok: false, 
        error: `Position limit reached: max ${maxPosition.toLocaleString()} shares (${(positionLimitPct*100).toFixed(0)}% of float)` 
      }); return;
    }
  }

  // Daily volume tracking (skipped for superuser or if limit >= 1.0 / <= 0)
  if (!isSuperuser && maxDailyVolumePct > 0 && maxDailyVolumePct < 1.0) {
    const today = new Date().toISOString().split("T")[0];
    const volumeFile = "market_daily_volume.json";
    let dailyVolumes = readJson(volumeFile) || {};
    if (dailyVolumes.date !== today) {
      dailyVolumes = { date: today };
    }
    const currentDailyVol = dailyVolumes[sym] ?? 0;
    const maxDailyVolume = Math.floor(totalShares * maxDailyVolumePct);
    if (currentDailyVol + qty > maxDailyVolume) {
      res.status(400).json({ 
        ok: false, 
        error: `Daily volume limit reached for ${sym}: max ${maxDailyVolume.toLocaleString()} shares/day` 
      }); return;
    }
    dailyVolumes[sym] = currentDailyVol + qty;
    dailyVolumes.date = today;
    writeJson(volumeFile, dailyVolumes);
  }
  // ──────────────────────────────────────────────────────────────────────────────

  if (!economy[uid]) economy[uid] = { balance: 0 };
  economy[uid].balance = bal - cost;
  if (username && typeof username === "string") economy[uid].username = username;

  if (!portfolios[uid]) portfolios[uid] = {};
  const pos = portfolios[uid][sym] ?? { shares: 0, avg_cost: 0 };
  const newShares = pos.shares + qty;
  const newAvg = (pos.avg_cost * pos.shares + s.price * qty) / newShares;
  portfolios[uid][sym] = { shares: newShares, avg_cost: Math.round(newAvg * 10000) / 10000 };

  stocks[sym].shares_available = Math.max(0, (s.shares_available ?? qty) - qty);

  writeJson("economy.json", economy);
  writeJson("portfolios.json", portfolios);
  writeJson("stocks.json", stocks);

  const xpInfo = grantXp(uid, 50, "stock_buy");
  const lvlMsg = xpInfo.leveled_up ? ` 🌟 LEVEL UP! You reached Season Level ${xpInfo.new_level}!` : ` (+50 Season XP)`;

  res.json({ ok: true, message: `Bought ${qty} ${sym} for ${cost.toLocaleString()} 💎${lvlMsg}`, xp: xpInfo });
});

// ── POST /trade/sell ───────────────────────────────────────────────────────────
router.post("/trade/sell", requireSession, (req: Request, res: Response) => {
  const uid = String((req as any).user?.user_id || req.body?.user_id || "").trim();
  const { symbol, shares, username } = req.body;
  const qty = parseInt(shares);
  if (!uid || !symbol || !qty || qty <= 0) {
    res.status(400).json({ ok: false, error: "Invalid parameters" }); return;
  }

  const sym = normSym(String(symbol));
  const stocks = readJson("stocks.json");
  if (!stocks?.[sym]) { res.status(404).json({ ok: false, error: `${sym} not found` }); return; }

  const portfolios = readJson("portfolios.json") || {};
  const pos = portfolios[uid]?.[sym];

  if (!pos || pos.shares < qty) {
    res.status(400).json({ ok: false, error: `Only have ${pos?.shares ?? 0} shares of ${sym}` }); return;
  }

  const s = stocks[sym];
  const proceeds = Math.round(s.price * qty);
  const pnl = Math.round((s.price - pos.avg_cost) * qty);

  portfolios[uid][sym].shares -= qty;
  if (portfolios[uid][sym].shares === 0) delete portfolios[uid][sym];

  const economy = readJson("economy.json") || {};
  if (!economy[uid]) economy[uid] = { balance: 0 };
  economy[uid].balance = (economy[uid].balance ?? 0) + proceeds;

  stocks[sym].shares_available = (stocks[sym].shares_available ?? 0) + qty;
  if (username && typeof username === "string") economy[uid].username = username;

  // ── Daily Volume Tracking (selling counts too) ────────────────────────────────
  const today = new Date().toISOString().split("T")[0];
  const volumeFile = "market_daily_volume.json";
  let dailyVolumes = readJson("market_daily_volume.json") || {};
  if (dailyVolumes.date !== today) {
    dailyVolumes = { date: today };
  }
  dailyVolumes[sym] = (dailyVolumes[sym] ?? 0) + qty;
  dailyVolumes.date = today;
  writeJson("market_daily_volume.json", dailyVolumes);
  // ──────────────────────────────────────────────────────────────────────────────

  writeJson("economy.json", economy);
  writeJson("portfolios.json", portfolios);
  writeJson("stocks.json", stocks);

  const xpInfo = grantXp(uid, 50, "stock_sell");
  const lvlMsg = xpInfo.leveled_up ? ` 🌟 LEVEL UP! You reached Season Level ${xpInfo.new_level}!` : ` (+50 Season XP)`;

  const sign = pnl >= 0 ? "+" : "";
  res.json({ ok: true, message: `Sold ${qty} ${sym} for ${proceeds.toLocaleString()} 💎 (P&L: ${sign}${pnl.toLocaleString()} 💎)${lvlMsg}`, xp: xpInfo });
});

// ── POST /trade/gift ────────────────────────────────────────────────────────────
// Transfer shares without selling them. The recipient receives the sender's
// cost basis so portfolio P&L remains meaningful after the transfer.
router.post("/trade/gift", requireSession, (req: Request, res: Response) => {
  const fromUserId = String(req.body?.from_user_id ?? req.body?.user_id ?? "").trim();
  const toUserId = String(req.body?.to_user_id ?? "").trim();
  const qty = Number(req.body?.shares);
  const symbol = String(req.body?.symbol ?? "").trim();

  if (!/^\d+$/.test(fromUserId) || !/^\d+$/.test(toUserId) || fromUserId === toUserId) {
    res.status(400).json({ ok: false, error: "Valid, different sender and recipient IDs are required" });
    return;
  }
  if (fromUserId !== String((req as any).user?.user_id || "")) {
    res.status(403).json({ ok: false, error: "You can only gift shares from your own portfolio" });
    return;
  }
  if (!Number.isInteger(qty) || qty <= 0) {
    res.status(400).json({ ok: false, error: "Shares must be a positive whole number" });
    return;
  }

  const sym = normSym(symbol);
  const stocks = readJson("stocks.json");
  if (!stocks?.[sym]) {
    res.status(404).json({ ok: false, error: `${sym} not found` });
    return;
  }

  const portfolios = readJson("portfolios.json") || {};
  const sender = portfolios[fromUserId]?.[sym];
  const held = Number(sender?.shares ?? 0);
  if (!sender || held < qty) {
    res.status(400).json({ ok: false, error: `You only own ${held} shares of ${sym}` });
    return;
  }

  if (!portfolios[fromUserId]) portfolios[fromUserId] = {};
  if (!portfolios[toUserId]) portfolios[toUserId] = {};

  const recipient = portfolios[toUserId][sym];
  const senderAvgCost = Number(sender.avg_cost ?? stocks[sym].price ?? 0);
  const recipientShares = Number(recipient?.shares ?? 0);
  const recipientAvgCost = Number(recipient?.avg_cost ?? 0);

  sender.shares = held - qty;
  if (sender.shares === 0) delete portfolios[fromUserId][sym];

  const combinedShares = recipientShares + qty;
  portfolios[toUserId][sym] = {
    shares: combinedShares,
    avg_cost: combinedShares > 0
      ? Math.round(((recipientAvgCost * recipientShares) + (senderAvgCost * qty)) / combinedShares * 10000) / 10000
      : 0,
  };

  writeJson("portfolios.json", portfolios);
  const recipientName = String(req.body?.to_username ?? "the recipient");
  res.json({
    ok: true,
    message: `Gifted ${qty.toLocaleString()} ${sym} to ${recipientName}.`,
    symbol: sym,
    shares: qty,
    from_user_id: fromUserId,
    to_user_id: toUserId,
  });
});

// ── POST /admin/addstock ───────────────────────────────────────────────────────
router.post("/admin/addstock", requireAdmin, (req: Request, res: Response) => {
  const { symbol, name, emoji, price, volatility, desc, image_url, shares, total_shares } = req.body;
  if (!symbol || !name) { res.status(400).json({ ok: false, error: "symbol and name required" }); return; }

  const sym = normSym(String(symbol));
  const stocks = readJson("stocks.json") || {};
  if (stocks[sym]) { res.status(400).json({ ok: false, error: `${sym} already exists` }); return; }

  const p = parseFloat(price) || 100;
  const vol = Math.min(0.99, Math.max(0.05, parseFloat(volatility) || 0.2));
  const sh = parseInt(shares ?? total_shares) || 10000;

  stocks[sym] = {
    name: String(name),
    emoji: String(emoji || "📊"),
    price: Math.round(p * 100) / 100,
    history: [Math.round(p * 100) / 100],
    volatility: Math.round(vol * 100) / 100,
    image_url: image_url || "",
    desc: String(desc || ""),
    total_shares: sh,
    shares_available: sh,
    owners: {},
  };

  writeJson("stocks.json", stocks);
  res.json({ ok: true, message: `${sym} listed at ${p} 💎` });
});

// ── POST /admin/removestock ────────────────────────────────────────────────────
router.post("/admin/removestock", requireAdmin, (req: Request, res: Response) => {
  const { symbol } = req.body;
  if (!symbol) { res.status(400).json({ ok: false, error: "symbol required" }); return; }

  const sym = normSym(String(symbol));
  const stocks = readJson("stocks.json") || {};
  if (!stocks[sym]) { res.status(404).json({ ok: false, error: `${sym} not found` }); return; }

  delete stocks[sym];
  writeJson("stocks.json", stocks);
  res.json({ ok: true, message: `${sym} delisted` });
});

// ── POST /admin/forceevent ─────────────────────────────────────────────────────
// event values from the HTML select:
//   "crash_all" | "bull_all" | "wild" | "crash_$SYM" | "moon_$SYM"
router.post("/admin/forceevent", requireAdmin, async (req: Request, res: Response) => {
  const { event } = req.body;
  const val = String(event || "wild");
  const stocks = readJson("stocks.json");
  if (!stocks) { res.status(500).json({ ok: false, error: "stocks.json missing" }); return; }

  let headline = "";
  let crash = false;

  if (val === "crash_all") {
    Object.values(stocks).forEach((s: any) => {
      s.price = Math.max(0.01, Math.round(s.price * 0.65 * 10000) / 10000);
      s.history.push(s.price); tsPush(s, s.price);
      if (s.history.length > 50) s.history = s.history.slice(-50);
    });
    headline = "📉 GLOBAL MEME RECESSION: All tickers bleed.";
    crash = true;

  } else if (val === "bull_all") {
    Object.values(stocks).forEach((s: any) => {
      s.price = Math.max(0.01, Math.round(s.price * 1.6 * 10000) / 10000);
      s.history.push(s.price); tsPush(s, s.price);
      if (s.history.length > 50) s.history = s.history.slice(-50);
    });
    headline = "🎉 BULL RUN: PCM server hits 100 members. Everything pumps.";
    crash = false;

  } else if (val === "wild") {
    Object.values(stocks).forEach((s: any) => {
      const m = 0.4 + Math.random() * 2.1;
      s.price = Math.max(0.01, Math.round(s.price * m * 10000) / 10000);
      s.history.push(s.price); tsPush(s, s.price);
      if (s.history.length > 50) s.history = s.history.slice(-50);
    });
    headline = "🎲 WILD CARD EVENT: All prices went completely insane.";
    crash = false;

  } else if (val.startsWith("crash_")) {
    const sym = val.slice(6);
    if (stocks[sym]) {
      stocks[sym].price = Math.max(0.01, Math.round(stocks[sym].price * 0.4 * 10000) / 10000);
      stocks[sym].history.push(stocks[sym].price); tsPush(stocks[sym], stocks[sym].price);
      if (stocks[sym].history.length > 50) stocks[sym].history = stocks[sym].history.slice(-50);
    }
    headline = `💥 CRASH: ${sym} tanks hard.`;
    crash = true;

  } else if (val.startsWith("moon_")) {
    const sym = val.slice(5);
    if (stocks[sym]) {
      stocks[sym].price = Math.max(0.01, Math.round(stocks[sym].price * 2.5 * 10000) / 10000);
      stocks[sym].history.push(stocks[sym].price); tsPush(stocks[sym], stocks[sym].price);
      if (stocks[sym].history.length > 50) stocks[sym].history = stocks[sym].history.slice(-50);
    }
    headline = `🚀 MOON: ${sym} goes to the moon!`;
    crash = false;

  } else {
    res.status(400).json({ ok: false, error: `Unknown event: ${val}` }); return;
  }

  writeJson("stocks.json", stocks);
  appendNewslog(headline, crash);
  await sendNewsToDiscord(headline, crash, stocks);
  res.json({ ok: true, headline });
});

// ── POST /admin/updatestock ────────────────────────────────────────────────────
router.post("/admin/updatestock", requireAdmin, (req: Request, res: Response) => {
  const { symbol, name, emoji, price, volatility, desc, image_url, shares } = req.body;
  if (!symbol) { res.status(400).json({ ok: false, error: "symbol required" }); return; }

  const sym = normSym(String(symbol));
  const stocks = readJson("stocks.json") || {};
  if (!stocks[sym]) { res.status(404).json({ ok: false, error: `${sym} not found — use addstock to create it` }); return; }

  const s = stocks[sym];
  if (name)       s.name       = String(name);
  if (emoji)      s.emoji      = String(emoji);
  if (price)      s.price      = Math.round(parseFloat(price) * 100) / 100;
  if (volatility) s.volatility = Math.min(0.99, Math.max(0.05, parseFloat(volatility)));
  if (desc  !== undefined) s.desc      = String(desc);
  if (image_url !== undefined && image_url !== "") s.image_url = String(image_url);
  if (shares) {
    const sh  = parseInt(shares);
    const diff = sh - (s.total_shares || 0);
    s.total_shares     = sh;
    s.shares_available = Math.max(0, (s.shares_available || 0) + diff);
  }

  writeJson("stocks.json", stocks);
  res.json({ ok: true, message: `${sym} updated` });
});

// ── POST /admin/assignowner ────────────────────────────────────────────────────
router.post("/admin/assignowner", requireAdmin, (req: Request, res: Response) => {
  const { ticker, user_id, title } = req.body;
  if (!ticker || !user_id) { res.status(400).json({ ok: false, error: "ticker and user_id required" }); return; }

  const sym = normSym(String(ticker));
  const stocks = readJson("stocks.json") || {};
  if (!stocks[sym]) { res.status(404).json({ ok: false, error: `${sym} not found` }); return; }

  if (!stocks[sym].owners) stocks[sym].owners = {};
  stocks[sym].owners[String(user_id)] = { title: title || "" };

  writeJson("stocks.json", stocks);
  res.json({ ok: true, message: `Owner assigned to ${sym}` });
});

// ── POST /admin/givemoney ──────────────────────────────────────────────────────
router.post("/admin/givemoney", requireAdmin, (req: Request, res: Response) => {
  const { user_id, amount } = req.body;
  const amt = parseInt(amount) || 0;
  if (!user_id || amt <= 0) { res.status(400).json({ ok: false, error: "user_id and positive amount required" }); return; }

  const economy = readJson("economy.json") || {};
  const uid = String(user_id);
  if (!economy[uid]) economy[uid] = { balance: 0 };
  economy[uid].balance = (economy[uid].balance ?? 0) + amt;

  writeJson("economy.json", economy);
  res.json({ ok: true, message: `Gave ${amt.toLocaleString()} 💎 to user ${uid}` });
});

// ── POST /auth/verify ─────────────────────────────────────────────────────────
// Called by market_ui.html on page load when ?token= is present.
// Reads auth_tokens.json written by cogs/stocks.py generate_auth_token().
router.post("/auth/verify", (req: Request, res: Response) => {
  const token = String(req.body?.token || "").trim();
  if (!token) { res.status(400).json({ ok: false, error: "No token provided" }); return; }

  const tokensPath = path.join(ROOT, "auth_tokens.json");
  let tokens: Record<string, { user_id: string; username: string; expires_at: string }> = {};
  try {
    if (fs.existsSync(tokensPath)) tokens = JSON.parse(fs.readFileSync(tokensPath, "utf8"));
  } catch { /* malformed file — treat as empty */ }

  const entry = tokens[token];
  if (!entry) { res.status(401).json({ ok: false, error: "Invalid or expired token" }); return; }

  if (new Date() > new Date(entry.expires_at)) {
    delete tokens[token];
    fs.writeFileSync(tokensPath, JSON.stringify(tokens));
    res.status(401).json({ ok: false, error: "Invalid or expired token" }); return;
  }

  // One-time use — delete immediately after verifying
  delete tokens[token];
  fs.writeFileSync(tokensPath, JSON.stringify(tokens));

  const sessionToken = createSession(entry.user_id, entry.username);
  res.json({ ok: true, user_id: entry.user_id, username: entry.username, session_token: sessionToken });
});

export default router;
