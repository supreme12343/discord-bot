import express, { type Request, type Response } from "express";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const router = express.Router();
const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

// Helper to safely read JSON from ROOT
function readJson(filename: string): any {
  const p = path.join(ROOT, filename);
  if (!fs.existsSync(p)) return null;
  try { return JSON.parse(fs.readFileSync(p, "utf8")); } catch { return null; }
}

// Helper to safely write JSON to ROOT
function writeJson(filename: string, data: any): void {
  const p = path.join(ROOT, filename);
  try { fs.writeFileSync(p, JSON.stringify(data, null, 2)); } catch {}
}

// ── Key split: 1-4 for generation, 5 for rarity ────────────────────────
const GEN_KEYS: string[] = [
  process.env.GEMINI_KEY_1,
  process.env.GEMINI_KEY_2,
  process.env.GEMINI_KEY_3,
  process.env.GEMINI_KEY_4,
].filter(Boolean) as string[];

const RARITY_KEY = (process.env.GEMINI_KEY_5 ?? "") as string;

let genKeyIdx = 0;
function nextGenKey(): string {
  const k = GEN_KEYS[genKeyIdx % GEN_KEYS.length];
  genKeyIdx = (genKeyIdx + 1) % GEN_KEYS.length;
  return k;
}

// ── Gemini helper ───────────────────────────────────────────────────────
const GEN_MODELS = ["gemini-3.1-flash-lite", "gemini-2.0-flash-lite", "gemini-2.0-flash"];
const RARITY_MODEL = "gemini-3.1-flash-lite";

async function callGemini(key: string, model: string, prompt: string): Promise<string> {
  const r = await fetch(
    `https://generativelanguage.googleapis.com/v1beta/models/${model}:generateContent?key=${key}`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        contents: [{ parts: [{ text: prompt }] }],
        generationConfig: { temperature: 1.0, maxOutputTokens: 120 },
      }),
    }
  );
  if (!r.ok) throw Object.assign(new Error(`http_${r.status}`), { status: r.status });
  const data = await r.json();
  return (data?.candidates?.[0]?.content?.parts?.[0]?.text ?? "").trim();
}

function parseJson(raw: string): Record<string, unknown> {
  const clean = raw.replace(/^```[a-z]*\n?/i, "").replace(/\n?```$/i, "").trim();
  return JSON.parse(clean);
}

// ── Combo cache ─────────────────────────────────────────────────────────
const COMBO_CACHE_FILE = path.join(ROOT, "craft_cache.json");
function loadComboCache(): Record<string, { result: string; emoji: string }> {
  if (!fs.existsSync(COMBO_CACHE_FILE)) return {};
  try { return JSON.parse(fs.readFileSync(COMBO_CACHE_FILE, "utf8")); } catch { return {}; }
}
const comboCache = loadComboCache();
function saveComboCache() {
  try { fs.writeFileSync(COMBO_CACHE_FILE, JSON.stringify(comboCache)); } catch {}
}

// ── Rarity cache ────────────────────────────────────────────────────────
const RARITY_CACHE_FILE = path.join(ROOT, "craft_rarity_cache.json");
type RarityEntry = { rarity: number; label: string; coins: number; description: string };
function loadRarityCache(): Record<string, RarityEntry> {
  if (!fs.existsSync(RARITY_CACHE_FILE)) return {};
  try { return JSON.parse(fs.readFileSync(RARITY_CACHE_FILE, "utf8")); } catch { return {}; }
}
const rarityCache = loadRarityCache();
function saveRarityCache() {
  try { fs.writeFileSync(RARITY_CACHE_FILE, JSON.stringify(rarityCache)); } catch {}
}

// ── Leaderboard ─────────────────────────────────────────────────────────
const LB_FILE = path.join(ROOT, "craft_leaderboard.json");
interface PlayerEntry {
  username: string;
  user_id?: string;
  totalCoins: number;
  totalElements: number;
  topRarity: number;
  bestFind: { name: string; emoji: string; rarity: number } | null;
  discoveries: Array<{ name: string; emoji: string; rarity: number; coins: number; ts: number }>;
}
function loadLB(): Record<string, PlayerEntry> {
  if (!fs.existsSync(LB_FILE)) return {};
  try { return JSON.parse(fs.readFileSync(LB_FILE, "utf8")); } catch { return {}; }
}
function saveLB(lb: Record<string, PlayerEntry>) {
  try { fs.writeFileSync(LB_FILE, JSON.stringify(lb)); } catch {}
}

