import { Router, type Request, type Response } from "express";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { requireSession } from "../lib/session.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

const router = Router();
const SPACEGAME_FILE = path.join(ROOT, "spacegame.json");
const CONVERSION_RATE = 20; // 20 MB = 1 PCM coin

function readSpaceGame(): Record<string, unknown> {
  if (!fs.existsSync(SPACEGAME_FILE)) return {};
  try { return JSON.parse(fs.readFileSync(SPACEGAME_FILE, "utf8")); } catch { return {}; }
}

function writeSpaceGame(data: Record<string, unknown>) {
  fs.writeFileSync(SPACEGAME_FILE, JSON.stringify(data, null, 2));
}

function userKey(userId: string): string {
  return `user:${userId}`;
}

// ── GET /api/spacegame/save ───────────────────────────────────────────────────
router.get("/spacegame/save", requireSession, (_req: Request, res: Response) => {
  const uid = String((_req.query as any).user_id ?? "").trim();
  if (!uid) { res.status(400).json({ ok: false, error: "Missing user_id" }); return; }

  const allData = readSpaceGame();
  const entry = allData[userKey(uid)];
  const save = entry && typeof entry === "object" ? (entry as any).save : null;
  res.json({ ok: true, data: save });
});

// ── POST /api/spacegame/save ──────────────────────────────────────────────────
router.post("/spacegame/save", requireSession, (req: Request, res: Response) => {
  const uid = String((req.body as any)?.user_id ?? "").trim();
  const saveData = (req.body as any)?.save;
  if (!uid || saveData == null) {
    res.status(400).json({ ok: false, error: "Missing user_id or save" }); return;
  }

  const allData = readSpaceGame();
  allData[userKey(uid)] = {
    save: saveData,
    updated_at: new Date().toISOString(),
  };
  writeSpaceGame(allData);
  res.json({ ok: true });
});

// ── POST /api/spacegame/reset ─────────────────────────────────────────────────
router.post("/spacegame/reset", requireSession, (req: Request, res: Response) => {
  const uid = String((req.body as any)?.user_id ?? "").trim();
  if (!uid) { res.status(400).json({ ok: false, error: "Missing user_id" }); return; }

  const allData = readSpaceGame();
  delete allData[userKey(uid)];
  writeSpaceGame(allData);
  res.json({ ok: true });
});

// ── GET /api/spacegame/highscore ──────────────────────────────────────────────
router.get("/spacegame/highscore", requireSession, (_req: Request, res: Response) => {
  const uid = String((_req.query as any).user_id ?? "").trim();
  if (!uid) { res.status(400).json({ ok: false, error: "Missing user_id" }); return; }

  const allData = readSpaceGame();
  const entry = allData[userKey(uid)];
  const hs = entry && typeof entry === "object" ? ((entry as any).highscore ?? 0) : 0;
  res.json({ ok: true, data: hs });
});

// ── POST /api/spacegame/highscore ─────────────────────────────────────────────
router.post("/spacegame/highscore", requireSession, (req: Request, res: Response) => {
  const uid = String((req.body as any)?.user_id ?? "").trim();
  let value = parseInt((req.body as any)?.value, 10);
  if (!uid || Number.isNaN(value)) value = 0;

  const allData = readSpaceGame();
  const key = userKey(uid);
  const entry = allData[key] && typeof allData[key] === "object" ? allData[key] as any : {};
  if (value > (entry.highscore ?? 0)) {
    allData[key] = { ...entry, highscore: value, updated_at: new Date().toISOString() };
    writeSpaceGame(allData);
  }
  res.json({ ok: true });
});

// ── POST /api/spacegame/convert - Convert MB to PCM coins or vice versa ───────
router.post("/spacegame/convert", requireSession, (req: Request, res: Response) => {
  const uid = String((req.body as any)?.user_id ?? "").trim();
  const direction = String((req.body as any)?.direction ?? "").trim();
  const amount = parseInt((req.body as any)?.amount, 10);

  if (!uid || !direction || Number.isNaN(amount) || amount <= 0) {
    res.status(400).json({ ok: false, error: "Invalid request" }); return;
  }
  if (!["mb_to_coin", "coin_to_mb"].includes(direction)) {
    res.status(400).json({ ok: false, error: "Invalid direction" }); return;
  }

  const allData = readSpaceGame();
  const key = userKey(uid);
  const entry = allData[key] && typeof allData[key] === "object" ? allData[key] as any : {};
  const save = (entry as any).save || {};

  const credits = save.credits ?? 0;
  const pcmCoins = save.pcmCoins ?? 0;
  let newCredits = credits;
  let newCoins = pcmCoins;
  let converted = 0;

  if (direction === "mb_to_coin") {
    const coinsToAdd = Math.floor(amount / CONVERSION_RATE);
    if (coinsToAdd <= 0) { res.status(400).json({ ok: false, error: `Need at least ${CONVERSION_RATE} MB` }); return; }
    if (credits < amount) { res.status(400).json({ ok: false, error: "Not enough MB" }); return; }
    newCredits = credits - amount;
    newCoins = pcmCoins + coinsToAdd;
    converted = coinsToAdd;
  } else {
    if (pcmCoins < amount) { res.status(400).json({ ok: false, error: "Not enough PCM coins" }); return; }
    newCredits = credits + amount * CONVERSION_RATE;
    newCoins = pcmCoins - amount;
    converted = amount;
  }

  allData[key] = {
    ...(entry as any),
    save: { ...save, credits: newCredits, pcmCoins: newCoins },
    updated_at: new Date().toISOString()
  };
  writeSpaceGame(allData);

  res.json({
    ok: true,
    save: { credits: newCredits, pcmCoins: newCoins },
    converted,
    rate: CONVERSION_RATE
  });
});

// ── GET /api/spacegame/leaderboard - Top players by lifetime recovered ─────────
router.get("/spacegame/leaderboard", (req: Request, res: Response) => {
  const limit = Math.min(parseInt((req.query as any)?.limit as string) || 10, 50);
  const allData = readSpaceGame();
  const rows: any[] = [];

  for (const [key, entry] of Object.entries(allData)) {
    if (!key.startsWith("user:") || !entry || typeof entry !== "object") continue;
    const uid = key.slice(5);
    const e = entry as any;
    const save = (e.save && typeof e.save === "object") ? e.save : {};
    const total = Number(save.totalRecovered) || 0;
    const hs = Number(e.highscore) || 0;
    const score = Math.max(total, hs);
    const username = save.username || `User ${uid.slice(-4)}`;
    rows.push({ uid, username, lifetime: score });
  }

  rows.sort((a, b) => b.lifetime - a.lifetime);
  res.json({ ok: true, rankings: rows.slice(0, limit) });
});

export default router;
