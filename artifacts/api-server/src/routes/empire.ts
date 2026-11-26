import { Router, type Request, type Response } from "express";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

// PCM EMPIRE API — mirrors cogs/empire.py, realestate.py, garage.py.
// Net worth = cash + stocks + properties + businesses + garage assets.
// Reads/writes the same JSON files the Discord bot uses.

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

const ECONOMY_FILE = "economy.json";
const PROPERTIES_FILE = "properties.json";
const BUSINESSES_FILE = "businesses.json";
const GARAGE_FILE = "garage.json";
const PORTFOLIO_FILE = "portfolios.json";
const STOCKS_FILE = "stocks.json";

const DAILY_BASE = 1000;

const router = Router();

// ── RANKS (from empire.py) ──
const RANKS: [number, string, string][] = [
  [0, "\uD83E\uDEA8 Broke", "You owe the streets."],
  [10000, "\uD83C\uDF31 Hustler", "You're getting started."],
  [50000, "\uD83D\uDCBC Small Timer", "Some assets, some clout."],
  [200000, "\uD83D\uDCC8 Investor", "You know what you're doing."],
  [500000, "\uD83C\uDFD9\uFE0F Mogul", "The city knows your name."],
  [1000000, "\uD83D\uDC8E Millionaire", "Seven figures. No cap."],
  [5000000, "\uD83C\uDFC6 Tycoon", "Empire building in progress."],
  [10000000, "\uD83D\uDC51 Kingpin", "You run this."],
  [50000000, "\uD83C\uDF0D Oligarch", "Nations fear your balance."],
  [100000000, "\uD83D\uDE80 PCM God", "There is no ceiling left."],
];

type PropDef = { name: string; emoji: string; tier: number; category: string; desc: string; price: number; income_per_hour: number; collect_hours: number; upkeep: number; upgrade_to: string | null };
const PROPERTIES: Record<string, PropDef> = {
  shack:{name:"Rundown Shack",emoji:"\uD83D\uDED6",tier:1,category:"Residential",desc:"Barely standing but it earns.",price:5000,income_per_hour:120,collect_hours:4,upkeep:50,upgrade_to:"apartment"},
  apartment:{name:"City Apartment",emoji:"\uD83C\uDFE2",tier:2,category:"Residential",desc:"Solid rental income. Mid vibes.",price:25000,income_per_hour:500,collect_hours:6,upkeep:200,upgrade_to:"mansion"},
  mansion:{name:"Suburban Mansion",emoji:"\uD83C\uDFE1",tier:3,category:"Residential",desc:"The neighbours are jealous.",price:120000,income_per_hour:2000,collect_hours:8,upkeep:800,upgrade_to:"penthouse"},
  penthouse:{name:"Luxury Penthouse",emoji:"\uD83C\uDF06",tier:4,category:"Residential",desc:"Top floor. Views unmatched. Ego inflated.",price:500000,income_per_hour:7500,collect_hours:12,upkeep:3000,upgrade_to:null},
  kiosk:{name:"Street Kiosk",emoji:"\uD83C\uDFEA",tier:1,category:"Commercial",desc:"Sells snacks. Surprisingly profitable.",price:8000,income_per_hour:200,collect_hours:4,upkeep:80,upgrade_to:"shopfront"},
  shopfront:{name:"Retail Shopfront",emoji:"\uD83C\uDFAC",tier:2,category:"Commercial",desc:"Prime location. High foot traffic.",price:50000,income_per_hour:900,collect_hours:6,upkeep:350,upgrade_to:"office_tower"},
  office_tower:{name:"Office Tower",emoji:"\uD83C\uDFD9\uFE0F",tier:3,category:"Commercial",desc:"Corporate tenants pay on time. Usually.",price:300000,income_per_hour:4500,collect_hours:10,upkeep:1800,upgrade_to:null},
  warehouse:{name:"Storage Warehouse",emoji:"\uD83C\uDFED",tier:1,category:"Industrial",desc:"Rent it out. Don't ask what they store.",price:15000,income_per_hour:350,collect_hours:6,upkeep:150,upgrade_to:"factory"},
  factory:{name:"Production Factory",emoji:"\u2699\uFE0F",tier:2,category:"Industrial",desc:"Automated. Profitable. Loud.",price:180000,income_per_hour:3500,collect_hours:12,upkeep:1400,upgrade_to:null},
  island:{name:"Private Island",emoji:"\uD83C\uDFDD\uFE0F",tier:5,category:"Luxury",desc:"The flex is the point.",price:2000000,income_per_hour:25000,collect_hours:24,upkeep:10000,upgrade_to:null},
};

