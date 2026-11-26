import { Router, type Request, type Response } from "express";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

// Business Empire API — mirrors cogs/businesses.py logic so the web
// dashboard (business.html) can read state and perform actions.
// Reads/writes the same JSON files the Discord bot uses.

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

const BUSINESSES_FILE = "businesses.json";
const ECONOMY_FILE = "economy.json";

const router = Router();

type BizDef = {
  name: string;
  emoji: string;
  tier: number;
  category: string;
  desc: string;
  setup_cost: number;
  income_per_hour: number;
  collect_hours: number;
  restock_cost: number;
  restock_hours: number;
  upgrade_to: string | null;
};

// ── CATALOGUE (kept in sync with cogs/businesses.py BUSINESSES) ──
const BUSINESSES: Record<string, BizDef> = {
  clothing_store: {
    name: "Clothing Store",
    emoji: "\uD83D\uDC57",
    tier: 1,
    category: "Retail Stores",
    desc: "Fast fashion. Faster profits.",
    setup_cost: 20000,
    income_per_hour: 400,
    collect_hours: 6,
    restock_cost: 2000,
    restock_hours: 24,
    upgrade_to: "supermarket",
  },
  supermarket: {
    name: "Supermarket",
    emoji: "\uD83D\uDED2",
    tier: 2,
    category: "Retail Stores",
    desc: "Essentials, snacks, and overpriced water.",
    setup_cost: 100000,
    income_per_hour: 1500,
    collect_hours: 8,
    restock_cost: 12000,
    restock_hours: 36,
    upgrade_to: "jewelry_store",
  },
  jewelry_store: {
    name: "Jewelry Store",
    emoji: "\uD83D\uDC8D",
    tier: 3,
    category: "Retail Stores",
    desc: "Diamonds, gold, and bougie customers.",
    setup_cost: 450000,
    income_per_hour: 5500,
    collect_hours: 12,
    restock_cost: 50000,
    restock_hours: 48,
    upgrade_to: null,
  },
  real_estate_agency: {
    name: "Real Estate Agency",
    emoji: "\uD83C\uDFE0",
    tier: 1,
    category: "Real Estate & Construction",
    desc: "Buy low, sell high, take 3%.",
    setup_cost: 50000,
    income_per_hour: 900,
    collect_hours: 8,
    restock_cost: 6000,
    restock_hours: 36,
    upgrade_to: "construction_company",
  },
  construction_company: {
    name: "Construction Company",
    emoji: "\uD83C\uDFD7\uFE0F",
    tier: 2,
    category: "Real Estate & Construction",
    desc: "Builds skyscrapers. Prints money.",
    setup_cost: 350000,
    income_per_hour: 7000,
    collect_hours: 16,
    restock_cost: 60000,
    restock_hours: 72,
    upgrade_to: null,
  },
  bank: {
    name: "Bank",
    emoji: "\uD83C\uDFE6",
    tier: 1,
    category: "Services & Finance",
    desc: "Set loan rates. Print money. Legally.",
    setup_cost: 200000,
    income_per_hour: 4000,
    collect_hours: 12,
    restock_cost: 25000,
    restock_hours: 48,
    upgrade_to: "holding_company",
  },
  holding_company: {
    name: "Holding Company",
    emoji: "\uD83C\uDFDB\uFE0F",
    tier: 2,
    category: "Services & Finance",
    desc: "The highest tier of corporate management. You own everything.",
    setup_cost: 1500000,
    income_per_hour: 30000,
    collect_hours: 24,
    restock_cost: 150000,
    restock_hours: 72,
    upgrade_to: null,
  },
  coffee_shop: {
    name: "Coffee Shop",
    emoji: "\u2615",
    tier: 1,
    category: "Restaurants & Hospitality",
    desc: "7 dollar lattes. Infinite customer loyalty.",
    setup_cost: 12000,
    income_per_hour: 280,
    collect_hours: 4,
    restock_cost: 1200,
    restock_hours: 24,
    upgrade_to: "restaurant",
  },
  restaurant: {
    name: "Restaurant",
    emoji: "\uD83C\uDF7D\uFE0F",
    tier: 2,
    category: "Restaurants & Hospitality",
    desc: "Michelin star pending. Profits confirmed.",
    setup_cost: 80000,
    income_per_hour: 1800,
    collect_hours: 8,
    restock_cost: 10000,
    restock_hours: 36,
    upgrade_to: "nightclub",
  },
  nightclub: {
    name: "Nightclub",
    emoji: "\uD83C\uDFB6",
    tier: 3,
    category: "Restaurants & Hospitality",
    desc: "Cover charge, overpriced drinks. Everyone pays.",
    setup_cost: 350000,
    income_per_hour: 7500,
    collect_hours: 12,
    restock_cost: 45000,
    restock_hours: 48,
    upgrade_to: null,
  },
  taxi_company: {
    name: "Taxi Company",
    emoji: "\uD83D\uDE95",
    tier: 1,
    category: "Transportation & Logistics",
    desc: "24/7 operation. The city never sleeps.",
    setup_cost: 30000,
    income_per_hour: 600,
    collect_hours: 6,
    restock_cost: 3500,
    restock_hours: 24,
    upgrade_to: "logistics_company",
  },
  logistics_company: {
    name: "Logistics Company",
    emoji: "\uD83D\uDE9A",
    tier: 2,
    category: "Transportation & Logistics",
    desc: "Fleets, warehouses, contracts. Big scale.",
    setup_cost: 250000,
    income_per_hour: 5000,
    collect_hours: 12,
    restock_cost: 35000,
    restock_hours: 60,
    upgrade_to: null,
  },
  football_club: {
    name: "Football Club",
    emoji: "\u26BD",
    tier: 1,
    category: "Entertainment & Sports",
    desc: "Buy players. Win trophies. Bankrupt eventually.",
    setup_cost: 120000,
    income_per_hour: 2200,
    collect_hours: 10,
    restock_cost: 20000,
    restock_hours: 48,
    upgrade_to: "basketball_club",
  },
  basketball_club: {
    name: "Basketball Club",
    emoji: "\uD83C\uDFC0",
    tier: 2,
    category: "Entertainment & Sports",
    desc: "Sneaker deals and TV rights money.",
    setup_cost: 400000,
    income_per_hour: 7000,
    collect_hours: 12,
    restock_cost: 55000,
    restock_hours: 60,
    upgrade_to: "hockey_club",
  },
  hockey_club: {
    name: "Hockey Club",
    emoji: "\uD83C\uDFD2",
    tier: 3,
    category: "Entertainment & Sports",
    desc: "Arena packed. Merchandise flying. Cups incoming.",
    setup_cost: 900000,
    income_per_hour: 15000,
    collect_hours: 16,
    restock_cost: 100000,
    restock_hours: 72,
    upgrade_to: null,
  },
  it_company: {
    name: "IT Company",
    emoji: "\uD83D\uDCBB",
    tier: 1,
    category: "Tech & Automotive",
    desc: "Develops software. Sells subscriptions. Scales infinitely.",
    setup_cost: 60000,
    income_per_hour: 1200,
    collect_hours: 8,
    restock_cost: 8000,
    restock_hours: 48,
    upgrade_to: "car_dealership",
  },
  car_dealership: {
    name: "Car Dealership",
    emoji: "\uD83C\uDFCE\uFE0F",
    tier: 2,
    category: "Tech & Automotive",
    desc: "Buy, repair, flip. Commission stacks.",
    setup_cost: 300000,
    income_per_hour: 6000,
    collect_hours: 12,
    restock_cost: 40000,
    restock_hours: 60,
    upgrade_to: null,
  },
  gas_station: {
    name: "Gas Station",
    emoji: "\u26FD",
    tier: 1,
    category: "Energy",
    desc: "Everyone needs fuel. You own the pump.",
    setup_cost: 25000,
    income_per_hour: 550,
    collect_hours: 6,
    restock_cost: 3000,
    restock_hours: 24,
    upgrade_to: "oil_company",
  },
  oil_company: {
    name: "Oil & Gas Company",
    emoji: "\uD83D\uDED2\uFE0F",
    tier: 2,
    category: "Energy",
    desc: "Drill. Refine. Export. Repeat.",
    setup_cost: 800000,
    income_per_hour: 18000,
    collect_hours: 24,
    restock_cost: 120000,
    restock_hours: 72,
    upgrade_to: null,
  },
  stock_portfolio: {
    name: "Stock Portfolio",
    emoji: "\uD83D\uDCC8",
    tier: 1,
    category: "Investments & Markets",
    desc: "Diversified holdings. Dividends every cycle.",
    setup_cost: 40000,
    income_per_hour: 800,
    collect_hours: 8,
    restock_cost: 5000,
    restock_hours: 48,
    upgrade_to: "crypto_exchange",
  },
  crypto_exchange: {
    name: "Crypto Exchange",
    emoji: "\u20BF",
    tier: 2,
    category: "Investments & Markets",
    desc: "High volatility. Higher returns. Sometimes.",
    setup_cost: 500000,
    income_per_hour: 12000,
    collect_hours: 12,
    restock_cost: 70000,
    restock_hours: 48,
    upgrade_to: null,
  },
};