const RESET_EPOCH_FILE = path.join(ROOT, "craft_reset_epoch.json");
function getResetEpoch(): number {
  if (!fs.existsSync(RESET_EPOCH_FILE)) return 0;
  try {
    const data = JSON.parse(fs.readFileSync(RESET_EPOCH_FILE, "utf8"));
    return Number(data?.reset_at) || 0;
  } catch {
    return 0;
  }
}

function ck(a: string, b: string) {
  return [a.toLowerCase().trim(), b.toLowerCase().trim()].sort().join("||");
}

// ── GST Quest Date Helper (UTC+4 — Rollover at 2:00 PM Oman Time) ──────────
function getGSTDateString(): string {
  const now = new Date();
  const gst = new Date(now.getTime() + 4 * 60 * 60 * 1000);
  if (gst.getUTCHours() < 14) {
    const prev = new Date(gst.getTime() - 24 * 60 * 60 * 1000);
    return prev.toISOString().split("T")[0];
  }
  return gst.toISOString().split("T")[0];
}

// ── Daily Quests Pools (6 Tiers) ─────────────────────────────────────────
const DAILY_QUEST_POOLS: Record<number, Array<{ name: string; emoji: string; reward: number }>> = {
  1: [
    { name: "Steam Engine", emoji: "🚂", reward: 500 },
    { name: "Geyser", emoji: "⛲", reward: 500 },
    { name: "Dust Storm", emoji: "🌪️", reward: 500 },
    { name: "Wildfire", emoji: "🔥", reward: 500 },
  ],
  2: [
    { name: "Hurricane", emoji: "🌀", reward: 2500 },
    { name: "Earthquake", emoji: "🫨", reward: 2500 },
    { name: "Inferno", emoji: "🌋", reward: 2500 },
    { name: "Biochar", emoji: "🌱", reward: 2500 },
  ],
  3: [
    { name: "Supernova", emoji: "💥", reward: 7500 },
    { name: "Arrakis", emoji: "🏜️", reward: 7500 },
    { name: "Terraformed Garden", emoji: "🌿", reward: 7500 },
    { name: "Glass Tornado", emoji: "🌪️", reward: 7500 },
  ],
  4: [
    { name: "Big Bang Singularity", emoji: "💥", reward: 20000 },
    { name: "Universal Expansion", emoji: "🌌", reward: 20000 },
    { name: "Diamond Cyclone Sanctuary", emoji: "💎", reward: 20000 },
    { name: "Cosmic Rebirth Singularity", emoji: "🌌", reward: 20000 },
  ],
  5: [
    { name: "Chronos Catalyst Engine", emoji: "⏳", reward: 50000 },
    { name: "Quantum Astral Lattice", "emoji": "✨", reward: 50000 },
    { name: "Celestial Phoenix Flame", emoji: "🪶", reward: 50000 },
    { name: "Void Horizon Nexus", emoji: "🕳️", reward: 50000 },
  ],
  6: [
    { name: "Omnipresent Infinite Light", emoji: "⭐", reward: 150000 },
    { name: "Multiverse Eternity Core", emoji: "🌀", reward: 150000 },
    { name: "Primordial Creator Crown", emoji: "👑", reward: 150000 },
    { name: "Cosmic Genesis Engine", emoji: "🪐", reward: 150000 },
  ],
};

function getDailyQuests() {
  const today = getGSTDateString();
  let hash = 0;
  for (let i = 0; i < today.length; i++) hash = (hash << 5) - hash + today.charCodeAt(i);

  const quests = [];
  for (let tier = 1; tier <= 6; tier++) {
    const pool = DAILY_QUEST_POOLS[tier];
    const idx = Math.abs(hash + tier * 31) % pool.length;
    quests.push({ ...pool[idx], tier });
  }
  return { today, quests };
}