type AssetDef = { name: string; emoji: string; category: string; tier: number; desc: string; price: number; resale: number; perk: string; perk_type: string | null; perk_value: number };
const ASSETS: Record<string, AssetDef> = {
  beater:{name:"2003 Civic (Beater)",emoji:"\uD83D\uDE97",category:"Cars",tier:1,desc:"Gets you there. Barely.",price:8000,resale:0.50,perk:"No perk. It's a beater.",perk_type:null,perk_value:0},
  sports_car:{name:"Sports Car",emoji:"\uD83C\uDFCE\uFE0F",category:"Cars",tier:2,desc:"Goes fast. Makes the neighbours stare.",price:75000,resale:0.60,perk:"-1h on all business collect cooldowns.",perk_type:"biz_cooldown_reduction",perk_value:1},
  supercar:{name:"Supercar",emoji:"\uD83D\uDE80",category:"Cars",tier:3,desc:"Lambo but we're not allowed to say that for legal reasons.",price:400000,resale:0.65,perk:"-2h on all business collect cooldowns + +5% property income.",perk_type:"biz_cooldown_reduction_2",perk_value:2},
  motorcycle:{name:"Street Motorcycle",emoji:"\uD83C\uDFCD\uFE0F",category:"Bikes",tier:1,desc:"Wind in your hair. Death wish optional.",price:15000,resale:0.55,perk:"+200 \uD83D\uDC8E bonus on every /collectrent.",perk_type:"property_collect_bonus",perk_value:200},
  superbike:{name:"Superbike",emoji:"\uD83D\uDCA8",category:"Bikes",tier:2,desc:"Street illegal. Server legal.",price:60000,resale:0.60,perk:"+750 \uD83D\uDC8E bonus on every /collectrent.",perk_type:"property_collect_bonus",perk_value:750},
  speedboat:{name:"Speedboat",emoji:"\u26F5",category:"Water",tier:1,desc:"Weekend vibes. Lake ready.",price:50000,resale:0.55,perk:"+500 \uD83D\uDC8E bonus on every /collectbiz.",perk_type:"biz_collect_bonus",perk_value:500},
  yacht:{name:"Luxury Yacht",emoji:"\uD83D\uDEE5\uFE0F",category:"Water",tier:2,desc:"Floating penthouse. Dock parties included.",price:500000,resale:0.65,perk:"+5,000 \uD83D\uDC8E bonus on every /collectbiz + access to exclusive stocks.",perk_type:"biz_collect_bonus",perk_value:5000},
  superyacht:{name:"Superyacht",emoji:"\uD83D\uDEA2",category:"Water",tier:3,desc:"It's not a yacht. It's a city that floats.",price:3000000,resale:0.70,perk:"+20,000 \uD83D\uDC8E bonus on every collection (property + biz).",perk_type:"all_collect_bonus",perk_value:20000},
  helicopter:{name:"Helicopter",emoji:"\uD83D\uDE81",category:"Air",tier:1,desc:"Skip traffic. Impress everyone.",price:250000,resale:0.60,perk:"+10% income on all properties.",perk_type:"property_income_mult",perk_value:0.10},
  private_jet:{name:"Private Jet",emoji:"\u2708\uFE0F",category:"Air",tier:2,desc:"No TSA. No delays. Just vibes.",price:1500000,resale:0.65,perk:"+15% income on all businesses + properties.",perk_type:"all_income_mult",perk_value:0.15},
  space_rocket:{name:"Space Rocket",emoji:"\uD83D\uDEF8",category:"Air",tier:3,desc:"You've officially lost the plot. Respect.",price:10000000,resale:0.50,perk:"+25% all income + +50,000 \uD83D\uDC8E bonus every collection.",perk_type:"godmode",perk_value:0.25},
  gold_chain:{name:"Gold Chain",emoji:"\uD83D\uDCFF",category:"Flex",tier:1,desc:"Heavy. Tacky. Required.",price:5000,resale:0.40,perk:"+100 \uD83D\uDC8E on every balance check. Purely cosmetic really.",perk_type:"cosmetic",perk_value:0},
  diamond_watch:{name:"Diamond Watch",emoji:"\u231A",category:"Flex",tier:2,desc:"You know what time it is. Rich o'clock.",price:150000,resale:0.55,perk:"+2,000 \uD83D\uDC8E daily passive drop (auto-credited every 24h).",perk_type:"daily_bonus",perk_value:2000},
  crown:{name:"Solid Gold Crown",emoji:"\uD83D\uDC51",category:"Flex",tier:3,desc:"There is no tier above this. You win.",price:5000000,resale:0.50,perk:"+10,000 \uD83D\uDC8E daily drop + shown as Crown holder on /empire.",perk_type:"daily_bonus",perk_value:10000},
};

