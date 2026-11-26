/**
 * leveling.ts — Shared XP & Season Leveling utility
 * Used by market.ts, trade.ts, season.ts (and any other route/cog) to
 * award Season XP without creating circular import chains.
 */

import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

function _readJson(file: string): any {
  const p = path.join(ROOT, file);
  if (!fs.existsSync(p)) return null;
  try { return JSON.parse(fs.readFileSync(p, "utf8")); } catch { return null; }
}

function _writeJson(file: string, data: unknown) {
  const p = path.join(ROOT, file);
  try { fs.writeFileSync(p, JSON.stringify(data, null, 2)); } catch {}
}

export const SEASON_TIERS = [
  { level: 1, xp_required: 0 },
  { level: 2, xp_required: 250 },
  { level: 3, xp_required: 600 },
  { level: 4, xp_required: 1100 },
  { level: 5, xp_required: 1800 },
  { level: 6, xp_required: 2700 },
  { level: 7, xp_required: 3800 },
  { level: 8, xp_required: 5100 },
  { level: 9, xp_required: 6600 },
  { level: 10, xp_required: 8500 },
];

export function calculateLevel(xp: number): number {
  let level = 1;
  for (const tier of SEASON_TIERS) {
    if (xp >= tier.xp_required) level = tier.level;
    else break;
  }
  return level;
}

export function grantXp(
  userId: string,
  amount: number,
  _source: string
): { new_xp: number; new_level: number; leveled_up: boolean } {
  const uid = String(userId);
  const state = _readJson("leveling_state.json") || {};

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
  const oldLevel = calculateLevel(u.season_xp || 0);
  u.season_xp = (u.season_xp || 0) + amount;
  u.lifetime_xp = (u.lifetime_xp || 0) + amount;
  const newLevel = calculateLevel(u.season_xp);
  u.season_level = newLevel;

  _writeJson("leveling_state.json", state);

  return {
    new_xp: u.season_xp,
    new_level: newLevel,
    leveled_up: newLevel > oldLevel,
  };
}
