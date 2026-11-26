import { Router, type Request, type Response } from "express";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { requireSession } from "../lib/session.js";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

const router = Router();

const SANJAY_REWARDS_FILE = "sanjay_rewards.json";
const SANJAY_GAME_FILE = "sanjay_game.html";

function readJson(file: string): any {
  const p = path.join(ROOT, file);
  if (!fs.existsSync(p)) return null;
  try { return JSON.parse(fs.readFileSync(p, "utf8")); } catch { return null; }
}

function writeJson(file: string, data: unknown) {
  fs.writeFileSync(path.join(ROOT, file), JSON.stringify(data, null, 2));
}

function getToday(): string {
  return new Date().toISOString().split("T")[0];
}

function loadRewards(): any {
  const data = readJson(SANJAY_REWARDS_FILE);
  if (!data) return {};
  const today = getToday();
  // Clean old dates (keep last 30 days)
  Object.keys(data).forEach(uid => {
    Object.keys(data[uid]).forEach(date => {
      const diff = (new Date(today).getTime() - new Date(date).getTime()) / (1000 * 60 * 60 * 24);
      if (diff > 30) delete data[uid][date];
    });
  });
  return data;
}

function saveRewards(data: any) {
  writeJson(SANJAY_REWARDS_FILE, data);
}

function getUserDailyTotal(uid: string): number {
  const rewards = loadRewards();
  const today = getToday();
  return rewards[uid]?.[today] ?? 0;
}

function addUserReward(uid: string, amount: number): number {
  const rewards = loadRewards();
  const today = getToday();
  if (!rewards[uid]) rewards[uid] = {};
  rewards[uid][today] = (rewards[uid][today] ?? 0) + amount;
  saveRewards(rewards);
  return rewards[uid][today];
}

// Reward configuration
const REWARDS = {
  level_complete: { base: 5000, dailyCap: 25000 },
  high_score: { base: 2000, dailyCap: 15000 },
  speedrun: { base: 8000, dailyCap: 20000 },
  daily_login: { base: 10000, dailyCap: 10000 },
  perfect_level: { base: 12000, dailyCap: 12000 },
};

const GLOBAL_DAILY_CAP = 25000;

// ── GET /sanjay - Serve the game HTML ───────────────────────────────────────────
router.get("/sanjay", (_req: Request, res: Response) => {
  const file = path.join(ROOT, SANJAY_GAME_FILE);
  if (fs.existsSync(file)) {
    res.sendFile(file);
  } else {
    // Serve a placeholder if file doesn't exist yet
    res.send(`
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Space Shooter - PCM Exchange</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { 
      font-family: 'Inter', -apple-system, sans-serif; 
      background: #0a0c10; color: #eef0f3; 
      min-height: 100vh; display: flex; flex-direction: column; align-items: center; justify-content: center;
      padding: 20px;
    }
    .container { text-align: center; max-width: 600px; }
    .logo { font-size: 3rem; margin-bottom: 1rem; }
    h1 { font-size: 2rem; margin-bottom: 1rem; background: linear-gradient(135deg, #c9a25d, #e3c182); -webkit-background-clip: text; -webkit-text-fill-color: transparent; }
    .desc { color: #8b93a3; margin-bottom: 2rem; line-height: 1.6; }
    .btn { 
      display: inline-block; padding: 1rem 2rem; background: linear-gradient(135deg, #c9a25d, #e3c182); 
      color: #1a1305; font-weight: 700; border-radius: 8px; text-decoration: none; 
      transition: transform .2s, filter .2s; font-size: 1.1rem;
    }
    .btn:hover { transform: translateY(-2px); filter: brightness(1.1); }
    .coming-soon { 
      background: rgba(201,162,93,0.1); border: 1px solid rgba(201,162,93,0.3); 
      border-radius: 12px; padding: 1.5rem; margin-top: 2rem; color: #c9a25d;
    }
  </style>
</head>
<body>
  <div class="container">
    <div class="logo">🚀</div>
    <h1>Space Shooter</h1>
    <p class="desc">The retro arcade Space Shooter is coming to PCM Exchange! Pilot your spaceship, shoot through alien waves, dodge asteroid belts, and earn 💎 rewards.</p>
    <a href="/hub" class="btn">← Back to Hub</a>
    <div class="coming-soon">
      <strong>🚧 Under Construction</strong><br>
      The game file (sanjay_game.html) needs to be placed in the project root.<br>
      Ask the admin to add it, then refresh this page!
    </div>
  </div>
</body>
</html>
    `);
  }
});