type Entry = {
  type: string;
  started_at: string;
  last_collected: string;
  stocked_until: string | null;
};

function readJson(file: string): any {
  const p = path.join(ROOT, file);
  if (!fs.existsSync(p)) return null;
  try {
    return JSON.parse(fs.readFileSync(p, "utf8"));
  } catch {
    return null;
  }
}
function writeJson(file: string, data: unknown) {
  fs.writeFileSync(path.join(ROOT, file), JSON.stringify(data, null, 4));
}

function loadBusinesses(): Record<string, Entry[]> {
  return readJson(BUSINESSES_FILE) || {};
}
function loadEconomy(): Record<string, any> {
  return readJson(ECONOMY_FILE) || {};
}
function getBalance(uid: string): number {
  return loadEconomy()[uid]?.balance ?? 0;
}
function updateBalance(uid: string, delta: number) {
  const econ = loadEconomy();
  if (!econ[uid]) econ[uid] = { balance: 0 };
  econ[uid].balance = Math.max(0, (econ[uid].balance ?? 0) + delta);
  writeJson(ECONOMY_FILE, econ);
}
function saveUsername(uid: string, username: string) {
  const econ = loadEconomy();
  if (!econ[uid]) econ[uid] = { balance: 0 };
  econ[uid].username = username;
  writeJson(ECONOMY_FILE, econ);
}
function getUserBiz(uid: string): Entry[] {
  return loadBusinesses()[uid] || [];
}
function saveUserBiz(uid: string, list: Entry[]) {
  const data = loadBusinesses();
  data[uid] = list;
  writeJson(BUSINESSES_FILE, data);
}
function isStocked(e: Entry): boolean {
  if (!e.stocked_until) return false;
  return new Date() < new Date(e.stocked_until);
}
function hoursBetween(a: Date, b: Date): number {
  return (b.getTime() - a.getTime()) / 3600000;
}
function calcPending(e: Entry): number {
  const b = BUSINESSES[e.type];
  if (!b || !e.stocked_until) return 0;
  const last = new Date(e.last_collected);
  const stockEnd = new Date(e.stocked_until);
  const earnUntil = new Date(Math.min(Date.now(), stockEnd.getTime()));
  if (earnUntil <= last) return 0;
  const hours = hoursBetween(last, earnUntil);
  const capped = Math.min(hours, b.collect_hours);
  return Math.floor(capped * b.income_per_hour);
}

