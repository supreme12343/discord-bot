import fs from "fs";
import path from "path";
import { type Request, type Response, type NextFunction } from "express";
import crypto from "crypto";
import { fileURLToPath } from "url";

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

const AGENT_CONFIG_FILE = path.join(ROOT, "agent_config.json");
export const SUPERUSER_ID = "823861966664892417";

function getAdminIds(): Set<string> {
  const admins = new Set<string>([SUPERUSER_ID]);
  try {
    if (fs.existsSync(AGENT_CONFIG_FILE)) {
      const cfg = JSON.parse(fs.readFileSync(AGENT_CONFIG_FILE, "utf8"));
      if (Array.isArray(cfg.authorized_users)) {
        for (const uid of cfg.authorized_users) admins.add(String(uid));
      }
    }
  } catch {}
  return admins;
}

function getUserId(req: Request): string | null {
  // Read user_id mostly from headers so GET requests work, 
  // with body/query as backups mapping to the legacy design.
  let uid = req.headers["x-user-id"] as string;
  if (!uid) {
    uid = String(req.body?.user_id ?? req.query?.user_id ?? "").trim();
  }
  if (uid && /^\d+$/.test(uid)) return uid;
  return null;
}

export function requireSession(req: Request, res: Response, next: NextFunction) {
  const uid = getUserId(req);
  if (!uid) {
    res.status(401).json({ ok: false, error: "Missing user_id." });
    return;
  }
  (req as any).user = { user_id: uid };
  next();
}

export function requireAdmin(req: Request, res: Response, next: NextFunction) {
  const uid = getUserId(req);
  if (!uid) {
    res.status(401).json({ ok: false, error: "Missing user_id." });
    return;
  }
  const admins = getAdminIds();
  if (!admins.has(uid)) {
    res.status(403).json({ ok: false, error: "Forbidden: Admin privileges required." });
    return;
  }
  (req as any).user = { user_id: uid };
  next();
}

export function createSession(userId: string, username: string): string {
  return "ok";
}