type PropEntry = { type: string; purchased_at: string; last_collected: string };
type AssetEntry = { asset_key: string; purchased_at: string };

function readJson(file: string): any { const p = path.join(ROOT, file); if (!fs.existsSync(p)) return null; try { return JSON.parse(fs.readFileSync(p, "utf8")); } catch { return null; } }
function writeJson(file: string, data: unknown) { fs.writeFileSync(path.join(ROOT, file), JSON.stringify(data, null, 4)); }
function loadEconomy(): Record<string, any> { return readJson(ECONOMY_FILE) || {}; }
function getBalance(uid: string): number { return (loadEconomy()[uid]?.balance) ?? 0; }
function updateBalance(uid: string, delta: number) { const e = loadEconomy(); if (!e[uid]) e[uid] = { balance: 0 }; e[uid].balance = Math.max(0, (e[uid].balance ?? 0) + delta); writeJson(ECONOMY_FILE, e); }
function saveUsername(uid: string, username: string) { const e = loadEconomy(); if (!e[uid]) e[uid] = { balance: 0 }; e[uid].username = username; writeJson(ECONOMY_FILE, e); }
function hoursBetween(a: Date, b: Date): number { return (b.getTime() - a.getTime()) / 3600000; }

function getUserProps(uid: string): PropEntry[] { return (readJson(PROPERTIES_FILE) || {})[uid] || []; }
function saveUserProps(uid: string, list: PropEntry[]) { const d = readJson(PROPERTIES_FILE) || {}; d[uid] = list; writeJson(PROPERTIES_FILE, d); }
function getUserGarage(uid: string): AssetEntry[] { return (readJson(GARAGE_FILE) || {})[uid] || []; }
function saveUserGarage(uid: string, list: AssetEntry[]) { const d = readJson(GARAGE_FILE) || {}; d[uid] = list; writeJson(GARAGE_FILE, d); }

function getPerks(uid: string): Record<string, number> {
  const items = getUserGarage(uid);
  const perks: Record<string, number> = {};
  for (const e of items) {
    const a = ASSETS[e.asset_key];
    if (a?.perk_type && (!(a.perk_type in perks) || a.perk_value > perks[a.perk_type])) perks[a.perk_type] = a.perk_value;
  }
  return perks;
}

function propPending(entry: PropEntry): number {
  const p = PROPERTIES[entry.type];
  if (!p) return 0;
  const last = new Date(entry.last_collected);
  const hours = Math.min(hoursBetween(last, new Date()), p.collect_hours);
  const gross = Math.floor(hours * p.income_per_hour);
  const upkeep = Math.floor(hours * (p.upkeep / p.collect_hours));
  return Math.max(0, gross - upkeep);
}

function calcStockValue(uid: string): number {
  const stocks = readJson(STOCKS_FILE) || {};
  const port = (readJson(PORTFOLIO_FILE) || {})[uid] || {};
  let v = 0;
  for (const sym of Object.keys(port)) v += (stocks[sym]?.price ?? 0) * (port[sym]?.shares ?? 0);
  return Math.floor(v);
}
function calcPropValue(uid: string): number { return getUserProps(uid).reduce((s, e) => s + (PROPERTIES[e.type]?.price ?? 0), 0); }
function calcBizValue(uid: string): number {
  const biz = (readJson(BUSINESSES_FILE) || {})[uid] || [];
  // setup_cost * 0.5 — mirror empire.py; businesses catalogue lives in biz.ts,
  // so use a minimal cost map embedded here for valuation only.
  return biz.reduce((s: number, e: any) => s + Math.floor((BIZ_SETUP[e.type] ?? 0) * 0.5), 0);
}
function calcGarageValue(uid: string): number { return getUserGarage(uid).reduce((s, e) => { const a = ASSETS[e.asset_key]; return s + (a ? Math.floor(a.price * a.resale) : 0); }, 0); }

