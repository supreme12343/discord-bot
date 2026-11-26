import { Router, type Request, type Response } from "express";
import fs from "fs";
import path from "path";
import { fileURLToPath } from "url";
import { requireAdmin } from "../lib/session.js";

// Football Club API — mirrors cogs/football.py module-level web_* helpers so
// that football.html can read state and perform all manager actions entirely
// through the web dashboard (create club, draft picks, market buys, trade
// offers, accept/decline) without needing Discord commands.

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, "../../..");

const FOOTBALL_FILE = "football.json";
const ECONOMY_FILE = "economy.json";

const POSITIONS = ["GK", "DEF", "MID", "FWD"];
const SQUAD_SIZE = 11;
const STARTING_BUDGET = 50_000;
const BOT_DIFFICULTY = 1.0;

const FIRST_NAMES = [
  "Leo",
  "Cris",
  "Kyle",
  "Luca",
  "Finn",
  "Omar",
  "Theo",
  "Ivan",
  "Jake",
  "Rafi",
  "Enzo",
  "Mats",
  "Sven",
  "Emil",
  "Hugo",
  "Axel",
  "Noam",
  "Ziad",
  "Bram",
  "Kai",
  "Nico",
  "Rex",
  "Sam",
  "Ali",
  "Ben",
  "Dan",
  "Tom",
  "Joe",
  "Max",
  "Rio",
];
const LAST_NAMES = [
  "Silva",
  "Santos",
  "Müller",
  "García",
  "López",
  "Rossi",
  "Ferreira",
  "Nguyen",
  "Kim",
  "Park",
  "Chen",
  "Wang",
  "Osei",
  "Diallo",
  "Mbeki",
  "Tanaka",
  "Suzuki",
  "Costa",
  "Pereira",
  "Alves",
  "Mendes",
  "Nunes",
  "Sousa",
  "Patel",
  "Ahmed",
  "Khan",
  "Smith",
  "Jones",
  "Brown",
  "Wilson",
  "Evans",
  "Taylor",
  "Thomas",
];
const BOT_TEAM_NAMES = [
  "FC Silicon",
  "Atletico Botnico",
  "Real Automata",
  "The Algorithms",
  "Synthetic City",
  "United Circuits",
  "Virtual Athletic",
  "Code United",
  "Data Rovers",
  "Neural FC",
  "Pixel Town",
  "Script Rangers",
  "Byte City FC",
  "Compile City",
  "Stack Athletic",
];

const router = Router();