// ── POST /craft/combine ─────────────────────────────────────────────────
router.post("/craft/combine", async (req: Request, res: Response) => {
  const elem1 = String(req.body?.element1 ?? "").trim();
  const elem2 = String(req.body?.element2 ?? "").trim();
  if (!elem1 || !elem2) { res.status(400).json({ ok: false, error: "Two elements required." }); return; }

  const key = ck(elem1, elem2);
  if (comboCache[key]) { res.json({ ok: true, ...comboCache[key], cached: true }); return; }
  if (!GEN_KEYS.length) { res.status(503).json({ ok: false, error: "No generation keys configured." }); return; }

  const prompt = `You are the combination engine for "PCM Inf CRAFT", a game like Infinite Craft by Neal.fun.

Respond ONLY with a valid JSON object — no markdown, no explanation:
{"result": "Name Here", "emoji": "🔥"}

Rules:
- "result": the new element, 1-4 words, Title Case
- "emoji": exactly ONE emoji representing the result
- Be creative — science, mythology, pop culture, food, emotions, politics all work
- If combining identical elements, amplify or escalate the concept
- Never refuse; always combine

Combine: "${elem1}" + "${elem2}"`;

  let lastErr = "unknown";
  for (const model of GEN_MODELS) {
    for (let i = 0; i < GEN_KEYS.length; i++) {
      const apiKey = nextGenKey();
      try {
        const raw = await callGemini(apiKey, model, prompt);
        const parsed = parseJson(raw);
        if (!parsed.result || !parsed.emoji) throw new Error("bad_shape");
        const entry = { result: String(parsed.result).slice(0, 60), emoji: String(parsed.emoji).trim().slice(0, 8) };
        comboCache[key] = entry;
        saveComboCache();
        res.json({ ok: true, ...entry, cached: false });
        return;
      } catch (e: any) {
        lastErr = e.message ?? "unknown";
        if ((e as any).status === 429) continue;
      }
    }
  }
  res.status(502).json({ ok: false, error: `Combination failed (${lastErr}). Try again!` });
});

// ── POST /craft/discover — rate rarity + award coins ────────────────────
router.post("/craft/discover", async (req: Request, res: Response) => {
  const username = String(req.body?.username ?? "").trim().slice(0, 40);
  const userId = String(req.body?.user_id ?? "").trim();
  const elementName = String(req.body?.elementName ?? "").trim();
  const emoji = String(req.body?.emoji ?? "❓").trim().slice(0, 8);
  if (!username || !elementName) { res.status(400).json({ ok: false, error: "username and elementName required." }); return; }

  const nameKey = elementName.toLowerCase();

  // Check rarity cache first (same element always same rarity)
  let rarityData: RarityEntry;
  if (rarityCache[nameKey]) {
    rarityData = rarityCache[nameKey];
  } else {
    // Use GEMINI_KEY_5 to assess rarity
    const rarityPrompt = `You are a rarity judge for "PCM Inf CRAFT", a creative element combination game.

Rate the rarity and difficulty of discovering this element. Consider how obscure, creative, or hard it would be to combine two things to create it.

Respond ONLY with valid JSON — no markdown:
{"rarity": 3, "label": "Rare", "coins": 75, "description": "short flavor text (max 8 words)"}

Rarity scale (be strict — most things are common or uncommon):
1 = Common (everyday objects, water, fire, basic nature): 5–15 coins
2 = Uncommon (tools, food, simple concepts): 20–45 coins
3 = Rare (complex inventions, places, historical things): 60–120 coins
4 = Epic (abstract ideas, powerful forces, creative leaps): 150–350 coins
5 = Legendary (extremely unique, philosophical, or mythical): 400–900 coins

Element: "${elementName}"`;

    try {
      if (!RARITY_KEY) throw new Error("no_key");
      const raw = await callGemini(RARITY_KEY, RARITY_MODEL, rarityPrompt);
      const parsed = parseJson(raw);
      rarityData = {
        rarity: Math.min(5, Math.max(1, Number(parsed.rarity) || 1)),
        label: String(parsed.label || "Common").slice(0, 20),
        coins: Math.min(900, Math.max(5, Number(parsed.coins) || 10)),
        description: String(parsed.description || "").slice(0, 60),
      };
    } catch {
      // Fallback: default to common
      rarityData = { rarity: 1, label: "Common", coins: 10, description: "A simple discovery." };
    }
    rarityCache[nameKey] = rarityData;
    saveRarityCache();
  }

  // Update leaderboard
  const lb = loadLB();
  if (!lb[username]) {
    lb[username] = { username, user_id: userId, totalCoins: 0, totalElements: 0, topRarity: 0, bestFind: null, discoveries: [] };
  }
  const player = lb[username];
  if (userId) player.user_id = userId;

  // Avoid double-counting the same element for the same player
  const alreadyCounted = player.discoveries.some(d => d.name.toLowerCase() === nameKey);
  if (!alreadyCounted) {
    player.discoveries.push({ name: elementName, emoji, rarity: rarityData.rarity, coins: rarityData.coins, ts: Date.now() });
    player.totalCoins += rarityData.coins;
    player.totalElements += 1;
    if (rarityData.rarity > player.topRarity) {
      player.topRarity = rarityData.rarity;
      player.bestFind = { name: elementName, emoji, rarity: rarityData.rarity };
    }
    saveLB(lb);

    // Update main user balance in economy.json
    if (userId) {
      const econ = readJson("economy.json") || {};
      if (!econ[userId]) {
        econ[userId] = { balance: 0, last_daily: null, current_job: null, career_shifts: 0, last_work: null };
      }
      econ[userId].balance = (econ[userId].balance || 0) + rarityData.coins;
      writeJson("economy.json", econ);
    }
  }

  res.json({ ok: true, ...rarityData, alreadyCounted });
});