function webGetState(uid: string) {
  const list = getUserBiz(uid);
  const owned = [] as any[];
  for (const e of list) {
    const b = BUSINESSES[e.type];
    if (!b) continue;
    const stocked = isStocked(e);
    const last = new Date(e.last_collected);
    const hoursLeft = Math.max(
      0,
      b.collect_hours - hoursBetween(last, new Date()),
    );
    let stockLeft = 0;
    if (stocked && e.stocked_until)
      stockLeft = Math.max(
        0,
        hoursBetween(new Date(), new Date(e.stocked_until)),
      );
    owned.push({
      type: e.type,
      stocked,
      stock_hours_left: Math.round(stockLeft * 100) / 100,
      collect_hours_left: Math.round(hoursLeft * 100) / 100,
      ready: hoursLeft <= 0,
      pending: calcPending(e),
      rate_per_hour: b.income_per_hour,
      collect_hours: b.collect_hours,
      started_at: e.started_at,
    });
  }
  return { catalogue: BUSINESSES, owned, balance: getBalance(uid), perks: {} };
}

function bizUser(body: any): { uid: string; username: string } | null {
  const uid = String(body?.user_id ?? "").trim();
  const username = body?.username ?? "User";
  if (!uid || !/^\d+$/.test(uid)) return null;
  return { uid, username };
}

// ── GET state: /businesses.json?user_id=... ──
router.get("/businesses.json", (req: Request, res: Response) => {
  const uid = String(req.query.user_id ?? "").trim();
  if (uid && /^\d+$/.test(uid)) {
    res.json({ ok: true, ...webGetState(uid) });
    return;
  }
  res.json({
    ok: true,
    catalogue: BUSINESSES,
    owned: [],
    balance: 0,
    perks: {},
  });
});

