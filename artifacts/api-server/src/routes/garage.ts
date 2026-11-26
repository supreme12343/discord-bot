import { Router, type Request, type Response } from "express";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { requireAdmin } from "../lib/session.js";

// Garage API — mirrors cogs/garage.py logic so the web dashboard
// (garage.html) can read state and perform buy/sell/admin actions.
// Reads/writes the same JSON files the Discord bot uses.

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

const GARAGE_FILE = "garage.json";
const ECONOMY_FILE = "economy.json";
const CUSTOM_FILE = "garage_custom.json";
const SUPERUSER_ID = "823861966664892417";

const router = Router();

type AssetDef = {
  name: string;
  emoji: string;
  category: string;
  tier: number;
  desc: string;
  price: number;
  resale: number;
  perk: string;
  perk_type: string | null;
  perk_value: number;
  image_url?: string;
};

// ── BUILT-IN CATALOGUE (kept in sync with cogs/garage.py ASSETS) ──
const ASSETS: Record<string, AssetDef> = {
  // ── CARS ──
  beater: {
    name: "2003 Civic (Beater)",
    emoji: "\uD83D\uDE97",
    category: "Cars",
    tier: 1,
    desc: "Gets you there. Barely.",
    price: 8000,
    resale: 0.5,
    perk: "No perk. It's a beater.",
    perk_type: null,
    perk_value: 0,
  },
  sedan: {
    name: "Luxury Sedan",
    emoji: "\uD83D\uDE98",
    category: "Cars",
    tier: 1,
    desc: "Quiet, comfy, respectable money.",
    price: 45000,
    resale: 0.55,
    perk: "+300 \uD83D\uDC8E on every /collectrent.",
    perk_type: "property_collect_bonus",
    perk_value: 300,
  },
  suv: {
    name: "Blacked-Out SUV",
    emoji: "\uD83D\uDE99",
    category: "Cars",
    tier: 2,
    desc: "Bodyguard not included.",
    price: 90000,
    resale: 0.58,
    perk: "-1h on all business collect cooldowns.",
    perk_type: "biz_cooldown_reduction",
    perk_value: 1,
  },
  sports_car: {
    name: "Sports Car",
    emoji: "\uD83C\uDFCE\uFE0F",
    category: "Cars",
    tier: 2,
    desc: "Goes fast. Makes the neighbours stare.",
    price: 75000,
    resale: 0.6,
    perk: "-1h on all business collect cooldowns.",
    perk_type: "biz_cooldown_reduction",
    perk_value: 1,
  },
  muscle_car: {
    name: "American Muscle",
    emoji: "\uD83D\uDE97",
    category: "Cars",
    tier: 2,
    desc: "Loud. Thirsty. Glorious.",
    price: 130000,
    resale: 0.6,
    perk: "+1000 \uD83D\uDC8E on every /collectbiz.",
    perk_type: "biz_collect_bonus",
    perk_value: 1000,
  },
  classic_car: {
    name: "Vintage Classic",
    emoji: "\uD83D\uDE96",
    category: "Cars",
    tier: 3,
    desc: "Appreciating asset. Garage queen.",
    price: 600000,
    resale: 0.8,
    perk: "+8% income on all properties.",
    perk_type: "property_income_mult",
    perk_value: 0.08,
  },
  supercar: {
    name: "Supercar",
    emoji: "\uD83D\uDE80",
    category: "Cars",
    tier: 3,
    desc: "Lambo but we're not allowed to say that for legal reasons.",
    price: 400000,
    resale: 0.65,
    perk: "-2h on all business collect cooldowns + +5% property income.",
    perk_type: "biz_cooldown_reduction_2",
    perk_value: 2,
  },
  hypercar: {
    name: "Hypercar",
    emoji: "\uD83C\uDFCE\uFE0F",
    category: "Cars",
    tier: 4,
    desc: "1500 horsepower of pure flex.",
    price: 2500000,
    resale: 0.7,
    perk: "+15% income on all businesses + properties.",
    perk_type: "all_income_mult",
    perk_value: 0.15,
  },
  f1_car: {
    name: "F1 Race Car",
    emoji: "\uD83C\uDFC1",
    category: "Cars",
    tier: 5,
    desc: "Street illegal. Track god.",
    price: 8000000,
    resale: 0.6,
    perk: "+20% all income + 25,000 \uD83D\uDC8E every collection.",
    perk_type: "godmode",
    perk_value: 0.2,
  },

  // ── BIKES ──
  dirt_bike: {
    name: "Dirt Bike",
    emoji: "\uD83C\uDFCD\uFE0F",
    category: "Bikes",
    tier: 1,
    desc: "Mud, jumps, broken bones.",
    price: 9000,
    resale: 0.5,
    perk: "+150 \uD83D\uDC8E on every /collectrent.",
    perk_type: "property_collect_bonus",
    perk_value: 150,
  },
  motorcycle: {
    name: "Street Motorcycle",
    emoji: "\uD83C\uDFCD\uFE0F",
    category: "Bikes",
    tier: 1,
    desc: "Wind in your hair. Death wish optional.",
    price: 15000,
    resale: 0.55,
    perk: "+200 \uD83D\uDC8E bonus on every /collectrent.",
    perk_type: "property_collect_bonus",
    perk_value: 200,
  },
  cruiser: {
    name: "Touring Cruiser",
    emoji: "\uD83D\uDEF5",
    category: "Bikes",
    tier: 2,
    desc: "Long rides, big chrome.",
    price: 38000,
    resale: 0.58,
    perk: "+450 \uD83D\uDC8E bonus on every /collectrent.",
    perk_type: "property_collect_bonus",
    perk_value: 450,
  },
  superbike: {
    name: "Superbike",
    emoji: "\uD83D\uDCA8",
    category: "Bikes",
    tier: 2,
    desc: "Street illegal. Server legal.",
    price: 60000,
    resale: 0.6,
    perk: "+750 \uD83D\uDC8E bonus on every /collectrent.",
    perk_type: "property_collect_bonus",
    perk_value: 750,
  },
  hyperbike: {
    name: "Hyperbike",
    emoji: "\u26A1",
    category: "Bikes",
    tier: 3,
    desc: "300mph of poor decisions.",
    price: 220000,
    resale: 0.62,
    perk: "+2,000 \uD83D\uDC8E bonus on every /collectrent.",
    perk_type: "property_collect_bonus",
    perk_value: 2000,
  },

  // ── WATER ──
  jetski: {
    name: "Jet Ski",
    emoji: "\uD83C\uDF0A",
    category: "Water",
    tier: 1,
    desc: "Weekend chaos machine.",
    price: 30000,
    resale: 0.5,
    perk: "+250 \uD83D\uDC8E bonus on every /collectbiz.",
    perk_type: "biz_collect_bonus",
    perk_value: 250,
  },
  speedboat: {
    name: "Speedboat",
    emoji: "\u26F5",
    category: "Water",
    tier: 1,
    desc: "Weekend vibes. Lake ready.",
    price: 50000,
    resale: 0.55,
    perk: "+500 \uD83D\uDC8E bonus on every /collectbiz.",
    perk_type: "biz_collect_bonus",
    perk_value: 500,
  },
  sailboat: {
    name: "Sailing Yacht",
    emoji: "\u26F5",
    category: "Water",
    tier: 2,
    desc: "Old money energy.",
    price: 180000,
    resale: 0.6,
    perk: "+1,800 \uD83D\uDC8E bonus on every /collectbiz.",
    perk_type: "biz_collect_bonus",
    perk_value: 1800,
  },
  yacht: {
    name: "Luxury Yacht",
    emoji: "\uD83D\uDEE5\uFE0F",
    category: "Water",
    tier: 2,
    desc: "Floating penthouse. Dock parties included.",
    price: 500000,
    resale: 0.65,
    perk: "+5,000 \uD83D\uDC8E bonus on every /collectbiz + access to exclusive stocks.",
    perk_type: "biz_collect_bonus",
    perk_value: 5000,
  },
  superyacht: {
    name: "Superyacht",
    emoji: "\uD83D\uDEA2",
    category: "Water",
    tier: 3,
    desc: "It's not a yacht. It's a city that floats.",
    price: 3000000,
    resale: 0.7,
    perk: "+20,000 \uD83D\uDC8E bonus on every collection (property + biz).",
    perk_type: "all_collect_bonus",
    perk_value: 20000,
  },
  mega_yacht: {
    name: "Mega Yacht",
    emoji: "\uD83D\uDEF3\uFE0F",
    category: "Water",
    tier: 4,
    desc: "Helipad. Submarine. Two pools.",
    price: 12000000,
    resale: 0.72,
    perk: "+60,000 \uD83D\uDC8E bonus on every collection.",
    perk_type: "all_collect_bonus",
    perk_value: 60000,
  },

  // ── AIR ──
  drone: {
    name: "Camera Drone",
    emoji: "\uD83D\uDEF8",
    category: "Air",
    tier: 1,
    desc: "Surveillance and sick edits.",
    price: 20000,
    resale: 0.45,
    perk: "+3% income on all properties.",
    perk_type: "property_income_mult",
    perk_value: 0.03,
  },
  glider: {
    name: "Glider",
    emoji: "\uD83E\uDE82",
    category: "Air",
    tier: 1,
    desc: "Silent. Graceful. Cheap thrills.",
    price: 80000,
    resale: 0.5,
    perk: "+5% income on all properties.",
    perk_type: "property_income_mult",
    perk_value: 0.05,
  },
  helicopter: {
    name: "Helicopter",
    emoji: "\uD83D\uDE81",
    category: "Air",
    tier: 2,
    desc: "Skip traffic. Impress everyone.",
    price: 250000,
    resale: 0.6,
    perk: "+10% income on all properties.",
    perk_type: "property_income_mult",
    perk_value: 0.1,
  },
  biplane: {
    name: "Vintage Biplane",
    emoji: "\uD83D\uDEE9\uFE0F",
    category: "Air",
    tier: 2,
    desc: "Barnstormer chic.",
    price: 450000,
    resale: 0.62,
    perk: "+12% income on all properties.",
    perk_type: "property_income_mult",
    perk_value: 0.12,
  },
  private_jet: {
    name: "Private Jet",
    emoji: "\u2708\uFE0F",
    category: "Air",
    tier: 3,
    desc: "No TSA. No delays. Just vibes.",
    price: 1500000,
    resale: 0.65,
    perk: "+15% income on all businesses + properties.",
    perk_type: "all_income_mult",
    perk_value: 0.15,
  },
  airliner: {
    name: "Private Airliner",
    emoji: "\uD83D\uDEEB",
    category: "Air",
    tier: 4,
    desc: "A 747 that's all yours. Why not.",
    price: 6000000,
    resale: 0.66,
    perk: "+20% income on all businesses + properties.",
    perk_type: "all_income_mult",
    perk_value: 0.2,
  },
  space_rocket: {
    name: "Space Rocket",
    emoji: "\uD83D\uDEF8",
    category: "Air",
    tier: 5,
    desc: "You've officially lost the plot. Respect.",
    price: 10000000,
    resale: 0.5,
    perk: "+25% all income + +50,000 \uD83D\uDC8E bonus every collection.",
    perk_type: "godmode",
    perk_value: 0.25,
  },

  // ── FLEX ──
  silver_ring: {
    name: "Silver Ring",
    emoji: "\uD83D\uDC8D",
    category: "Flex",
    tier: 1,
    desc: "Starter drip.",
    price: 3000,
    resale: 0.4,
    perk: "Cosmetic only.",
    perk_type: "cosmetic",
    perk_value: 0,
  },
  gold_chain: {
    name: "Gold Chain",
    emoji: "\uD83D\uDCFF",
    category: "Flex",
    tier: 1,
    desc: "Heavy. Tacky. Required.",
    price: 5000,
    resale: 0.4,
    perk: "+100 \uD83D\uDC8E on every balance check. Purely cosmetic really.",
    perk_type: "cosmetic",
    perk_value: 0,
  },
  ruby_pendant: {
    name: "Ruby Pendant",
    emoji: "\u2764\uFE0F",
    category: "Flex",
    tier: 2,
    desc: "Blood-red flex.",
    price: 90000,
    resale: 0.5,
    perk: "+1,000 \uD83D\uDC8E daily passive drop.",
    perk_type: "daily_bonus",
    perk_value: 1000,
  },
  diamond_watch: {
    name: "Diamond Watch",
    emoji: "\u231A",
    category: "Flex",
    tier: 2,
    desc: "You know what time it is. Rich o'clock.",
    price: 150000,
    resale: 0.55,
    perk: "+2,000 \uD83D\uDC8E daily passive drop (auto-credited every 24h).",
    perk_type: "daily_bonus",
    perk_value: 2000,
  },
  platinum_chain: {
    name: "Platinum Iced Chain",
    emoji: "\uD83D\uDD17",
    category: "Flex",
    tier: 3,
    desc: "Fully flooded. Blinding.",
    price: 1200000,
    resale: 0.55,
    perk: "+5,000 \uD83D\uDC8E daily passive drop.",
    perk_type: "daily_bonus",
    perk_value: 5000,
  },
  crown: {
    name: "Solid Gold Crown",
    emoji: "\uD83D\uDC51",
    category: "Flex",
    tier: 4,
    desc: "There is no tier above this. You win.",
    price: 5000000,
    resale: 0.5,
    perk: "+10,000 \uD83D\uDC8E daily drop + shown as Crown holder on /empire.",
    perk_type: "daily_bonus",
    perk_value: 10000,
  },
};