// ── GET /craft/leaderboard ──────────────────────────────────────────────
router.get("/craft/leaderboard", (_req: Request, res: Response) => {
  const lb = loadLB();
  const sorted = Object.values(lb)
    .sort((a, b) => b.totalCoins - a.totalCoins || b.totalElements - a.totalElements)
    .slice(0, 20)
    .map((p, i) => ({ rank: i + 1, username: p.username, totalCoins: p.totalCoins, totalElements: p.totalElements, topRarity: p.topRarity, bestFind: p.bestFind }));
  res.json({ ok: true, leaderboard: sorted });
});

// ── GET /craft/quests ───────────────────────────────────────────────────
router.get("/craft/quests", (req: Request, res: Response) => {
  const userId = String(req.query.user_id || "").trim();
  const { today, quests } = getDailyQuests();

  const qData = readJson("craft_quests.json") || {};
  const userClaims: number[] = qData[today]?.[userId] || [];

  const resultQuests = quests.map((q, idx) => ({
    ...q,
    index: idx,
    claimed: userClaims.includes(idx),
  }));

  res.json({ ok: true, date: today, quests: resultQuests });
});

// ── POST /craft/claim_quest ─────────────────────────────────────────────
router.post("/craft/claim_quest", (req: Request, res: Response) => {
  const userId = String(req.body?.user_id || "").trim();
  const qIdx = Number(req.body?.quest_index);

  if (!userId || isNaN(qIdx) || qIdx < 0 || qIdx > 5) {
    res.status(400).json({ ok: false, error: "Invalid request" });
    return;
  }

  const { today, quests } = getDailyQuests();
  const quest = quests[qIdx];
  if (!quest) {
    res.status(400).json({ ok: false, error: "Invalid quest" });
    return;
  }

  const qData = readJson("craft_quests.json") || {};
  if (!qData[today]) qData[today] = {};
  if (!qData[today][userId]) qData[today][userId] = [];

  if (qData[today][userId].includes(qIdx)) {
    res.status(400).json({ ok: false, error: "Quest reward already claimed today!" });
    return;
  }

  const rarityCache = loadRarityCache();
  const targetName = quest.name.toLowerCase();
  const targetDiscovered = Object.keys(rarityCache).some(k => k.toLowerCase() === targetName);
  if (!targetDiscovered) {
    res.status(400).json({ ok: false, error: `'${quest.name}' hasn't been discovered yet! Try crafting it first.` });
    return;
  }

  // Update economy balance
  const econ = readJson("economy.json") || {};
  if (!econ[userId]) {
    econ[userId] = { balance: 0, last_daily: null, current_job: null, career_shifts: 0, last_work: null };
  }
  econ[userId].balance = (econ[userId].balance || 0) + quest.reward;
  writeJson("economy.json", econ);

  qData[today][userId].push(qIdx);
  writeJson("craft_quests.json", qData);

  res.json({ ok: true, reward: quest.reward, target: quest.name });
});