// Minimal setup-cost map for business net-worth valuation (keys match biz.ts)
const BIZ_SETUP: Record<string, number> = {
  clothing_store:20000, supermarket:100000, jewelry_store:450000, real_estate_agency:50000,
  construction_company:350000, bank:200000, holding_company:1500000, coffee_shop:12000,
  restaurant:80000, nightclub:350000, taxi_company:30000, logistics_company:250000,
  football_club:120000, basketball_club:400000, hockey_club:900000, it_company:60000,
  car_dealership:300000, gas_station:25000, oil_company:800000, stock_portfolio:40000, crypto_exchange:500000,
};

function calcNetWorth(uid: string) {
  const cash = getBalance(uid);
  const stocks = calcStockValue(uid);
  const properties = calcPropValue(uid);
  const businesses = calcBizValue(uid);
  const garage = calcGarageValue(uid);
  return { cash, stocks, properties, businesses, garage, total: cash + stocks + properties + businesses + garage };
}
function getRank(total: number): [number, string, string] {
  let rank = RANKS[0];
  for (const r of RANKS) if (total >= r[0]) rank = r;
  return rank;
}
function nextRank(total: number): [number, string] | null {
  for (const r of RANKS) if (r[0] > total) return [r[0], r[1]];
  return null;
}
function dailyBonus(uid: string): number {
  let bonus = 0;
  for (const e of getUserGarage(uid)) { const a = ASSETS[e.asset_key]; if (a?.perk_type === "daily_bonus") bonus += a.perk_value; }
  return DAILY_BASE + bonus;
}

function reqUser(body: any): { uid: string; username: string } | null {
  const uid = String(body?.user_id ?? "").trim();
  if (!uid || !/^\d+$/.test(uid)) return null;
  return { uid, username: body?.username ?? "User" };
}

// ── GET /empire.json?user_id=... ──
router.get("/empire.json", (req: Request, res: Response) => {
  const uid = String(req.query.user_id ?? "").trim();
  if (!uid || !/^\d+$/.test(uid)) { res.json({ ok: false, error: "Invalid user" }); return; }
  const nw = calcNetWorth(uid);
  const [, rankTitle, rankSub] = getRank(nw.total);
  const nr = nextRank(nw.total);
  const econ = loadEconomy()[uid] || {};
  const hasCrown = getUserGarage(uid).some(e => e.asset_key === "crown");
  let dailyReady = true; let dailyIn = 0;
  if (econ.daily_claimed_at) {
    const next = new Date(new Date(econ.daily_claimed_at).getTime() + 24 * 3600000);
    if (new Date() < next) { dailyReady = false; dailyIn = Math.max(0, hoursBetween(new Date(), next)); }
  }
  res.json({
    ok: true, net_worth: nw, rank: rankTitle, rank_sub: rankSub,
    next_rank: nr ? { threshold: nr[0], title: nr[1], needed: nr[0] - nw.total } : null,
    ranks: RANKS.map(r => ({ threshold: r[0], title: r[1] })),
    has_crown: hasCrown,
    daily: { ready: dailyReady, hours_left: Math.round(dailyIn * 100) / 100, amount: dailyBonus(uid), streak: econ.daily_streak ?? 0 },
    username: econ.username ?? ("User " + uid.slice(-4)),
  });
});

// ── POST /empire/daily ──
router.post("/empire/daily", (req, res) => {
  const u = reqUser(req.body);
  if (!u) { res.status(400).json({ ok: false, error: "Invalid session" }); return; }
  const econ = loadEconomy();
  const data = econ[u.uid] || { balance: 0 };
  const last = data.daily_claimed_at;
  if (last) {
    const next = new Date(new Date(last).getTime() + 24 * 3600000);
    if (new Date() < next) {
      const h = Math.floor(hoursBetween(new Date(), next));
      const m = Math.floor((hoursBetween(new Date(), next) - h) * 60);
      res.json({ ok: false, error: `Already claimed today! Come back in ${h}h ${m}m.` }); return;
    }
  }
  const bonus = dailyBonus(u.uid);
  let streak = data.daily_streak ?? 0;
  if (last) { streak = hoursBetween(new Date(last), new Date()) < 48 ? streak + 1 : 1; } else { streak = 1; }
  const streakBonus = Math.min(streak * 100, 2000);
  const total = bonus + streakBonus;
  data.balance = (data.balance ?? 0) + total;
  data.daily_claimed_at = new Date().toISOString();
  data.daily_streak = streak;
  data.username = u.username;
  econ[u.uid] = data;
  writeJson(ECONOMY_FILE, econ);
  res.json({ ok: true, base: bonus, streak_bonus: streakBonus, total, streak, balance: data.balance });
});