type Entry = { asset_key: string; purchased_at: string };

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

function loadCustom(): Record<string, AssetDef> {
  return readJson(CUSTOM_FILE) || {};
}
function getCatalogue(): Record<string, AssetDef> {
  return { ...ASSETS, ...loadCustom() };
}
function loadGarage(): Record<string, Entry[]> {
  return readJson(GARAGE_FILE) || {};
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
function getUserGarage(uid: string): Entry[] {
  return loadGarage()[uid] || [];
}
function saveUserGarage(uid: string, list: Entry[]) {
  const data = loadGarage();
  data[uid] = list;
  writeJson(GARAGE_FILE, data);
}

function getUserPerks(uid: string): Record<string, number> {
  const cat = getCatalogue();
  const perks: Record<string, number> = {};
  for (const e of getUserGarage(uid)) {
    const a = cat[e.asset_key];
    if (!a || !a.perk_type) continue;
    if (!(a.perk_type in perks) || a.perk_value > perks[a.perk_type])
      perks[a.perk_type] = a.perk_value;
  }
  return perks;
}

function webGetState(uid: string) {
  const cat = getCatalogue();
  const list = getUserGarage(uid);
  const owned = list
    .filter((e) => cat[e.asset_key])
    .map((e) => ({
      key: e.asset_key,
      resale_value: Math.floor(
        cat[e.asset_key].price * (cat[e.asset_key].resale ?? 0.5),
      ),
      purchased_at: e.purchased_at,
    }));
  return {
    catalogue: cat,
    owned,
    owned_keys: list.map((e) => e.asset_key),
    balance: getBalance(uid),
    perks: getUserPerks(uid),
  };
}

function garageUser(body: any): { uid: string; username: string } | null {
  const uid = String(body?.user_id ?? "").trim();
  const username = body?.username ?? "User";
  if (!uid || !/^\d+$/.test(uid)) return null;
  return { uid, username };
}
function isAdmin(body: any): boolean {
  return String(body?.user_id ?? "").trim() === SUPERUSER_ID;
}

// ── GET state: /garage.json?user_id=... ──
router.get("/garage.json", (req: Request, res: Response) => {
  const uid = String(req.query.user_id ?? "").trim();
  if (uid && /^\d+$/.test(uid)) {
    res.json({ ok: true, ...webGetState(uid) });
    return;
  }
  res.json({
    ok: true,
    catalogue: getCatalogue(),
    owned: [],
    owned_keys: [],
    balance: 0,
    perks: {},
  });
});

// ── POST /garage/buy ──
router.post("/garage/buy", (req, res) => {
  const u = garageUser(req.body);
  if (!u) {
    res.status(400).json({ ok: false, error: "Invalid session" });
    return;
  }
  const key = String(req.body?.key ?? "")
    .toLowerCase()
    .trim();
  const a = getCatalogue()[key];
  if (!a) {
    res.json({ ok: false, error: "Unknown asset." });
    return;
  }
  const bal = getBalance(u.uid);
  if (bal < a.price) {
    res.json({
      ok: false,
      error: `Need ${a.price.toLocaleString()} \uD83D\uDC8E, you have ${bal.toLocaleString()} \uD83D\uDC8E.`,
    });
    return;
  }
  const list = getUserGarage(u.uid);
  if (list.some((e) => e.asset_key === key)) {
    res.json({ ok: false, error: `You already own a ${a.name}.` });
    return;
  }
  updateBalance(u.uid, -a.price);
  saveUsername(u.uid, u.username);
  list.push({ asset_key: key, purchased_at: new Date().toISOString() });
  saveUserGarage(u.uid, list);
  res.json({
    ok: true,
    name: a.name,
    price: a.price,
    perk: a.perk,
    balance: getBalance(u.uid),
  });
});

// ── POST /garage/sell ──
router.post("/garage/sell", (req, res) => {
  const u = garageUser(req.body);
  if (!u) {
    res.status(400).json({ ok: false, error: "Invalid session" });
    return;
  }
  const key = String(req.body?.key ?? "")
    .toLowerCase()
    .trim();
  const a = getCatalogue()[key];
  if (!a) {
    res.json({ ok: false, error: "Unknown asset." });
    return;
  }
  const list = getUserGarage(u.uid);
  const entry = list.find((e) => e.asset_key === key);
  if (!entry) {
    res.json({ ok: false, error: `You don't own a ${a.name}.` });
    return;
  }
  const sellVal = Math.floor(a.price * (a.resale ?? 0.5));
  list.splice(list.indexOf(entry), 1);
  saveUserGarage(u.uid, list);
  updateBalance(u.uid, sellVal);
  saveUsername(u.uid, u.username);
  res.json({
    ok: true,
    name: a.name,
    received: sellVal,
    balance: getBalance(u.uid),
  });
});

// ── POST /garage/admin/save ── (create or edit a custom asset)
router.post("/garage/admin/save", requireAdmin, (req, res) => {
  const a = req.body?.asset || {};
  const key = String(a.key ?? "")
    .toLowerCase()
    .trim()
    .replace(/\s+/g, "_");
  if (!key) {
    res.json({ ok: false, error: "Asset key is required." });
    return;
  }
  const price = parseInt(a.price);
  if (!price || price <= 0) {
    res.json({ ok: false, error: "Price must be a positive number." });
    return;
  }
  const resale = Math.max(0, Math.min(1, parseFloat(a.resale) || 0.5));
  const record: AssetDef = {
    name: String(a.name || key),
    emoji: String(a.emoji || "\uD83D\uDE97"),
    category: String(a.category || "Cars"),
    tier: parseInt(a.tier) || 1,
    desc: String(a.desc || ""),
    price,
    resale,
    perk: String(a.perk || "No perk."),
    perk_type: a.perk_type ? String(a.perk_type) : null,
    perk_value: parseFloat(a.perk_value) || 0,
    image_url: String(a.image_url || ""),
  };
  const custom = loadCustom();
  custom[key] = record;
  writeJson(CUSTOM_FILE, custom);
  res.json({
    ok: true,
    key,
    asset: record,
    message: `${record.emoji} ${record.name} saved.`,
  });
});

// ── POST /garage/admin/delete ──
router.post("/garage/admin/delete", requireAdmin, (req, res) => {
  const key = String(req.body?.key ?? "")
    .toLowerCase()
    .trim();
  const custom = loadCustom();
  if (custom[key]) {
    delete custom[key];
    writeJson(CUSTOM_FILE, custom);
    res.json({ ok: true, key, message: `${key} deleted.` });
    return;
  }
  if (ASSETS[key]) {
    res.json({
      ok: false,
      error: "Built-in assets cannot be deleted (only custom ones).",
    });
    return;
  }
  res.json({ ok: false, error: "Unknown asset." });
});

export default router;