// ── POST /biz/start ──
router.post("/biz/start", (req, res) => {
  const u = bizUser(req.body);
  if (!u) {
    res.status(400).json({ ok: false, error: "Invalid session" });
    return;
  }
  const key = String(req.body?.key ?? "")
    .toLowerCase()
    .trim();
  const b = BUSINESSES[key];
  if (!b) {
    res.json({ ok: false, error: `Unknown business '${key}'.` });
    return;
  }
  const bal = getBalance(u.uid);
  if (bal < b.setup_cost) {
    res.json({
      ok: false,
      error: `${b.name} costs ${b.setup_cost.toLocaleString()} \uD83D\uDC8E. You have ${bal.toLocaleString()} \uD83D\uDC8E.`,
    });
    return;
  }
  const list = getUserBiz(u.uid);
  if (list.some((e) => e.type === key)) {
    res.json({
      ok: false,
      error: `You already own a ${b.name}. Only one per type.`,
    });
    return;
  }
  const hasRestock = bal - b.setup_cost >= b.restock_cost;
  const totalCost = b.setup_cost + (hasRestock ? b.restock_cost : 0);
  const now = new Date();
  const stockedUntil = hasRestock
    ? new Date(now.getTime() + b.restock_hours * 3600000).toISOString()
    : null;
  updateBalance(u.uid, -totalCost);
  saveUsername(u.uid, u.username);
  list.push({
    type: key,
    started_at: now.toISOString(),
    last_collected: now.toISOString(),
    stocked_until: stockedUntil,
  });
  saveUserBiz(u.uid, list);
  res.json({
    ok: true,
    message: `${b.emoji} ${b.name} opened for business!`,
    balance: getBalance(u.uid),
  });
});

// ── POST /biz/restock ──
router.post("/biz/restock", (req, res) => {
  const u = bizUser(req.body);
  if (!u) {
    res.status(400).json({ ok: false, error: "Invalid session" });
    return;
  }
  const key = String(req.body?.key ?? "")
    .toLowerCase()
    .trim();
  const list = getUserBiz(u.uid);
  const entry = list.find((e) => e.type === key);
  if (!entry) {
    res.json({ ok: false, error: `You don't own a ${key}.` });
    return;
  }
  const b = BUSINESSES[key];
  const bal = getBalance(u.uid);
  if (bal < b.restock_cost) {
    res.json({
      ok: false,
      error: `Restock costs ${b.restock_cost.toLocaleString()} \uD83D\uDC8E. You have ${bal.toLocaleString()} \uD83D\uDC8E.`,
    });
    return;
  }
  const now = new Date();
  let newEnd: Date;
  if (entry.stocked_until && new Date(entry.stocked_until) > now)
    newEnd = new Date(
      new Date(entry.stocked_until).getTime() + b.restock_hours * 3600000,
    );
  else newEnd = new Date(now.getTime() + b.restock_hours * 3600000);
  entry.stocked_until = newEnd.toISOString();
  updateBalance(u.uid, -b.restock_cost);
  saveUsername(u.uid, u.username);
  saveUserBiz(u.uid, list);
  res.json({
    ok: true,
    message: `\u26FD ${b.name} restocked.`,
    balance: getBalance(u.uid),
  });
});

// ── POST /biz/collect ──
router.post("/biz/collect", (req, res) => {
  const u = bizUser(req.body);
  if (!u) {
    res.status(400).json({ ok: false, error: "Invalid session" });
    return;
  }
  const list = getUserBiz(u.uid);
  if (!list.length) {
    res.json({ ok: false, error: "You don't own any businesses yet." });
    return;
  }
  let totalEarned = 0;
  let anyReady = false;
  for (const entry of list) {
    const b = BUSINESSES[entry.type];
    if (!b) continue;
    const stocked = isStocked(entry);
    const last = new Date(entry.last_collected);
    const hoursLeft = Math.max(
      0,
      b.collect_hours - hoursBetween(last, new Date()),
    );
    const pending = calcPending(entry);
    if (!stocked && pending === 0) continue;
    if (hoursLeft > 0) continue;
    entry.last_collected = new Date().toISOString();
    totalEarned += pending;
    anyReady = true;
  }
  if (!anyReady) {
    res.json({ ok: false, error: "Nothing ready to collect yet." });
    return;
  }
  saveUserBiz(u.uid, list);
  updateBalance(u.uid, totalEarned);
  saveUsername(u.uid, u.username);
  res.json({
    ok: true,
    total_earned: totalEarned,
    bonus: 0,
    balance: getBalance(u.uid),
  });
});