// ── GET /properties.json?user_id=... ──
router.get("/properties.json", (req: Request, res: Response) => {
  const uid = String(req.query.user_id ?? "").trim();
  if (!uid || !/^\d+$/.test(uid)) { res.json({ ok: true, catalogue: PROPERTIES, owned: [], balance: 0 }); return; }
  const owned = getUserProps(uid).map(e => {
    const p = PROPERTIES[e.type];
    if (!p) return null;
    const last = new Date(e.last_collected);
    const hoursLeft = Math.max(0, p.collect_hours - hoursBetween(last, new Date()));
    return { type: e.type, pending: propPending(e), collect_hours_left: Math.round(hoursLeft * 100) / 100, ready: hoursLeft <= 0, rate_per_hour: p.income_per_hour };
  }).filter(Boolean);
  res.json({ ok: true, catalogue: PROPERTIES, owned, balance: getBalance(uid) });
});

router.post("/prop/buy", (req, res) => {
  const u = reqUser(req.body); if (!u) { res.status(400).json({ ok: false, error: "Invalid session" }); return; }
  const key = String(req.body?.key ?? "").toLowerCase().trim(); const p = PROPERTIES[key];
  if (!p) { res.json({ ok: false, error: `Unknown property '${key}'.` }); return; }
  const bal = getBalance(u.uid);
  if (bal < p.price) { res.json({ ok: false, error: `Need ${p.price.toLocaleString()} \uD83D\uDC8E, you have ${bal.toLocaleString()} \uD83D\uDC8E.` }); return; }
  const list = getUserProps(u.uid);
  if (list.some(e => e.type === key)) { res.json({ ok: false, error: `You already own a ${p.name}.` }); return; }
  updateBalance(u.uid, -p.price); saveUsername(u.uid, u.username);
  const now = new Date().toISOString();
  list.push({ type: key, purchased_at: now, last_collected: now }); saveUserProps(u.uid, list);
  res.json({ ok: true, message: `\uD83C\uDFE0 ${p.name} purchased!`, balance: getBalance(u.uid) });
});

router.post("/prop/collect", (req, res) => {
  const u = reqUser(req.body); if (!u) { res.status(400).json({ ok: false, error: "Invalid session" }); return; }
  const list = getUserProps(u.uid);
  if (!list.length) { res.json({ ok: false, error: "You don't own any properties." }); return; }
  const perks = getPerks(u.uid); let total = 0; let any = false;
  for (const e of list) {
    const p = PROPERTIES[e.type]; if (!p) continue;
    const last = new Date(e.last_collected);
    if (p.collect_hours - hoursBetween(last, new Date()) > 0) continue;
    total += propPending(e); e.last_collected = new Date().toISOString(); any = true;
  }
  if (!any) { res.json({ ok: false, error: "None of your properties are ready yet." }); return; }
  let bonus = (perks.property_collect_bonus ?? 0) + (perks.all_collect_bonus ?? 0);
  total += bonus;
  saveUserProps(u.uid, list); updateBalance(u.uid, total); saveUsername(u.uid, u.username);
  res.json({ ok: true, total_earned: total, bonus, balance: getBalance(u.uid) });
});

router.post("/prop/sell", (req, res) => {
  const u = reqUser(req.body); if (!u) { res.status(400).json({ ok: false, error: "Invalid session" }); return; }
  const key = String(req.body?.key ?? "").toLowerCase().trim();
  const list = getUserProps(u.uid); const entry = list.find(e => e.type === key);
  if (!entry) { res.json({ ok: false, error: `You don't own a ${key}.` }); return; }
  const p = PROPERTIES[key]; const sell = Math.floor(p.price * 0.60); const pending = propPending(entry);
  list.splice(list.indexOf(entry), 1); saveUserProps(u.uid, list);
  updateBalance(u.uid, sell + pending); saveUsername(u.uid, u.username);
  res.json({ ok: true, message: `\uD83C\uDFDA\uFE0F ${p.name} sold for ${(sell + pending).toLocaleString()} \uD83D\uDC8E.`, balance: getBalance(u.uid) });
});