// ── GET /craft/stats ────────────────────────────────────────────────────
router.get("/craft/stats", (req: Request, res: Response) => {
  const userId = String(req.query.user_id || "").trim();
  const username = String(req.query.username || "").trim();
  const lb = loadLB();
  const entry = lb[username] || Object.values(lb).find((v: any) => String(v.user_id) === userId);

  if (!entry) {
    res.json({ ok: true, stats: null });
    return;
  }

  res.json({
    ok: true,
    stats: {
      username: entry.username || username,
      totalCoins: entry.totalCoins || 0,
      totalElements: entry.totalElements || 0,
      topRarity: entry.topRarity || 0,
      bestFind: entry.bestFind || null,
      discoveries: (entry.discoveries || []).slice(-10),
    },
  });
});

// ── GET /craft/user_state — Authoritative server state of unlocked elements
router.get("/craft/user_state", (req: Request, res: Response) => {
  const userId = String(req.query.user_id || "").trim();
  const username = String(req.query.username || "").trim();
  const lb = loadLB();
  const entry = (username && lb[username]) || (userId && Object.values(lb).find((v: any) => String(v.user_id) === userId));
  const resetEpoch = getResetEpoch();

  if (!entry) {
    res.json({
      ok: true,
      exists: false,
      reset_epoch: resetEpoch,
      totalCoins: 0,
      totalElements: 0,
      discoveries: [],
    });
    return;
  }

  res.json({
    ok: true,
    exists: true,
    reset_epoch: resetEpoch,
    totalCoins: entry.totalCoins || 0,
    totalElements: entry.totalElements || 0,
    topRarity: entry.topRarity || 0,
    bestFind: entry.bestFind || null,
    discoveries: (entry.discoveries || []).map(d => ({
      name: d.name,
      emoji: d.emoji || "✨",
      rarity: d.rarity || 1,
    })),
  });
});

// ── GET /craft/activity ─────────────────────────────────────────────────
router.get("/craft/activity", (_req: Request, res: Response) => {
  const lb = loadLB();
  const events: Array<{ username: string; name: string; emoji: string; rarity: number; coins: number; ts: number }> = [];

  for (const udata of Object.values(lb)) {
    for (const d of (udata.discoveries || [])) {
      if (d.rarity >= 3) {
        events.push({
          username: udata.username || "?",
          name: d.name,
          emoji: d.emoji || "✨",
          rarity: d.rarity,
          coins: d.coins || 0,
          ts: d.ts || 0,
        });
      }
    }
  }

  events.sort((a, b) => b.ts - a.ts);
  res.json({ ok: true, activity: events.slice(0, 15) });
});

// ── GET /craft/bonus ────────────────────────────────────────────────────
router.get("/craft/bonus", (_req: Request, res: Response) => {
  const today = getGSTDateString();
  const comboCache = loadComboCache();
  const keys = Object.keys(comboCache);
  if (!keys.length) {
    res.json({ ok: true, date: today, elementA: null, elementB: null, multiplier: 3 });
    return;
  }

  let hash = 0;
  const str = today + "bonus";
  for (let i = 0; i < str.length; i++) hash = (hash << 5) - hash + str.charCodeAt(i);
  const idx = Math.abs(hash) % keys.length;
  const chosenKey = keys[idx];
  const parts = chosenKey.split("||");
  const a = parts[0] ? parts[0].charAt(0).toUpperCase() + parts[0].slice(1) : null;
  const b = parts[1] ? parts[1].charAt(0).toUpperCase() + parts[1].slice(1) : null;

  res.json({ ok: true, date: today, elementA: a, elementB: b, multiplier: 3 });
});

export default router;