// ── POST /biz/upgrade ──
router.post("/biz/upgrade", (req, res) => {
  const u = bizUser(req.body);
  if (!u) {
    res.status(400).json({ ok: false, error: "Invalid session" });
    return;
  }
  const key = String(req.body?.key ?? "")
    .toLowerCase()
    .trim();
  const list = getUserBiz(u.uid);
  const entry = list.find((e) => e.type === key);
  if (!entry) {
    res.json({ ok: false, error: `You don't own a ${key}.` });
    return;
  }
  const b = BUSINESSES[key];
  const nextKey = b.upgrade_to;
  if (!nextKey) {
    res.json({
      ok: false,
      error: `${b.name} is already top tier in its industry.`,
    });
    return;
  }
  const nextB = BUSINESSES[nextKey];
  const pending = calcPending(entry);
  const sellVal = Math.floor(b.setup_cost * 0.55);
  const netCost = nextB.setup_cost + nextB.restock_cost - sellVal - pending;
  const bal = getBalance(u.uid);
  if (bal < netCost) {
    res.json({
      ok: false,
      error: `Upgrade costs ${netCost.toLocaleString()} \uD83D\uDC8E net. You have ${bal.toLocaleString()} \uD83D\uDC8E.`,
    });
    return;
  }
  if (list.some((e) => e.type === nextKey)) {
    res.json({ ok: false, error: `You already own a ${nextB.name}.` });
    return;
  }
  const idx = list.indexOf(entry);
  list.splice(idx, 1);
  const now = new Date();
  list.push({
    type: nextKey,
    started_at: now.toISOString(),
    last_collected: now.toISOString(),
    stocked_until: new Date(
      now.getTime() + nextB.restock_hours * 3600000,
    ).toISOString(),
  });
  saveUserBiz(u.uid, list);
  updateBalance(u.uid, -netCost);
  saveUsername(u.uid, u.username);
  res.json({
    ok: true,
    message: `\u2B06\uFE0F ${b.name} \u2192 ${nextB.name}`,
    balance: getBalance(u.uid),
  });
});

// ── POST /biz/close ──
router.post("/biz/close", (req, res) => {
  const u = bizUser(req.body);
  if (!u) {
    res.status(400).json({ ok: false, error: "Invalid session" });
    return;
  }
  const key = String(req.body?.key ?? "")
    .toLowerCase()
    .trim();
  const list = getUserBiz(u.uid);
  const entry = list.find((e) => e.type === key);
  if (!entry) {
    res.json({ ok: false, error: `You don't own a ${key}.` });
    return;
  }
  const b = BUSINESSES[key];
  const pending = calcPending(entry);
  const sellVal = Math.floor(b.setup_cost * 0.55);
  const idx = list.indexOf(entry);
  list.splice(idx, 1);
  saveUserBiz(u.uid, list);
  updateBalance(u.uid, sellVal + pending);
  saveUsername(u.uid, u.username);
  res.json({
    ok: true,
    message: `\uD83C\uDFDA\uFE0F ${b.name} closed. Received ${(sellVal + pending).toLocaleString()} \uD83D\uDC8E.`,
    balance: getBalance(u.uid),
  });
});

import { createSession } from "../lib/session.js";

// ── POST /auth/session ── (re-login from saved localStorage session)
router.post("/auth/session", (req, res) => {
  const uid = String(req.body?.user_id ?? "").trim();
  if (!uid || !/^\d+$/.test(uid)) {
    res.status(400).json({ ok: false, error: "Invalid session" });
    return;
  }
  const econ = loadEconomy();
  const user = econ[uid];
  if (!user) {
    res.status(401).json({
      ok: false,
      error: "Unknown user. Run /market in Discord to get a fresh link.",
    });
    return;
  }
  const sessionToken = createSession(
    uid,
    user.username ?? "User " + uid.slice(-4),
  );
  res.json({
    ok: true,
    user_id: uid,
    username: user.username ?? "User " + uid.slice(-4),
    balance: user.balance ?? 0,
    session_token: sessionToken,
  });
});

export default router;