router.post("/prop/upgrade", (req, res) => {
  const u = reqUser(req.body); if (!u) { res.status(400).json({ ok: false, error: "Invalid session" }); return; }
  const key = String(req.body?.key ?? "").toLowerCase().trim();
  const list = getUserProps(u.uid); const entry = list.find(e => e.type === key);
  if (!entry) { res.json({ ok: false, error: `You don't own a ${key}.` }); return; }
  const p = PROPERTIES[key]; const nextKey = p.upgrade_to;
  if (!nextKey) { res.json({ ok: false, error: `${p.name} is already max tier.` }); return; }
  const np = PROPERTIES[nextKey]; const sell = Math.floor(p.price * 0.60); const pending = propPending(entry);
  const netCost = np.price - sell - pending; const bal = getBalance(u.uid);
  if (bal < netCost) { res.json({ ok: false, error: `Upgrade costs ${netCost.toLocaleString()} \uD83D\uDC8E net. You have ${bal.toLocaleString()} \uD83D\uDC8E.` }); return; }
  if (list.some(e => e.type === nextKey)) { res.json({ ok: false, error: `You already own a ${np.name}.` }); return; }
  list.splice(list.indexOf(entry), 1);
  const now = new Date().toISOString();
  list.push({ type: nextKey, purchased_at: now, last_collected: now }); saveUserProps(u.uid, list);
  updateBalance(u.uid, -netCost); saveUsername(u.uid, u.username);
  res.json({ ok: true, message: `\u2B06\uFE0F ${p.name} \u2192 ${np.name}`, balance: getBalance(u.uid) });
});

// ── GET /garage.json?user_id=... ──
router.get("/garage.json", (req: Request, res: Response) => {
  const uid = String(req.query.user_id ?? "").trim();
  if (!uid || !/^\d+$/.test(uid)) { res.json({ ok: true, catalogue: ASSETS, owned: [], balance: 0 }); return; }
  const owned = getUserGarage(uid).map(e => e.asset_key);
  res.json({ ok: true, catalogue: ASSETS, owned, balance: getBalance(uid) });
});

router.post("/asset/buy", (req, res) => {
  const u = reqUser(req.body); if (!u) { res.status(400).json({ ok: false, error: "Invalid session" }); return; }
  const key = String(req.body?.key ?? "").toLowerCase().trim(); const a = ASSETS[key];
  if (!a) { res.json({ ok: false, error: `Unknown asset '${key}'.` }); return; }
  const bal = getBalance(u.uid);
  if (bal < a.price) { res.json({ ok: false, error: `Need ${a.price.toLocaleString()} \uD83D\uDC8E, you have ${bal.toLocaleString()} \uD83D\uDC8E.` }); return; }
  const list = getUserGarage(u.uid);
  if (list.some(e => e.asset_key === key)) { res.json({ ok: false, error: `You already own a ${a.name}.` }); return; }
  updateBalance(u.uid, -a.price); saveUsername(u.uid, u.username);
  list.push({ asset_key: key, purchased_at: new Date().toISOString() }); saveUserGarage(u.uid, list);
  res.json({ ok: true, message: `${a.emoji} ${a.name} purchased!`, balance: getBalance(u.uid) });
});

router.post("/asset/sell", (req, res) => {
  const u = reqUser(req.body); if (!u) { res.status(400).json({ ok: false, error: "Invalid session" }); return; }
  const key = String(req.body?.key ?? "").toLowerCase().trim();
  const list = getUserGarage(u.uid); const entry = list.find(e => e.asset_key === key);
  if (!entry) { res.json({ ok: false, error: `You don't own a ${key}.` }); return; }
  const a = ASSETS[key]; const sell = Math.floor(a.price * a.resale);
  list.splice(list.indexOf(entry), 1); saveUserGarage(u.uid, list);
  updateBalance(u.uid, sell); saveUsername(u.uid, u.username);
  res.json({ ok: true, message: `\uD83D\uDCB8 ${a.name} sold for ${sell.toLocaleString()} \uD83D\uDC8E.`, balance: getBalance(u.uid) });
});

// ── GET /empire/leaders ──
router.get("/empire/leaders", (_req, res) => {
  const econ = loadEconomy();
  const rows = Object.keys(econ)
    .filter(uid => econ[uid]?.username)
    .map(uid => { const nw = calcNetWorth(uid); return { username: econ[uid].username, total: nw.total, rank: getRank(nw.total)[1] }; })
    .sort((a, b) => b.total - a.total).slice(0, 10);
  res.json({ ok: true, leaders: rows });
});

export default router;