// ── JSON helpers ──────────────────────────────────────────────────────────────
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
function loadFootball(): Record<string, any> {
  return readJson(FOOTBALL_FILE) || {};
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

// ── Domain helpers ────────────────────────────────────────────────────────────
function squadRating(players: any[]): number {
  if (!players?.length) return 0;
  const best = [...players].sort((a, b) => b.ovr - a.ovr).slice(0, SQUAD_SIZE);
  return Math.round(best.reduce((s, p) => s + p.ovr, 0) / best.length);
}

function marketPrice(p: any): number {
  return Math.floor((200 * Math.pow(p.ovr, 1.6)) / 50);
}

function roundName(n: number): string {
  return (
    (
      {
        1: "Final",
        2: "Semifinals",
        4: "Quarterfinals",
        8: "Round of 16",
      } as Record<number, string>
    )[n] || `Round (${n} ties)`
  );
}

function registrationOpen(t: any): boolean {
  if ("registration_open" in t) return Boolean(t.registration_open);
  return t.phase === "registration";
}

function teamById(t: any, id: string): any {
  return (t.teams || []).find((tm: any) => tm.id === id) ?? null;
}

function teamByOwner(t: any, uid: string): any {
  return (
    (t.teams || []).find(
      (tm: any) => !tm.is_bot && String(tm.owner_id) === String(uid),
    ) ?? null
  );
}

function currentDrafter(t: any): string | null {
  const order: string[] = t.draft_order || [];
  const rnd: number = t.draft_round ?? 1;
  const idx: number = t.draft_pick_index ?? 0;
  const seq = rnd % 2 === 1 ? order : [...order].reverse();
  return idx < seq.length ? seq[idx] : null;
}

function findOwner(t: any, playerId: number): [any, any] {
  for (const tm of t.teams || []) {
    for (const p of tm.players || []) {
      if (p.id === playerId) return [tm, p];
    }
  }
  return [null, null];
}

// Simple LCG random for deterministic bot generation (mirrors Python's random).
function seededRandInt(seed: { v: number }, lo: number, hi: number): number {
  seed.v = (seed.v * 1664525 + 1013904223) & 0xffffffff;
  const unsigned = seed.v >>> 0;
  return lo + (unsigned % (hi - lo + 1));
}
function seededChoice<T>(seed: { v: number }, arr: T[]): T {
  return arr[seededRandInt(seed, 0, arr.length - 1)];
}
function seededGauss(seed: { v: number }, mean: number, sd: number): number {
  // Box-Muller approximation
  const u1 = seededRandInt(seed, 1, 1000000) / 1000000;
  const u2 = seededRandInt(seed, 1, 1000000) / 1000000;
  const z = Math.sqrt(-2 * Math.log(u1)) * Math.cos(2 * Math.PI * u2);
  return mean + sd * z;
}

// ── State builders (mirror web_* functions in cogs/football.py) ───────────────

function webMyTeam(t: any, uid: string): any {
  if (!uid) return null;
  const tm = teamByOwner(t, uid);
  if (!tm) return null;
  const players = [...(tm.players || [])].sort((a: any, b: any) => {
    const pi = (p: any) =>
      POSITIONS.indexOf(p.pos) >= 0 ? POSITIONS.indexOf(p.pos) : 99;
    return pi(a) - pi(b) || b.ovr - a.ovr;
  });
  const s = tm.stats || {};
  return {
    id: tm.id,
    name: tm.name,
    budget: tm.budget ?? 0,
    rating: squadRating(tm.players || []),
    record: { W: s.W ?? 0, D: s.D ?? 0, L: s.L ?? 0, Pts: s.Pts ?? 0 },
    players: players.map((p: any) => ({
      id: p.id,
      name: p.name,
      pos: p.pos,
      ovr: p.ovr,
      age: p.age,
    })),
  };
}

function webPool(t: any): any[] {
  if (t.phase !== "draft") return [];
  return (t.pool || []).slice(0, 40).map((p: any) => ({
    id: p.id,
    name: p.name,
    pos: p.pos,
    ovr: p.ovr,
    age: p.age,
  }));
}

function webMarket(t: any): any[] {
  return (t.market || []).slice(0, 25).map((p: any) => ({
    id: p.id,
    name: p.name,
    pos: p.pos,
    ovr: p.ovr,
    age: p.age,
    price: marketPrice(p),
  }));
}

function webOffers(
  t: any,
  uid: string,
): { offers_in: any[]; offers_out: any[] } {
  const teamMap: Record<string, any> = {};
  for (const tm of t.teams || []) teamMap[tm.id] = tm;

  function fmt(o: any) {
    const [, p] = findOwner(t, o.player_id);
    const frm = teamMap[o.from_team];
    const to_ = teamMap[o.to_team];
    return {
      id: o.id,
      player_name: p ? p.name : `player #${o.player_id}`,
      amount: o.amount,
      from_team: frm ? frm.name : "?",
      to_team: to_ ? to_.name : "?",
    };
  }

  const offers: any[] = t.offers || [];
  return {
    offers_in: offers.filter((o) => String(o.to_user) === uid).map(fmt),
    offers_out: offers.filter((o) => String(o.from_user) === uid).map(fmt),
  };
}

function webTables(t: any): Record<string, any[]> {
  const tables: Record<string, any[]> = {};
  for (const [label, ids] of Object.entries(t.groups || {}) as [
    string,
    string[],
  ][]) {
    const rows = ids
      .map((id: string) => teamById(t, id))
      .filter(Boolean)
      .sort((a: any, b: any) => {
        const gdA = a.stats.GF - a.stats.GA,
          gdB = b.stats.GF - b.stats.GA;
        return (
          b.stats.Pts - a.stats.Pts || gdB - gdA || b.stats.GF - a.stats.GF
        );
      })
      .map((tm: any, i: number) => ({
        pos: i + 1,
        name: tm.name,
        is_bot: tm.is_bot,
        P: tm.stats.P,
        W: tm.stats.W,
        D: tm.stats.D,
        L: tm.stats.L,
        GD: tm.stats.GF - tm.stats.GA,
        Pts: tm.stats.Pts,
      }));
    tables[label] = rows;
  }
  return tables;
}

function webBracket(t: any): any[] {
  return (t.knockout || []).map((rnd: any[]) => ({
    name: roundName(rnd.length),
    ties: rnd.map((m: any) => {
      const ta = teamById(t, m.a),
        tb = teamById(t, m.b);
      const tie: any = {
        a: ta?.name ?? "?",
        b: tb?.name ?? "?",
        played: Boolean(m.played),
      };
      if (m.played && m.result) {
        tie.score = `${m.result.a}–${m.result.b}`;
        tie.winner = m.result.winner
          ? (teamById(t, m.result.winner)?.name ?? null)
          : null;
      }
      return tie;
    }),
  }));
}

function webScorers(t: any): any[] {
  const tally: Record<number, number> = {};
  const add = (ids: number[] = []) =>
    ids.forEach((id) => {
      tally[id] = (tally[id] || 0) + 1;
    });
  for (const f of t.group_fixtures || []) {
    if (f.played && f.result) {
      add(f.result.scorers_a);
      add(f.result.scorers_b);
    }
  }
  for (const rnd of t.knockout || []) {
    for (const m of rnd) {
      if (m.played && m.result) {
        add(m.result.scorers_a);
        add(m.result.scorers_b);
      }
    }
  }
  const lookup: Record<number, [string, string]> = {};
  for (const tm of t.teams || []) {
    for (const p of tm.players || []) lookup[p.id] = [p.name, tm.name];
  }
  return Object.entries(tally)
    .map(([pid, goals]) => {
      const [name, team] = lookup[Number(pid)] ?? ["Unknown", "?"];
      return { name, team, goals: goals as number };
    })
    .sort((a, b) => b.goals - a.goals)
    .slice(0, 15);
}

function buildState(t: any, uid: string): any {
  const myRawTeam = teamByOwner(t, uid);
  const onClockId = t.phase === "draft" ? currentDrafter(t) : null;
  const onClockTeam = onClockId ? teamById(t, onClockId) : null;
  const friendCount = (t.teams || []).filter((tm: any) => !tm.is_bot).length;
  const canCreate =
    registrationOpen(t) &&
    friendCount < (t.friend_slots ?? 0) &&
    myRawTeam === null &&
    /^\d+$/.test(uid);
  const championTeam = t.champion ? teamById(t, t.champion) : null;
  const { offers_in, offers_out } = webOffers(t, uid);

  return {
    season: t.season ?? 1,
    phase: t.phase ?? "registration",
    total_teams: t.total_teams ?? 0,
    friend_slots: t.friend_slots ?? 0,
    friend_count: friendCount,
    champion: championTeam?.name ?? null,
    my_team: webMyTeam(t, uid),
    on_clock: onClockTeam?.name ?? null,
    is_my_turn: Boolean(myRawTeam && onClockId === myRawTeam.id),
    can_create: canCreate,
    tables: webTables(t),
    bracket: webBracket(t),
    market: webMarket(t),
    pool: webPool(t),
    scorers: webScorers(t),
    offers_in,
    offers_out,
    registration_open: registrationOpen(t),
    is_superuser: uid === SUPERUSER_ID_STR,
  };
}

// Mirrors cogs/football.py _finalize_draft_logic — generates scaled bot teams
// and seeds the transfer market from the leftover pool.
function finalizeDraft(t: any) {
  const friendTeams = (t.teams || []).filter((tm: any) => !tm.is_bot);
  const avg = friendTeams.length
    ? Math.round(
        friendTeams.reduce(
          (s: number, tm: any) => s + squadRating(tm.players || []),
          0,
        ) / friendTeams.length,
      )
    : 62;
  const target = Math.max(20, Math.round(avg * BOT_DIFFICULTY));

  const botsNeeded = (t.total_teams ?? 0) - friendTeams.length;
  const seed = { v: Date.now() & 0xffffffff };

  // Shuffle bot name pool
  const botNames = [...BOT_TEAM_NAMES];
  for (let i = botNames.length - 1; i > 0; i--) {
    const j = seededRandInt(seed, 0, i);
    [botNames[i], botNames[j]] = [botNames[j], botNames[i]];
  }
  while (botNames.length < botsNeeded)
    botNames.push(`AI United ${botNames.length + 1}`);

  let nextPid =
    Math.max(
      0,
      ...(t.teams || []).flatMap(
        (tm: any) => tm.players?.map((p: any) => p.id) ?? [],
      ),
      ...(t.pool || []).map((p: any) => p.id),
    ) + 1;

  for (let i = 0; i < botsNeeded; i++) {
    const bot: any = {
      id: `bot${i + 1}`,
      name: botNames[i],
      is_bot: true,
      owner_id: null,
      players: [],
      budget: STARTING_BUDGET,
      stats: { P: 0, W: 0, D: 0, L: 0, GF: 0, GA: 0, Pts: 0 },
    };
    for (let j = 0; j < SQUAD_SIZE; j++) {
      const ovr = Math.max(
        10,
        Math.min(99, Math.round(seededGauss(seed, target, 6))),
      );
      bot.players.push({
        id: nextPid++,
        name: `${seededChoice(seed, FIRST_NAMES)} ${seededChoice(seed, LAST_NAMES)}`,
        age: seededRandInt(seed, 18, 34),
        pos: seededChoice(seed, POSITIONS),
        ovr,
      });
    }
    t.teams.push(bot);
  }

  t.market = (t.pool || []).slice(0, 25);
  t.phase = "drafted";
}

// ── Routes ────────────────────────────────────────────────────────────────────

// GET /football.json?guild_id=...&user_id=...
router.get("/football.json", (req: Request, res: Response) => {
  const guildId = String(req.query.guild_id ?? "").trim();
  const uid = String(req.query.user_id ?? "").trim();
  const data = loadFootball();

  if (!guildId) {
    res.json({ ok: true, guilds: Object.keys(data) });
    return;
  }
  const t = data[guildId];
  if (!t) {
    res.json({ ok: true, exists: false });
    return;
  }
  res.json({ ok: true, exists: true, state: buildState(t, uid) });
});

// GET /football/rosters.json?guild_id=...
router.get("/football/rosters.json", (req: Request, res: Response) => {
  const guildId = String(req.query.guild_id ?? "").trim();
  const data = loadFootball();
  const t = data[guildId];
  if (!t) {
    res.json({ ok: true, exists: false, rosters: [] });
    return;
  }

  const rosters = (t.teams || []).map((tm: any) => {
    const players = [...(tm.players || [])].sort((a: any, b: any) => {
      const pi = (p: any) =>
        POSITIONS.indexOf(p.pos) >= 0 ? POSITIONS.indexOf(p.pos) : 99;
      return pi(a) - pi(b) || b.ovr - a.ovr;
    });
    return {
      team: tm.name,
      owner_id: tm.owner_id ?? null,
      is_bot: tm.is_bot,
      players: players.map((p: any) => ({
        id: p.id,
        name: p.name,
        pos: p.pos,
        ovr: p.ovr,
      })),
    };
  });
  res.json({ ok: true, exists: true, rosters });
});

// POST /football/create — register a club on the web (mirrors web_create_club)
router.post("/football/create", (req: Request, res: Response) => {
  const guildId = String(req.body?.guild_id ?? "").trim();
  const uid = String(req.body?.user_id ?? "").trim();
  const username = String(req.body?.username ?? "").trim();
  const rawName = String(req.body?.team_name ?? "")
    .trim()
    .slice(0, 40);
  const teamName = rawName || `Club ${uid.slice(-4)}`;

  if (!guildId || !/^\d+$/.test(uid)) {
    res.status(400).json({ ok: false, error: "Invalid request." });
    return;
  }
  const data = loadFootball();
  const t = data[guildId];
  if (!t) {
    res.json({
      ok: false,
      error:
        "No tournament in this server. Run /football create in Discord first.",
    });
    return;
  }
  if (!registrationOpen(t)) {
    res.json({
      ok: false,
      error:
        "Registration is closed. Ask the host to run /football reopenregistration in Discord.",
    });
    return;
  }
  if (teamByOwner(t, uid)) {
    res.json({
      ok: false,
      error: "You already have a club in this tournament.",
    });
    return;
  }
  const friendCount = (t.teams || []).filter((tm: any) => !tm.is_bot).length;
  if (friendCount >= (t.friend_slots ?? 0)) {
    res.json({ ok: false, error: "All friend slots are full." });
    return;
  }

  const teamId = `u${uid}`;
  t.teams.push({
    id: teamId,
    name: teamName,
    is_bot: false,
    owner_id: uid,
    players: [],
    budget: STARTING_BUDGET,
    stats: { P: 0, W: 0, D: 0, L: 0, GF: 0, GA: 0, Pts: 0 },
  });

  const econ = loadEconomy();
  if (!econ[uid]) econ[uid] = { balance: 0 };
  econ[uid].username = username || teamName;
  writeJson(ECONOMY_FILE, econ);
  writeJson(FOOTBALL_FILE, data);

  let msg = `${teamName} is registered!`;
  if (t.phase !== "registration") {
    msg += ` Heads up: the draft already happened — use the Transfer Market in the Hire tab to sign players.`;
  }
  res.json({ ok: true, message: msg });
});

// POST /football/pick — snake draft pick (mirrors web_pick)
router.post("/football/pick", (req: Request, res: Response) => {
  const guildId = String(req.body?.guild_id ?? "").trim();
  const uid = String(req.body?.user_id ?? "").trim();
  const playerId = Number(req.body?.player_id);

  if (!guildId || !/^\d+$/.test(uid) || !Number.isFinite(playerId)) {
    res.status(400).json({ ok: false, error: "Invalid request." });
    return;
  }
  const data = loadFootball();
  const t = data[guildId];
  if (!t || t.phase !== "draft") {
    res.json({ ok: false, error: "No draft in progress." });
    return;
  }
  const myTeam = teamByOwner(t, uid);
  if (!myTeam) {
    res.json({ ok: false, error: "You're not in this tournament." });
    return;
  }

  const onClock = currentDrafter(t);
  if (onClock !== myTeam.id) {
    const who = teamById(t, onClock ?? "");
    res.json({
      ok: false,
      error: `Not your turn. On the clock: ${who?.name ?? "?"}`,
    });
    return;
  }
  const player = (t.pool || []).find((p: any) => p.id === playerId);
  if (!player) {
    res.json({
      ok: false,
      error: "That player isn't in the pool (already taken?).",
    });
    return;
  }

  t.pool = (t.pool || []).filter((p: any) => p.id !== playerId);
  myTeam.players.push(player);
  t.draft_pick_index = (t.draft_pick_index ?? 0) + 1;

  let finished = false;
  if (t.draft_pick_index >= (t.draft_order || []).length) {
    t.draft_pick_index = 0;
    t.draft_round = (t.draft_round ?? 1) + 1;
    if (t.draft_round > SQUAD_SIZE) {
      finished = true;
      finalizeDraft(t);
    }
  }

  writeJson(FOOTBALL_FILE, data);
  let msg = `Drafted ${player.name} (${player.pos}, OVR ${player.ovr}).`;
  if (finished)
    msg +=
      " Draft complete! Open the Admin tab on the web panel and click Begin Tournament to kick off the group stage.";
  res.json({ ok: true, message: msg, finished });
});

// POST /football/buy — buy from transfer market (mirrors web_buy)
router.post("/football/buy", (req: Request, res: Response) => {
  const guildId = String(req.body?.guild_id ?? "").trim();
  const uid = String(req.body?.user_id ?? "").trim();
  const playerId = Number(req.body?.player_id);

  if (!guildId || !/^\d+$/.test(uid) || !Number.isFinite(playerId)) {
    res.status(400).json({ ok: false, error: "Invalid request." });
    return;
  }
  const data = loadFootball();
  const t = data[guildId];
  if (!t) {
    res.json({ ok: false, error: "No tournament in this server." });
    return;
  }
  if (!["drafted", "group", "knockout"].includes(t.phase)) {
    res.json({ ok: false, error: "The market isn't open right now." });
    return;
  }
  const team = teamByOwner(t, uid);
  if (!team) {
    res.json({ ok: false, error: "You're not in this tournament." });
    return;
  }
  const player = (t.market || []).find((p: any) => p.id === playerId);
  if (!player) {
    res.json({
      ok: false,
      error: "That player isn't on the market (already sold?).",
    });
    return;
  }
  const price = marketPrice(player);
  if ((team.budget ?? 0) < price) {
    res.json({
      ok: false,
      error: `Costs ${price.toLocaleString()} 💎, your budget is ${(team.budget ?? 0).toLocaleString()} 💎.`,
    });
    return;
  }

  t.market = (t.market || []).filter((p: any) => p.id !== playerId);
  team.players.push(player);
  team.budget -= price;
  writeJson(FOOTBALL_FILE, data);
  res.json({
    ok: true,
    message: `Signed ${player.name} (${player.pos}, OVR ${player.ovr}) for ${price.toLocaleString()} 💎. Budget left: ${team.budget.toLocaleString()} 💎.`,
    budget: team.budget,
  });
});

// POST /football/offer — bid on a player owned by another team (mirrors web_offer)
router.post("/football/offer", (req: Request, res: Response) => {
  const guildId = String(req.body?.guild_id ?? "").trim();
  const uid = String(req.body?.user_id ?? "").trim();
  const playerId = Number(req.body?.player_id);
  const amount = Number(req.body?.amount);

  if (
    !guildId ||
    !/^\d+$/.test(uid) ||
    !Number.isFinite(playerId) ||
    !Number.isFinite(amount) ||
    amount <= 0
  ) {
    res.status(400).json({ ok: false, error: "Invalid request." });
    return;
  }
  const data = loadFootball();
  const t = data[guildId];
  if (!t) {
    res.json({ ok: false, error: "No tournament in this server." });
    return;
  }

  const myTeam = teamByOwner(t, uid);
  if (!myTeam) {
    res.json({ ok: false, error: "You're not in this tournament." });
    return;
  }

  const [ownerTeam, player] = findOwner(t, playerId);
  if (!player) {
    res.json({
      ok: false,
      error: "No player with that id is owned by anyone.",
    });
    return;
  }
  if (ownerTeam.id === myTeam.id) {
    res.json({ ok: false, error: "You already own that player." });
    return;
  }
  if (ownerTeam.is_bot) {
    res.json({ ok: false, error: "Can't make offers to AI bot teams." });
    return;
  }

  const bal = getBalance(uid);
  if (bal < amount) {
    res.json({
      ok: false,
      error: `You only have ${bal.toLocaleString()} 💎 in your wallet.`,
    });
    return;
  }

  const existingIds: number[] = (t.offers || []).map((o: any) => Number(o.id));
  const offerId = existingIds.length ? Math.max(...existingIds) + 1 : 1;
  if (!t.offers) t.offers = [];
  t.offers.push({
    id: offerId,
    player_id: playerId,
    from_team: myTeam.id,
    from_user: uid,
    to_team: ownerTeam.id,
    to_user: String(ownerTeam.owner_id),
    amount,
    created_at: new Date().toISOString(),
  });
  writeJson(FOOTBALL_FILE, data);
  res.json({
    ok: true,
    message: `Offer #${offerId}: ${amount.toLocaleString()} 💎 for ${player.name} sent to ${ownerTeam.name}.`,
  });
});

// POST /football/accept — accept incoming offer (mirrors web_accept)
router.post("/football/accept", (req: Request, res: Response) => {
  const guildId = String(req.body?.guild_id ?? "").trim();
  const uid = String(req.body?.user_id ?? "").trim();
  const offerId = Number(req.body?.offer_id);

  if (!guildId || !/^\d+$/.test(uid) || !Number.isFinite(offerId)) {
    res.status(400).json({ ok: false, error: "Invalid request." });
    return;
  }
  const data = loadFootball();
  const t = data[guildId];
  if (!t) {
    res.json({ ok: false, error: "No tournament in this server." });
    return;
  }

  const offer = (t.offers || []).find((o: any) => o.id === offerId);
  if (!offer) {
    res.json({ ok: false, error: "No such offer (maybe already resolved)." });
    return;
  }
  if (String(offer.to_user) !== uid) {
    res.json({ ok: false, error: "That offer isn't for you to accept." });
    return;
  }

  const seller = teamById(t, offer.to_team);
  const buyer = teamById(t, offer.from_team);
  if (!seller || !buyer) {
    t.offers = (t.offers || []).filter((o: any) => o.id !== offerId);
    writeJson(FOOTBALL_FILE, data);
    res.json({ ok: false, error: "A team in this offer no longer exists." });
    return;
  }
  const player = (seller.players || []).find(
    (p: any) => p.id === offer.player_id,
  );
  if (!player) {
    t.offers = (t.offers || []).filter((o: any) => o.id !== offerId);
    writeJson(FOOTBALL_FILE, data);
    res.json({ ok: false, error: "You no longer own that player." });
    return;
  }
  const buyerBal = getBalance(String(offer.from_user));
  if (buyerBal < offer.amount) {
    t.offers = (t.offers || []).filter((o: any) => o.id !== offerId);
    writeJson(FOOTBALL_FILE, data);
    res.json({
      ok: false,
      error: "The bidder can no longer afford that offer. Cancelled.",
    });
    return;
  }

  updateBalance(String(offer.from_user), -offer.amount);
  updateBalance(uid, offer.amount);
  seller.players = (seller.players || []).filter(
    (p: any) => p.id !== player.id,
  );
  buyer.players.push(player);
  // Drop this offer + any other pending offers for the same player (Python behaviour)
  t.offers = (t.offers || []).filter(
    (o: any) => o.player_id !== offer.player_id,
  );
  writeJson(FOOTBALL_FILE, data);
  res.json({
    ok: true,
    message: `${player.name} moves ${seller.name} → ${buyer.name} for ${offer.amount.toLocaleString()} 💎.`,
  });
});

// POST /football/decline — decline incoming offer (mirrors web_decline)
router.post("/football/decline", (req: Request, res: Response) => {
  const guildId = String(req.body?.guild_id ?? "").trim();
  const uid = String(req.body?.user_id ?? "").trim();
  const offerId = Number(req.body?.offer_id);

  if (!guildId || !/^\d+$/.test(uid) || !Number.isFinite(offerId)) {
    res.status(400).json({ ok: false, error: "Invalid request." });
    return;
  }
  const data = loadFootball();
  const t = data[guildId];
  if (!t) {
    res.json({ ok: false, error: "No tournament in this server." });
    return;
  }

  const offer = (t.offers || []).find((o: any) => o.id === offerId);
  if (!offer) {
    res.json({ ok: false, error: "No such offer." });
    return;
  }
  if (String(offer.to_user) !== uid) {
    res.json({ ok: false, error: "That offer isn't for you." });
    return;
  }

  t.offers = (t.offers || []).filter((o: any) => o.id !== offerId);
  writeJson(FOOTBALL_FILE, data);
  res.json({ ok: true, message: `Offer #${offerId} declined.` });
});

// ═══════════════════════════════════════════════════════════════════════
// ── ADMIN LAYER ──────────────────────────────────────────────────────
// ═══════════════════════════════════════════════════════════════════════

const SUPERUSER_ID_STR = "823861966664892417";
const FOOTBALL_PLAYERS_FILE = "football_players.json";
const DRAFT_POOL_MULT = 4;
const REWARD_WIN = 3_000;
const REWARD_DRAW = 1_200;
const REWARD_LOSS = 400;
const BONUS_ADVANCE = 8_000;
const BONUS_CHAMPION = 50_000;
const BONUS_RUNNER_UP = 20_000;

function isAdmin(uid: string): boolean {
  return uid === SUPERUSER_ID_STR;
}

function loadCustomPlayers(): any[] {
  const fp = path.join(ROOT, FOOTBALL_PLAYERS_FILE);
  if (!fs.existsSync(fp)) return [];
  try {
    const d = JSON.parse(fs.readFileSync(fp, "utf8"));
    return Array.isArray(d) ? d : [];
  } catch {
    return [];
  }
}
function saveCustomPlayers(players: any[]) {
  writeJson(FOOTBALL_PLAYERS_FILE, players);
}

function makeSeedRng(seedStr: string) {
  let h = 5381;
  for (let i = 0; i < seedStr.length; i++)
    h = ((h << 5) + h + seedStr.charCodeAt(i)) & 0xffffffff;
  let st = h >>> 0 || 1;
  const nxt = () => {
    st = ((st * 1664525 + 1013904223) & 0xffffffff) >>> 0;
    return st;
  };
  return {
    int(lo: number, hi: number) {
      return lo + (nxt() % (hi - lo + 1));
    },
    pick<T>(arr: T[]): T {
      return arr[nxt() % arr.length];
    },
    gauss(mean: number, sd: number) {
      const u1 = Math.max(1e-10, nxt() / 0x100000000),
        u2 = nxt() / 0x100000000;
      return (
        mean + sd * Math.sqrt(-2 * Math.log(u1)) * Math.cos(2 * Math.PI * u2)
      );
    },
  };
}

function generatePool(size: number, seedStr: string): any[] {
  const rng = makeSeedRng(seedStr);
  const pool: any[] = [];
  let nextId = 1;
  const customs = [...loadCustomPlayers()].sort(
    (a, b) =>
      (a.name ?? "").localeCompare(b.name ?? "") || (a.ovr ?? 0) - (b.ovr ?? 0),
  );
  for (const cp of customs) {
    pool.push({
      id: nextId++,
      custom: true,
      name: String(cp.name ?? `Custom ${nextId}`).slice(0, 40),
      age: Math.max(15, Math.min(45, Number(cp.age) || 24)),
      pos: POSITIONS.includes(cp.pos) ? cp.pos : "MID",
      ovr: Math.max(10, Math.min(99, Number(cp.ovr) || 70)),
    });
  }
  while (pool.length < size) {
    const ovr = Math.max(10, Math.min(99, Math.round(rng.gauss(62, 12))));
    pool.push({
      id: nextId++,
      custom: false,
      name: `${rng.pick(FIRST_NAMES)} ${rng.pick(LAST_NAMES)}`,
      age: rng.int(17, 36),
      pos: rng.pick(POSITIONS),
      ovr,
    });
  }
  const neededGk = Math.max(1, Math.floor(size / SQUAD_SIZE));
  let gkCount = pool.filter((p) => p.pos === "GK").length;
  for (let i = 0; i < pool.length && gkCount < neededGk; i++) {
    if (pool[i].pos !== "GK" && !pool[i].custom) {
      pool[i].pos = "GK";
      gkCount++;
    }
  }
  pool.sort((a, b) => b.ovr - a.ovr);
  return pool;
}

function poissonDraw(lambda: number): number {
  const l = Math.exp(-lambda);
  let k = 0,
    p = 1;
  do {
    k++;
    p *= Math.random();
  } while (p > l);
  return k - 1;
}
function pickScorer(players: any[]): any | null {
  if (!players?.length) return null;
  const w = players.map((p) => {
    let wt = p.ovr;
    if (p.pos === "FWD") wt *= 2.2;
    else if (p.pos === "MID") wt *= 1.3;
    else if (p.pos === "DEF") wt *= 0.4;
    else wt *= 0.05;
    return { p, wt };
  });
  const tot = w.reduce((s, x) => s + x.wt, 0);
  if (tot <= 0) return players[Math.floor(Math.random() * players.length)];
  let r = Math.random() * tot;
  for (const { p, wt } of w) {
    r -= wt;
    if (r <= 0) return p;
  }
  return w[w.length - 1].p;
}
function simulateMatch(teamA: any, teamB: any): any {
  const ra = squadRating(teamA.players || []),
    rb = squadRating(teamB.players || []);
  const diff = (ra - rb) / 100;
  const goalsA = Math.min(7, poissonDraw(Math.max(0.15, 1.4 + diff * 2)));
  const goalsB = Math.min(7, poissonDraw(Math.max(0.15, 1.4 - diff * 2)));
  const scA = Array.from(
    { length: goalsA },
    () => pickScorer(teamA.players || [])?.id,
  ).filter(Boolean);
  const scB = Array.from(
    { length: goalsB },
    () => pickScorer(teamB.players || [])?.id,
  ).filter(Boolean);
  return { a: goalsA, b: goalsB, scorers_a: scA, scorers_b: scB };
}
function applyGroupResult(ta: any, tb: any, res: any) {
  ta.stats.P++;
  tb.stats.P++;
  ta.stats.GF += res.a;
  ta.stats.GA += res.b;
  tb.stats.GF += res.b;
  tb.stats.GA += res.a;
  if (res.a > res.b) {
    ta.stats.W++;
    ta.stats.Pts += 3;
    tb.stats.L++;
  } else if (res.a < res.b) {
    tb.stats.W++;
    tb.stats.Pts += 3;
    ta.stats.L++;
  } else {
    ta.stats.D++;
    tb.stats.D++;
    ta.stats.Pts++;
    tb.stats.Pts++;
  }
}
function payMatchRewards(ta: any, tb: any, res: any) {
  const rw = (team: any, outcome: "W" | "D" | "L") => {
    if (team.is_bot || !team.owner_id) return;
    updateBalance(
      String(team.owner_id),
      { W: REWARD_WIN, D: REWARD_DRAW, L: REWARD_LOSS }[outcome],
    );
  };
  if (res.a > res.b) {
    rw(ta, "W");
    rw(tb, "L");
  } else if (res.a < res.b) {
    rw(ta, "L");
    rw(tb, "W");
  } else {
    rw(ta, "D");
    rw(tb, "D");
  }
}

function balancedGroups(
  teamIds: string[],
  groupSize = 4,
): Record<string, string[]> {
  const shuffled = [...teamIds].sort(() => Math.random() - 0.5);
  const n = Math.max(1, Math.ceil(shuffled.length / groupSize));
  const labels = Array.from({ length: n }, (_, i) =>
    String.fromCharCode(65 + i),
  );
  const groups: Record<string, string[]> = Object.fromEntries(
    labels.map((l) => [l, []]),
  );
  let gi = 0,
    dir = 1;
  for (const tid of shuffled) {
    groups[labels[gi]].push(tid);
    gi += dir;
    if (gi === n) {
      gi = n - 1;
      dir = -1;
    } else if (gi < 0) {
      gi = 0;
      dir = 1;
    }
  }
  return groups;
}
function rrRound(ids: string[]): [string, string][][] {
  const a: (string | null)[] = [...ids];
  if (a.length % 2) a.push(null);
  const n = a.length;
  const rounds: [string, string][][] = [];
  for (let r = 0; r < n - 1; r++) {
    const pairs: [string, string][] = [];
    for (let i = 0; i < n / 2; i++) {
      const x = a[i],
        y = a[n - 1 - i];
      if (x && y) pairs.push([x, y]);
    }
    rounds.push(pairs);
    a.splice(1, 0, a.pop()!);
  }
  return rounds;
}

function doBegin(t: any): any {
  const teamIds = (t.teams || []).map((tm: any) => tm.id);
  t.groups = balancedGroups(teamIds);
  const fixtures: any[] = [];
  for (const [label, ids] of Object.entries(t.groups) as [string, string[]][]) {
    const rounds = rrRound(ids);
    for (let ri = 0; ri < rounds.length; ri++) {
      for (const [a, b] of rounds[ri])
        fixtures.push({
          group: label,
          matchday: ri + 1,
          a,
          b,
          played: false,
          result: null,
        });
    }
  }
  t.group_fixtures = fixtures;
  t.group_round = 0;
  t.phase = "group";
  for (const tm of t.teams || [])
    tm.stats = { P: 0, W: 0, D: 0, L: 0, GF: 0, GA: 0, Pts: 0 };
  const maxMd = fixtures.reduce((m, f) => Math.max(m, f.matchday), 0);
  return {
    maxMd,
    groups: Object.entries(t.groups as Record<string, string[]>).map(
      ([l, gids]) => ({
        label: l,
        teams: (gids as string[]).map(
          (id: string) => teamById(t, id)?.name ?? id,
        ),
      }),
    ),
  };
}

function doBuildKnockout(t: any): any {
  const qualifiers: Record<string, any[]> = {};
  for (const [label, ids] of Object.entries(t.groups || {}) as [
    string,
    string[],
  ][]) {
    const sorted = (ids as string[])
      .map((id: string) => teamById(t, id))
      .filter(Boolean)
      .sort(
        (a: any, b: any) =>
          b.stats.Pts - a.stats.Pts ||
          b.stats.GF - b.stats.GA - (a.stats.GF - a.stats.GA) ||
          b.stats.GF - a.stats.GF,
      );
    qualifiers[label] = sorted.slice(0, 2);
    for (const tm of sorted.slice(0, 2)) {
      if (!tm.is_bot && tm.owner_id)
        updateBalance(String(tm.owner_id), BONUS_ADVANCE);
    }
  }
  const labels = Object.keys(qualifiers);
  const seeds: [any, any][] = [];
  for (let i = 0; i < labels.length; i += 2) {
    const g1 = labels[i],
      g2 = labels[i + 1] ?? labels[i];
    const q1 = qualifiers[g1] ?? [],
      q2 = qualifiers[g2] ?? [];
    if (q1[0] && (q2[1] ?? q2[0])) seeds.push([q1[0], q2[1] ?? q2[0]]);
    if (q2[0] && (q1[1] ?? q1[0])) seeds.push([q2[0], q1[1] ?? q1[0]]);
  }
  const roundMatches = seeds.map(([a, b]) => ({
    a: a.id,
    b: b.id,
    played: false,
    result: null,
  }));
  t.knockout = [roundMatches];
  t.knockout_round_index = 0;
  t.phase = "knockout";
  return {
    type: "knockout_drawn",
    round: roundName(roundMatches.length),
    ties: roundMatches.map((m) => ({
      a: teamById(t, m.a)?.name ?? "?",
      b: teamById(t, m.b)?.name ?? "?",
    })),
  };
}

function doSimGroupMatchday(t: any): any {
  const nextMd = (t.group_round ?? 0) + 1;
  const mdf = (t.group_fixtures || []).filter(
    (f: any) => f.matchday === nextMd && !f.played,
  );
  if (!mdf.length) return doBuildKnockout(t);
  const results: any[] = [];
  for (const f of mdf) {
    const ta = teamById(t, f.a),
      tb = teamById(t, f.b);
    if (!ta || !tb) continue;
    const res = simulateMatch(ta, tb);
    f.played = true;
    f.result = res;
    applyGroupResult(ta, tb, res);
    payMatchRewards(ta, tb, res);
    results.push({
      group: f.group,
      a: ta.name,
      b: tb.name,
      ga: res.a,
      gb: res.b,
    });
  }
  t.group_round = nextMd;
  const remaining = (t.group_fixtures || []).filter((f: any) => !f.played);
  return {
    type: "group",
    matchday: nextMd,
    results,
    done: remaining.length === 0,
  };
}

function doSimKnockoutRound(t: any): any {
  const idx: number = t.knockout_round_index ?? 0;
  const current: any[] = t.knockout[idx] ?? [];
  const winners: string[] = [],
    results: any[] = [];
  for (const m of current) {
    if (m.played) {
      winners.push(m.result?.winner ?? m.a);
      continue;
    }
    const ta = teamById(t, m.a),
      tb = teamById(t, m.b);
    if (!ta || !tb) continue;
    const res = simulateMatch(ta, tb);
    let winner: string,
      pens: string | null = null;
    if (res.a === res.b) {
      let pa = 0,
        pb = 0;
      while (pa === pb) {
        pa = 2 + Math.floor(Math.random() * 4);
        pb = 2 + Math.floor(Math.random() * 4);
      }
      winner = pa > pb ? m.a : m.b;
      pens = `${pa}–${pb}`;
    } else {
      winner = res.a > res.b ? m.a : m.b;
    }
    m.played = true;
    res.winner = winner;
    m.result = res;
    winners.push(winner);
    results.push({
      a: ta.name,
      b: tb.name,
      ga: res.a,
      gb: res.b,
      winner: teamById(t, winner)?.name ?? "?",
      pens,
    });
  }
  const rname = roundName(current.length);
  if (winners.length === 1) {
    const champ = teamById(t, winners[0]);
    t.champion = winners[0];
    t.phase = "finished";
    if (champ && !champ.is_bot && champ.owner_id)
      updateBalance(String(champ.owner_id), BONUS_CHAMPION);
    const fm = current[0];
    if (fm) {
      const rid = fm.result?.winner === fm.b ? fm.a : fm.b;
      const ru = teamById(t, rid);
      if (ru && !ru.is_bot && ru.owner_id)
        updateBalance(String(ru.owner_id), BONUS_RUNNER_UP);
    }
    return {
      type: "champion",
      round: rname,
      results,
      champion: champ?.name ?? "?",
    };
  }
  const nextRound: any[] = [];
  for (let i = 0; i + 1 < winners.length; i += 2)
    nextRound.push({
      a: winners[i],
      b: winners[i + 1],
      played: false,
      result: null,
    });
  t.knockout.push(nextRound);
  t.knockout_round_index = idx + 1;
  return {
    type: "knockout_round",
    round: rname,
    next: roundName(nextRound.length),
    results,
  };
}

// ── Admin routes ──────────────────────────────────────────────────────

router.post(
  "/football/admin/init",
  requireAdmin,
  (req: Request, res: Response) => {
    const uid = String(req.body?.user_id ?? "").trim();
    const guildId = String(req.body?.guild_id ?? "").trim();
    if (!guildId) {
      res.json({ ok: false, error: "guild_id required." });
      return;
    }
    const friendSlots = Math.max(
      2,
      Math.min(8, Number(req.body?.friend_slots) || 4),
    );
    let totalTeams = Math.max(friendSlots, Number(req.body?.total_teams) || 8);
    if (totalTeams % 4 !== 0) totalTeams += 4 - (totalTeams % 4);
    const data = loadFootball();
    if (data[guildId]) {
      res.json({
        ok: false,
        error: "Tournament already exists. Reset it first.",
      });
      return;
    }
    data[guildId] = {
      guild_id: guildId,
      phase: "registration",
      registration_open: true,
      friend_slots: friendSlots,
      total_teams: totalTeams,
      season: 1,
      created_at: new Date().toISOString(),
      teams: [],
      pool: [],
      draft_order: [],
      draft_round: 0,
      draft_pick_index: 0,
      groups: {},
      group_fixtures: [],
      group_round: 0,
      knockout: [],
      knockout_round_index: 0,
      champion: null,
      market: [],
      offers: [],
    };
    writeJson(FOOTBALL_FILE, data);
    res.json({
      ok: true,
      message: `Tournament created! ${friendSlots} friend slots · ${totalTeams} total teams. Friends can now register clubs.`,
    });
  },
);

router.post(
  "/football/admin/startdraft",
  requireAdmin,
  (req: Request, res: Response) => {
    const uid = String(req.body?.user_id ?? "").trim();
    const guildId = String(req.body?.guild_id ?? "").trim();
    const data = loadFootball();
    const t = data[guildId];
    if (!t) {
      res.json({ ok: false, error: "No tournament here." });
      return;
    }
    if (t.phase !== "registration") {
      res.json({ ok: false, error: "Draft already started." });
      return;
    }
    const friendTeams = (t.teams || []).filter((tm: any) => !tm.is_bot);
    if (friendTeams.length < 2) {
      res.json({
        ok: false,
        error: "Need at least 2 registered friends to start.",
      });
      return;
    }
    const poolSize = (t.total_teams || 8) * SQUAD_SIZE * DRAFT_POOL_MULT;
    t.pool = generatePool(poolSize, `${guildId}-s${t.season ?? 1}`);
    const order = friendTeams
      .map((tm: any) => tm.id)
      .sort(() => Math.random() - 0.5);
    t.draft_order = order;
    t.draft_round = 1;
    t.draft_pick_index = 0;
    t.phase = "draft";
    t.registration_open = false;
    writeJson(FOOTBALL_FILE, data);
    res.json({
      ok: true,
      message: `Draft started! ${friendTeams.length} managers · ${SQUAD_SIZE} rounds · ${t.pool.length} players in pool.\nPick order (round 1): ${order.map((id: string) => teamById(t, id)?.name ?? id).join(" → ")}`,
    });
  },
);

router.post(
  "/football/admin/begin",
  requireAdmin,
  (req: Request, res: Response) => {
    const uid = String(req.body?.user_id ?? "").trim();
    const guildId = String(req.body?.guild_id ?? "").trim();
    const data = loadFootball();
    const t = data[guildId];
    if (!t) {
      res.json({ ok: false, error: "No tournament here." });
      return;
    }
    if (t.phase !== "drafted") {
      res.json({ ok: false, error: "Finish the draft first, then begin." });
      return;
    }
    const info = doBegin(t);
    writeJson(FOOTBALL_FILE, data);
    const gText = (info.groups as any[])
      .map((g: any) => `Group ${g.label}: ${(g.teams as string[]).join(", ")}`)
      .join(" | ");
    res.json({
      ok: true,
      message: `Group stage drawn! ${info.maxMd} matchdays. ${gText}`,
    });
  },
);

router.post(
  "/football/admin/simround",
  requireAdmin,
  (req: Request, res: Response) => {
    const uid = String(req.body?.user_id ?? "").trim();
    const guildId = String(req.body?.guild_id ?? "").trim();
    const data = loadFootball();
    const t = data[guildId];
    if (!t) {
      res.json({ ok: false, error: "No tournament here." });
      return;
    }
    let info: any;
    if (t.phase === "group") info = doSimGroupMatchday(t);
    else if (t.phase === "knockout") info = doSimKnockoutRound(t);
    else {
      res.json({
        ok: false,
        error: `Nothing to simulate in phase: ${t.phase}.`,
      });
      return;
    }
    writeJson(FOOTBALL_FILE, data);
    if (info.type === "champion") {
      res.json({
        ok: true,
        message: `🏆 ${info.champion} are World Cup Champions! Tournament complete. Use Next Season to continue.`,
      });
    } else if (info.type === "knockout_drawn") {
      res.json({
        ok: true,
        message: `Knockouts drawn (${info.round})! ${(info.ties || []).map((t: any) => `${t.a} vs ${t.b}`).join(" | ")}. Simulate again to play.`,
      });
    } else if (info.type === "knockout_round") {
      const lines = (info.results || [])
        .map(
          (r: any) =>
            `${r.a} ${r.ga}–${r.gb} ${r.b}${r.pens ? ` (pens ${r.pens})` : ""} → ${r.winner}`,
        )
        .join(" | ");
      res.json({
        ok: true,
        message: `${info.round}: ${lines}. Next: ${info.next}.`,
      });
    } else {
      const lines = (info.results || [])
        .map((r: any) => `[${r.group}] ${r.a} ${r.ga}–${r.gb} ${r.b}`)
        .join(" | ");
      res.json({
        ok: true,
        message:
          lines +
          (info.done
            ? " — Group stage done. Simulate again to draw knockouts."
            : ` (Matchday ${info.matchday})`),
      });
    }
  },
);

router.post(
  "/football/admin/nextseason",
  requireAdmin,
  (req: Request, res: Response) => {
    const uid = String(req.body?.user_id ?? "").trim();
    const guildId = String(req.body?.guild_id ?? "").trim();
    const data = loadFootball();
    const t = data[guildId];
    if (!t) {
      res.json({ ok: false, error: "No tournament here." });
      return;
    }
    if (t.phase !== "finished") {
      res.json({ ok: false, error: "Finish the current tournament first." });
      return;
    }
    const friendTeams = (t.teams || []).filter((tm: any) => !tm.is_bot);
    const stipend = Math.floor(STARTING_BUDGET / 2);
    for (const tm of friendTeams) {
      tm.budget = (tm.budget ?? 0) + stipend;
      tm.stats = { P: 0, W: 0, D: 0, L: 0, GF: 0, GA: 0, Pts: 0 };
    }
    const newT: any = {
      guild_id: guildId,
      phase: "drafted",
      registration_open: false,
      friend_slots: t.friend_slots,
      total_teams: t.total_teams,
      season: (t.season ?? 1) + 1,
      created_at: new Date().toISOString(),
      teams: friendTeams,
      pool: [],
      draft_order: [],
      draft_round: 0,
      draft_pick_index: 0,
      groups: {},
      group_fixtures: [],
      group_round: 0,
      knockout: [],
      knockout_round_index: 0,
      champion: null,
      market: [],
      offers: [],
    };
    finalizeDraft(newT);
    data[guildId] = newT;
    writeJson(FOOTBALL_FILE, data);
    res.json({
      ok: true,
      message: `Season ${newT.season} started! Rosters + budgets carried over (+${stipend.toLocaleString()} 💎 stipend). New bots generated. Click Begin to draw groups.`,
    });
  },
);

router.post(
  "/football/admin/reset",
  requireAdmin,
  (req: Request, res: Response) => {
    const uid = String(req.body?.user_id ?? "").trim();
    const guildId = String(req.body?.guild_id ?? "").trim();
    const data = loadFootball();
    delete data[guildId];
    writeJson(FOOTBALL_FILE, data);
    res.json({
      ok: true,
      message: "Tournament wiped. Create a new one below.",
    });
  },
);

router.post(
  "/football/admin/reopen",
  requireAdmin,
  (req: Request, res: Response) => {
    const uid = String(req.body?.user_id ?? "").trim();
    const guildId = String(req.body?.guild_id ?? "").trim();
    const data = loadFootball();
    const t = data[guildId];
    if (!t) {
      res.json({ ok: false, error: "No tournament here." });
      return;
    }
    const addSlots = Math.max(0, Number(req.body?.add_slots) || 0);
    t.registration_open = true;
    if (addSlots > 0) t.friend_slots = (t.friend_slots ?? 0) + addSlots;
    writeJson(FOOTBALL_FILE, data);
    res.json({
      ok: true,
      message: `Registration reopened. Friend slots: ${t.friend_slots}.`,
    });
  },
);

router.post(
  "/football/admin/close",
  requireAdmin,
  (req: Request, res: Response) => {
    const uid = String(req.body?.user_id ?? "").trim();
    const guildId = String(req.body?.guild_id ?? "").trim();
    const data = loadFootball();
    const t = data[guildId];
    if (!t) {
      res.json({ ok: false, error: "No tournament here." });
      return;
    }
    t.registration_open = false;
    writeJson(FOOTBALL_FILE, data);
    res.json({ ok: true, message: "Registration closed." });
  },
);

router.post(
  "/football/admin/addplayer",
  requireAdmin,
  (req: Request, res: Response) => {
    const uid = String(req.body?.user_id ?? "").trim();
    const name = String(req.body?.name ?? "")
      .trim()
      .slice(0, 40);
    const pos = String(req.body?.pos ?? "MID")
      .toUpperCase()
      .trim();
    const ovr = Math.max(10, Math.min(99, Number(req.body?.ovr) || 70));
    const age = Math.max(15, Math.min(45, Number(req.body?.age) || 24));
    if (!name) {
      res.json({ ok: false, error: "Name required." });
      return;
    }
    if (!POSITIONS.includes(pos)) {
      res.json({
        ok: false,
        error: `Position must be one of: ${POSITIONS.join(", ")}.`,
      });
      return;
    }
    const players = loadCustomPlayers();
    players.push({ name, pos, ovr, age });
    saveCustomPlayers(players);
    res.json({
      ok: true,
      message: `${name} (${pos}, OVR ${ovr}, age ${age}) added. ${players.length} total custom players.`,
    });
  },
);

router.get(
  "/football/admin/customplayers",
  requireAdmin,
  (req: Request, res: Response) => {
    const uid = String(req.query.user_id ?? "").trim();
    res.json({ ok: true, players: loadCustomPlayers() });
  },
);

router.post(
  "/football/admin/clearcustomplayers",
  requireAdmin,
  (req: Request, res: Response) => {
    const uid = String(req.body?.user_id ?? "").trim();
    saveCustomPlayers([]);
    res.json({ ok: true, message: "Custom player catalogue cleared." });
  },
);

// POST /auth/football — lightweight session resolve (kept for backwards compat)
router.post("/auth/football", (req, res) => {
  const uid = String(req.body?.user_id ?? "").trim();
  if (!uid || !/^\d+$/.test(uid)) {
    res.status(400).json({ ok: false, error: "Invalid session" });
    return;
  }
  const econ = loadEconomy();
  const user = econ[uid];
  if (!user) {
    res.status(401).json({ ok: false, error: "Unknown user." });
    return;
  }
  res.json({
    ok: true,
    user_id: uid,
    username: user.username ?? "User " + uid.slice(-4),
    balance: user.balance ?? 0,
  });
});

export default router;