// ── POST /sanjay/reward - Claim rewards from game ────────────────────────────────
router.post("/sanjay/reward", requireSession, (req: Request, res: Response) => {
  const uid = String(req.body?.user_id ?? "").trim();
  const { action, score, level } = req.body;

  if (!uid || !action) {
    res.status(400).json({ ok: false, error: "Missing user_id or action" });
    return;
  }

  const config = REWARDS[action as keyof typeof REWARDS];
  if (!config) {
    res.status(400).json({ ok: false, error: `Unknown action: ${action}` });
    return;
  }

  const today = new Date().toISOString().split("T")[0];
  const alreadyClaimed = getUserDailyTotal(uid);

  if (alreadyClaimed >= GLOBAL_DAILY_CAP) {
    res.json({ ok: false, error: `Daily reward cap reached (${GLOBAL_DAILY_CAP.toLocaleString()} 💎)` });
    return;
  }

  // Calculate reward with daily cap
  let reward = config.base;
  const remainingCap = GLOBAL_DAILY_CAP - alreadyClaimed;
  if (reward > remainingCap) reward = remainingCap;
  if (reward <= 0) {
    res.json({ ok: false, error: "Daily cap reached" });
    return;
  }

  // Apply reward
  const economyFile = "economy.json";
  let economy = readJson(economyFile) || {};
  if (!economy[uid]) economy[uid] = { balance: 0 };
  economy[uid].balance = (economy[uid].balance ?? 0) + reward;

  // Update username if provided
  if (req.body.username && typeof req.body.username === "string") {
    economy[uid].username = req.body.username;
  }

  // Save economy and rewards
  writeJson("economy.json", economy);
  const newDailyTotal = addUserReward(uid, reward);

  // Save sanitized username for response
  const username = economy[uid]?.username ?? `User ${uid.slice(-4)}`;

  res.json({ 
    ok: true, 
    reward, 
    action,
    new_balance: economy[uid].balance,
    daily_earned: newDailyTotal,
    daily_cap: GLOBAL_DAILY_CAP,
    message: `🎮 +${reward.toLocaleString()} 💎 for ${action.replace("_", " ")}!`
  });
});

// ── GET /sanjay/stats - Get user's game stats ───────────────────────────────────
router.get("/sanjay/stats", requireSession, (req: Request, res: Response) => {
  const uid = String(req.query.user_id ?? "").trim();
  if (!uid) { res.status(400).json({ ok: false, error: "Missing user_id" }); return; }

  const economy = readJson("economy.json") || {};
  const rewards = loadRewards();
  const today = getToday();
  const dailyEarned = rewards[uid]?.[today] ?? 0;
  const totalLifetime = Object.values(rewards[uid] ?? {}).reduce((sum: number, v: number) => sum + v, 0);

  res.json({
    ok: true,
    balance: economy[uid]?.balance ?? 0,
    daily_earned: dailyEarned,
    daily_cap: GLOBAL_DAILY_CAP,
    lifetime_earned: totalLifetime,
    username: economy[uid]?.username ?? `User ${uid.slice(-4)}`,
  });
});

// ── GET /sanjay/leaderboard - Top players ──────────────────────────────────────
router.get("/sanjay/leaderboard", (_req: Request, res: Response) => {
  const rewards = loadRewards();
  const economy = readJson("economy.json") || {};

  const rankings = Object.entries(rewards).map(([uid, data]: [string, any]) => {
    const lifetime = Object.values(data).reduce((sum: number, v: number) => sum + v, 0);
    return {
      uid,
      username: economy[uid]?.username ?? `User ${uid.slice(-4)}`,
      lifetime_earned: lifetime,
    };
  }).sort((a, b) => b.lifetime_earned - a.lifetime_earned).slice(0, 10);

  res.json({ ok: true, rankings });
});

export default router;