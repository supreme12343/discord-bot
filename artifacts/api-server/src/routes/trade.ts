import { Router, type Request, type Response } from "express";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { requireSession } from "../lib/session.js";
import { grantXp } from "../lib/leveling.js";

const router = Router();
const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

const ACTIVE_TRADES_FILE = "active_trades.json";
const TRADE_HISTORY_FILE = "trade_history.json";
const WISHLISTS_FILE = "wishlists.json";
const COSMETICS_FILE = "cosmetics.json";

function readJson(file: string): any {
  const p = path.join(ROOT, file);
  if (!fs.existsSync(p)) return null;
  try { return JSON.parse(fs.readFileSync(p, "utf8")); } catch { return null; }
}

function writeJson(file: string, data: unknown) {
  const p = path.join(ROOT, file);
  try { fs.writeFileSync(p, JSON.stringify(data, null, 2)); } catch {}
}

async function notifyDiscordBot(endpoint: string, payload: any) {
  try {
    await fetch(`http://127.0.0.1:6800/api/trade/${endpoint}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
      signal: AbortSignal.timeout(4000),
    });
  } catch {}
}

export interface TradeOffer {
  gems: number;
  stocks: Record<string, number>; // symbol -> shares
  vehicles: string[]; // asset_keys
  businesses: string[]; // business types
  cosmetics: { item_id: string; quantity: number }[];
  pets: string[];
  items: string[];
}

export interface TradeMessage {
  from_id: string;
  from_username: string;
  text: string;
  timestamp: string;
}

export interface TradeSession {
  trade_id: string;
  sender_id: string;
  receiver_id: string;
  sender_username?: string;
  receiver_username?: string;
  sender_offer: TradeOffer;
  receiver_offer: TradeOffer;
  sender_locked: boolean;
  receiver_locked: boolean;
  locked_at: string | null;
  sender_accepted: boolean;
  receiver_accepted: boolean;
  status: "pending" | "negotiating" | "locked" | "completed" | "cancelled";
  messages: TradeMessage[];
  expires_at: string;
  created_at: string;
  updated_at: string;
  completed_at?: string;
}

function emptyOffer(): TradeOffer {
  return { gems: 0, stocks: {}, vehicles: [], businesses: [], cosmetics: [], pets: [], items: [] };
}

// ── GET /trade/browse ─────────────────────────────────────────────────────────
// Returns all users who have tradable assets (cash > 0, stocks, cars, cosmetics)
router.get("/trade/browse", requireSession, (req: Request, res: Response) => {
  const currentUid = String((req as any).user.user_id);
  const econ = readJson("economy.json") || {};
  const portfolios = readJson("portfolios.json") || {};
  const garage = readJson("garage.json") || {};
  const cosmetics = readJson(COSMETICS_FILE) || {};
  const stocks = readJson("stocks.json") || {};

  const traders: any[] = [];

  for (const [uid, u] of Object.entries(econ) as [string, any][]) {
    const gems = Number(u.balance || 0);
    const userPort = portfolios[uid] || {};
    let stockVal = 0;
    let stockCount = 0;
    for (const [sym, pos] of Object.entries(userPort) as [string, any][]) {
      if (pos && pos.shares > 0) {
        stockCount += pos.shares;
        stockVal += Math.round(pos.shares * (stocks[sym]?.price || 0));
      }
    }

    const userVehicles = Array.isArray(garage[uid]) ? garage[uid] : [];
    const userCosmetics = Array.isArray(cosmetics[uid]) ? cosmetics[uid] : [];

    // Player is eligible if they hold any tradable asset
    if (gems > 0 || stockCount > 0 || userVehicles.length > 0 || userCosmetics.length > 0) {
      traders.push({
        user_id: uid,
        username: u.username || `User ${uid.slice(-4)}`,
        gems,
        stock_shares: stockCount,
        stock_value: stockVal,
        vehicle_count: userVehicles.length,
        cosmetic_count: userCosmetics.length,
        est_net_worth: gems + stockVal,
        is_you: uid === currentUid,
      });
    }
  }

  // Sort by net worth descending
  traders.sort((a, b) => b.est_net_worth - a.est_net_worth);

  res.json({ ok: true, count: traders.length, traders });
});

// ── GET /trade/inventory/full/:user_id ─────────────────────────────────────────
router.get("/trade/inventory/full/:user_id", requireSession, (req: Request, res: Response) => {
  const uid = String(req.params.user_id);
  const econ = readJson("economy.json") || {};
  const portfolios = readJson("portfolios.json") || {};
  const garage = readJson("garage.json") || {};
  const businesses = readJson("businesses.json") || {};
  const cosmetics = readJson(COSMETICS_FILE) || {};
  const pets = readJson("pets.json") || {};
  const stocks = readJson("stocks.json") || {};

  const balance = Number(econ[uid]?.balance || 0);
  const username = econ[uid]?.username || `User ${uid.slice(-4)}`;

  const userPortfolio = portfolios[uid] || {};
  const stockPositions: any[] = [];
  for (const [sym, pos] of Object.entries(userPortfolio) as [string, any][]) {
    if (pos && pos.shares > 0) {
      stockPositions.push({
        symbol: sym,
        shares: pos.shares,
        avg_cost: pos.avg_cost,
        current_price: stocks[sym]?.price || 0,
        total_value: Math.round(pos.shares * (stocks[sym]?.price || 0)),
        name: stocks[sym]?.name || sym,
        emoji: stocks[sym]?.emoji || "📈",
      });
    }
  }

  const userVehicles = Array.isArray(garage[uid]) ? garage[uid] : [];
  const userBiz = Array.isArray(businesses[uid]) ? businesses[uid] : [];
  const userCosm = Array.isArray(cosmetics[uid]) ? cosmetics[uid] : [];
  const userPet = pets[uid] ? [pets[uid]] : [];

  res.json({
    ok: true,
    user_id: uid,
    username,
    inventory: {
      gems: balance,
      stocks: stockPositions,
      vehicles: userVehicles,
      cosmetics: userCosm,
      businesses: userBiz,
      pets: userPet,
    },
  });
});

// Backward compatibility
router.get("/trade/inventory/:user_id", requireSession, (req: Request, res: Response) => {
  res.redirect(`/trade/inventory/full/${req.params.user_id}`);
});

// ── GET /trade/active ─────────────────────────────────────────────────────────
router.get("/trade/active", requireSession, (req: Request, res: Response) => {
  const uid = String((req as any).user.user_id);
  const trades: Record<string, TradeSession> = readJson(ACTIVE_TRADES_FILE) || {};

  const activeTrade = Object.values(trades).reverse().find(
    t => (t.sender_id === uid || t.receiver_id === uid) && (t.status === "negotiating" || t.status === "locked")
  );

  res.json({ ok: true, active_trade: activeTrade || null });
});

// ── POST /trade/create ────────────────────────────────────────────────────────
router.post("/trade/create", requireSession, async (req: Request, res: Response) => {
  const senderId = String((req as any).user.user_id);
  const receiverId = String(req.body?.target_user_id || req.body?.receiver_id || "").trim();

  if (!receiverId || receiverId === senderId) {
    res.status(400).json({ ok: false, error: "Please choose a different target Player ID" });
    return;
  }

  const econ = readJson("economy.json") || {};
  const senderName = econ[senderId]?.username || `User ${senderId.slice(-4)}`;
  const receiverName = econ[receiverId]?.username || `User ${receiverId.slice(-4)}`;

  const tradeId = `TRD-${Date.now().toString(36).toUpperCase()}-${Math.random().toString(36).substring(2, 6).toUpperCase()}`;
  const trades: Record<string, TradeSession> = readJson(ACTIVE_TRADES_FILE) || {};

  const initialOffer = req.body?.initial_offer || emptyOffer();
  const initialWants = req.body?.initial_wants || emptyOffer();

  const newTrade: TradeSession = {
    trade_id: tradeId,
    sender_id: senderId,
    receiver_id: receiverId,
    sender_username: senderName,
    receiver_username: receiverName,
    sender_offer: initialOffer,
    receiver_offer: initialWants,
    sender_locked: false,
    receiver_locked: false,
    locked_at: null,
    sender_accepted: false,
    receiver_accepted: false,
    status: "negotiating",
    messages: [
      {
        from_id: "system",
        from_username: "System",
        text: `🤝 Trade proposal initiated between ${senderName} and ${receiverName}. Use this chat to negotiate!`,
        timestamp: new Date().toISOString(),
      },
    ],
    expires_at: new Date(Date.now() + 24 * 60 * 60 * 1000).toISOString(),
    created_at: new Date().toISOString(),
    updated_at: new Date().toISOString(),
  };

  trades[tradeId] = newTrade;
  writeJson(ACTIVE_TRADES_FILE, trades);

  // Send Discord DM notifications to both parties
  await notifyDiscordBot("dm_offer", {
    trade_id: tradeId,
    sender_id: senderId,
    receiver_id: receiverId,
    sender_name: senderName,
    receiver_name: receiverName,
    sender_offer: initialOffer,
    receiver_offer: initialWants,
  });

  res.json({ ok: true, trade: newTrade });
});

// ── GET /trade/session/:trade_id ──────────────────────────────────────────────
router.get("/trade/session/:trade_id", requireSession, (req: Request, res: Response) => {
  const tradeId = req.params.trade_id;
  const trades: Record<string, TradeSession> = readJson(ACTIVE_TRADES_FILE) || {};
  const trade = trades[tradeId];

  if (!trade) {
    res.status(404).json({ ok: false, error: "Trade session not found" });
    return;
  }

  res.json({ ok: true, trade });
});

// ── POST /trade/offer/update ──────────────────────────────────────────────────
router.post("/trade/offer/update", requireSession, (req: Request, res: Response) => {
  const uid = String((req as any).user.user_id);
  const tradeId = String(req.body?.trade_id || "").trim();
  const offerUpdate: Partial<TradeOffer> = req.body?.offer || {};

  const trades: Record<string, TradeSession> = readJson(ACTIVE_TRADES_FILE) || {};
  const trade = trades[tradeId];

  if (!trade || (trade.status !== "negotiating" && trade.status !== "locked")) {
    res.status(400).json({ ok: false, error: "Active trade session not found or closed" });
    return;
  }

  if (trade.sender_id !== uid && trade.receiver_id !== uid) {
    res.status(403).json({ ok: false, error: "You are not a participant in this trade" });
    return;
  }

  const isSender = trade.sender_id === uid;
  const targetSide = String(req.body?.target_side || "self").toLowerCase();
  // If target_side is 'wants' or 'partner', modify the partner's side of the tray as a requested item
  const editSender = (targetSide === "wants" || targetSide === "partner") ? !isSender : isSender;
  const currentOffer = editSender ? trade.sender_offer : trade.receiver_offer;

  const newGems = Math.max(0, Number(offerUpdate.gems ?? currentOffer.gems) || 0);
  const newStocks = offerUpdate.stocks ?? currentOffer.stocks;
  const newVehicles = offerUpdate.vehicles ?? currentOffer.vehicles;
  const newBiz = offerUpdate.businesses ?? currentOffer.businesses;
  const newCosmetics = offerUpdate.cosmetics ?? currentOffer.cosmetics ?? [];

  const updatedOffer = {
    gems: newGems,
    stocks: newStocks,
    vehicles: newVehicles,
    businesses: newBiz,
    cosmetics: newCosmetics,
    pets: currentOffer.pets || [],
    items: currentOffer.items || [],
  };

  if (editSender) {
    trade.sender_offer = updatedOffer;
  } else {
    trade.receiver_offer = updatedOffer;
  }

  if (targetSide === "wants" || targetSide === "partner") {
    const fromName = isSender ? (trade.sender_username || "Sender") : (trade.receiver_username || "Receiver");
    trade.messages = trade.messages || [];
    trade.messages.push({
      from_id: "system",
      from_username: "System",
      text: `📝 ${fromName} updated the requested items tray.`,
      timestamp: new Date().toISOString(),
    });
  }

  // Anti-scam protection: any change resets all locks & acceptances!
  trade.sender_locked = false;
  trade.receiver_locked = false;
  trade.locked_at = null;
  trade.sender_accepted = false;
  trade.receiver_accepted = false;
  trade.status = "negotiating";
  trade.updated_at = new Date().toISOString();

  trades[tradeId] = trade;
  writeJson(ACTIVE_TRADES_FILE, trades);

  res.json({ ok: true, trade });
});

// ── POST /trade/message ───────────────────────────────────────────────────────
// In-dashboard trade chat, relayed to Discord DM if partner is offline
router.post("/trade/message", requireSession, async (req: Request, res: Response) => {
  const uid = String((req as any).user.user_id);
  const tradeId = String(req.body?.trade_id || "").trim();
  const text = String(req.body?.text || "").trim();

  if (!text) {
    res.status(400).json({ ok: false, error: "Message text required" });
    return;
  }

  const trades: Record<string, TradeSession> = readJson(ACTIVE_TRADES_FILE) || {};
  const trade = trades[tradeId];

  if (!trade) {
    res.status(404).json({ ok: false, error: "Trade not found" });
    return;
  }

  const econ = readJson("economy.json") || {};
  const senderName = econ[uid]?.username || `User ${uid.slice(-4)}`;
  const partnerId = trade.sender_id === uid ? trade.receiver_id : trade.sender_id;

  const msg: TradeMessage = {
    from_id: uid,
    from_username: senderName,
    text,
    timestamp: new Date().toISOString(),
  };

  trade.messages = trade.messages || [];
  trade.messages.push(msg);
  trade.updated_at = new Date().toISOString();

  trades[tradeId] = trade;
  writeJson(ACTIVE_TRADES_FILE, trades);

  // Relay message to partner via Discord bot DM
  await notifyDiscordBot("dm_message", {
    trade_id: tradeId,
    sender_name: senderName,
    partner_id: partnerId,
    text,
  });

  res.json({ ok: true, message: msg });
});

// ── POST /trade/lock ──────────────────────────────────────────────────────────
router.post("/trade/lock", requireSession, (req: Request, res: Response) => {
  const uid = String((req as any).user.user_id);
  const tradeId = String(req.body?.trade_id || "").trim();
  const locked = Boolean(req.body?.locked);

  const trades: Record<string, TradeSession> = readJson(ACTIVE_TRADES_FILE) || {};
  const trade = trades[tradeId];

  if (!trade || (trade.status !== "negotiating" && trade.status !== "locked")) {
    res.status(400).json({ ok: false, error: "Active trade session not found" });
    return;
  }

  if (trade.sender_id === uid) trade.sender_locked = locked;
  else if (trade.receiver_id === uid) trade.receiver_locked = locked;
  else {
    res.status(403).json({ ok: false, error: "Not a participant" });
    return;
  }

  if (!locked) {
    trade.sender_accepted = false;
    trade.receiver_accepted = false;
    trade.status = "negotiating";
    trade.locked_at = null;
  } else if (trade.sender_locked && trade.receiver_locked) {
    trade.status = "locked";
    trade.locked_at = new Date().toISOString();
  }

  trade.updated_at = new Date().toISOString();
  trades[tradeId] = trade;
  writeJson(ACTIVE_TRADES_FILE, trades);

  res.json({ ok: true, trade });
});

// ── POST /trade/accept ────────────────────────────────────────────────────────
router.post("/trade/accept", requireSession, (req: Request, res: Response) => {
  const uid = String((req as any).user.user_id);
  const tradeId = String(req.body?.trade_id || "").trim();

  const trades: Record<string, TradeSession> = readJson(ACTIVE_TRADES_FILE) || {};
  const trade = trades[tradeId];

  if (!trade || trade.status !== "locked") {
    res.status(400).json({ ok: false, error: "Both players must lock in their offers before accepting" });
    return;
  }

  if (trade.locked_at) {
    const elapsedMs = Date.now() - new Date(trade.locked_at).getTime();
    if (elapsedMs < 3000) {
      const waitSec = Math.ceil((3000 - elapsedMs) / 1000);
      res.status(400).json({ ok: false, error: `Anti-Scam window: Review offers for ${waitSec} more seconds.` });
      return;
    }
  }

  if (trade.sender_id === uid) trade.sender_accepted = true;
  else if (trade.receiver_id === uid) trade.receiver_accepted = true;
  else {
    res.status(403).json({ ok: false, error: "Not a participant" });
    return;
  }

  if (trade.sender_accepted && trade.receiver_accepted) {
    const sId = trade.sender_id;
    const rId = trade.receiver_id;
    const sOffer = trade.sender_offer;
    const rOffer = trade.receiver_offer;

    const econ = readJson("economy.json") || {};
    const portfolios = readJson("portfolios.json") || {};
    const garage = readJson("garage.json") || {};
    const businesses = readJson("businesses.json") || {};
    const cosmetics = readJson(COSMETICS_FILE) || {};
    const stocks = readJson("stocks.json") || {};

    if (!econ[sId]) econ[sId] = { balance: 0, daily_streak: 1 };
    if (!econ[rId]) econ[rId] = { balance: 0, daily_streak: 1 };
    if (!portfolios[sId]) portfolios[sId] = {};
    if (!portfolios[rId]) portfolios[rId] = {};
    if (!garage[sId]) garage[sId] = [];
    if (!garage[rId]) garage[rId] = [];
    if (!businesses[sId]) businesses[sId] = [];
    if (!businesses[rId]) businesses[rId] = [];
    if (!cosmetics[sId]) cosmetics[sId] = [];
    if (!cosmetics[rId]) cosmetics[rId] = [];

    // 1. Gems
    econ[sId].balance = (econ[sId].balance || 0) - sOffer.gems + rOffer.gems;
    econ[rId].balance = (econ[rId].balance || 0) - rOffer.gems + sOffer.gems;

    // 2. Stocks
    for (const [sym, shares] of Object.entries(sOffer.stocks)) {
      if (shares > 0) {
        portfolios[sId][sym].shares -= shares;
        if (portfolios[sId][sym].shares <= 0) delete portfolios[sId][sym];
        const rShares = portfolios[rId][sym]?.shares || 0;
        const rAvg = portfolios[rId][sym]?.avg_cost || stocks[sym]?.price || 0;
        const curPrice = stocks[sym]?.price || rAvg;
        const combined = rShares + shares;
        portfolios[rId][sym] = {
          shares: combined,
          avg_cost: Math.round(((rAvg * rShares) + (curPrice * shares)) / combined * 10000) / 10000,
        };
      }
    }
    for (const [sym, shares] of Object.entries(rOffer.stocks)) {
      if (shares > 0) {
        portfolios[rId][sym].shares -= shares;
        if (portfolios[rId][sym].shares <= 0) delete portfolios[rId][sym];
        const sShares = portfolios[sId][sym]?.shares || 0;
        const sAvg = portfolios[sId][sym]?.avg_cost || stocks[sym]?.price || 0;
        const curPrice = stocks[sym]?.price || sAvg;
        const combined = sShares + shares;
        portfolios[sId][sym] = {
          shares: combined,
          avg_cost: Math.round(((sAvg * sShares) + (curPrice * shares)) / combined * 10000) / 10000,
        };
      }
    }

    // 3. Vehicles
    for (const vKey of sOffer.vehicles) {
      const idx = garage[sId].findIndex((v: any) => v.asset_key === vKey);
      if (idx !== -1) {
        const [moved] = garage[sId].splice(idx, 1);
        garage[rId].push(moved);
      }
    }
    for (const vKey of rOffer.vehicles) {
      const idx = garage[rId].findIndex((v: any) => v.asset_key === vKey);
      if (idx !== -1) {
        const [moved] = garage[rId].splice(idx, 1);
        garage[sId].push(moved);
      }
    }

    // 4. Businesses
    for (const bType of sOffer.businesses) {
      const idx = businesses[sId].findIndex((b: any) => b.type === bType);
      if (idx !== -1) {
        const [moved] = businesses[sId].splice(idx, 1);
        businesses[rId].push(moved);
      }
    }
    for (const bType of rOffer.businesses) {
      const idx = businesses[rId].findIndex((b: any) => b.type === bType);
      if (idx !== -1) {
        const [moved] = businesses[rId].splice(idx, 1);
        businesses[sId].push(moved);
      }
    }

    // 5. Stackable Cosmetics
    for (const cOff of (sOffer.cosmetics || [])) {
      const sItem = cosmetics[sId].find((c: any) => c.item_id === cOff.item_id);
      if (sItem && sItem.quantity >= cOff.quantity) {
        sItem.quantity -= cOff.quantity;
        const rItem = cosmetics[rId].find((c: any) => c.item_id === cOff.item_id);
        if (rItem) rItem.quantity = (rItem.quantity || 1) + cOff.quantity;
        else cosmetics[rId].push({ ...sItem, quantity: cOff.quantity });
      }
    }
    cosmetics[sId] = cosmetics[sId].filter((c: any) => c.quantity > 0);

    for (const cOff of (rOffer.cosmetics || [])) {
      const rItem = cosmetics[rId].find((c: any) => c.item_id === cOff.item_id);
      if (rItem && rItem.quantity >= cOff.quantity) {
        rItem.quantity -= cOff.quantity;
        const sItem = cosmetics[sId].find((c: any) => c.item_id === cOff.item_id);
        if (sItem) sItem.quantity = (sItem.quantity || 1) + cOff.quantity;
        else cosmetics[sId].push({ ...rItem, quantity: cOff.quantity });
      }
    }
    cosmetics[rId] = cosmetics[rId].filter((c: any) => c.quantity > 0);

    // Commit atomically
    writeJson("economy.json", econ);
    writeJson("portfolios.json", portfolios);
    writeJson("garage.json", garage);
    writeJson("businesses.json", businesses);
    writeJson(COSMETICS_FILE, cosmetics);

    // Award Season XP
    grantXp(sId, 100, "universal_trade");
    grantXp(rId, 100, "universal_trade");

    trade.status = "completed";
    trade.completed_at = new Date().toISOString();

    // Log to trade_history.json
    const history = readJson(TRADE_HISTORY_FILE) || [];
    history.unshift({
      trade_id: trade.trade_id,
      sender_id: sId,
      sender_username: trade.sender_username,
      receiver_id: rId,
      receiver_username: trade.receiver_username,
      sender_offer: sOffer,
      receiver_offer: rOffer,
      completed_at: trade.completed_at,
    });
    if (history.length > 200) history.length = 200;
    writeJson(TRADE_HISTORY_FILE, history);
  }

  trade.updated_at = new Date().toISOString();
  trades[tradeId] = trade;
  writeJson(ACTIVE_TRADES_FILE, trades);

  res.json({
    ok: true,
    trade,
    completed: trade.status === "completed",
    message: trade.status === "completed" ? "🎉 Universal Trade Completed Successfully!" : "Trade accepted. Awaiting other player.",
  });
});

// ── POST /trade/cancel ────────────────────────────────────────────────────────
router.post("/trade/cancel", requireSession, (req: Request, res: Response) => {
  const uid = String((req as any).user.user_id);
  const tradeId = String(req.body?.trade_id || "").trim();

  const trades: Record<string, TradeSession> = readJson(ACTIVE_TRADES_FILE) || {};
  const trade = trades[tradeId];

  if (!trade) {
    res.status(404).json({ ok: false, error: "Trade not found" });
    return;
  }

  if (trade.sender_id !== uid && trade.receiver_id !== uid) {
    res.status(403).json({ ok: false, error: "Not a participant" });
    return;
  }

  trade.status = "cancelled";
  trade.updated_at = new Date().toISOString();
  trades[tradeId] = trade;
  writeJson(ACTIVE_TRADES_FILE, trades);

  res.json({ ok: true, message: "Trade cancelled." });
});

// ── GET /trade/history ────────────────────────────────────────────────────────
router.get("/trade/history", (_req: Request, res: Response) => {
  const history = readJson(TRADE_HISTORY_FILE) || [];
  res.json({ ok: true, history: history.slice(0, 50) });
});

// ── WISHLIST ROUTES ───────────────────────────────────────────────────────────
router.get("/trade/wishlist/:user_id", requireSession, (req: Request, res: Response) => {
  const uid = String(req.params.user_id);
  const wishlists = readJson(WISHLISTS_FILE) || {};
  res.json({ ok: true, wishlist: wishlists[uid] || [] });
});

router.post("/trade/wishlist/add", requireSession, (req: Request, res: Response) => {
  const uid = String((req as any).user.user_id);
  const item = String(req.body?.item || "").trim();
  if (!item) {
    res.status(400).json({ ok: false, error: "Item name required" });
    return;
  }
  const wishlists = readJson(WISHLISTS_FILE) || {};
  if (!Array.isArray(wishlists[uid])) wishlists[uid] = [];
  if (!wishlists[uid].includes(item)) wishlists[uid].push(item);
  writeJson(WISHLISTS_FILE, wishlists);
  res.json({ ok: true, wishlist: wishlists[uid] });
});

router.post("/trade/wishlist/remove", requireSession, (req: Request, res: Response) => {
  const uid = String((req as any).user.user_id);
  const item = String(req.body?.item || "").trim();
  const wishlists = readJson(WISHLISTS_FILE) || {};
  if (Array.isArray(wishlists[uid])) {
    wishlists[uid] = wishlists[uid].filter((x: string) => x !== item);
    writeJson(WISHLISTS_FILE, wishlists);
  }
  res.json({ ok: true, wishlist: wishlists[uid] || [] });
});

export default router;
