// PCM Space Protocol — Skin Catalog (30 unique hulls, each with a unique ability)
// Each skin defines: id, name, desc, priceMb, priceCoins, hullColor, hullDark, glowColor,
// trailColor, trailEffect, badge, ability (gameplay effect), requires (unlock condition)
const SPACE_SKINS = {

  // ─── STARTER ───────────────────────────────────────────────────────────────
  default: {
    id: "default", name: "INTERCEPTOR MK-I", desc: "Standard issue interceptor hull. No frills, just work.",
    priceMb: 0, priceCoins: 0,
    hullColor: "#ff0055", hullDark: "#660022", glowColor: "#ff0055", trailColor: "#ff0055",
    trailEffect: "none", badge: "DEFAULT", requires: null,
    ability: { type: "none", name: "NO ABILITY", desc: "Baseline hull — all stats normal" }
  },

  // ─── 1,000 MB TIER ─────────────────────────────────────────────────────────
  ghost: {
    id: "ghost", name: "STEALTH GHOST", desc: "Phase-shifted hull. Occasional hits pass right through.",
    priceMb: 1000, priceCoins: 0,
    hullColor: "#0a0a2e", hullDark: "#050520", glowColor: "#00f0ff", trailColor: "#00f0ff",
    trailEffect: "mist", badge: "RARE", requires: null,
    ability: { type: "phase", name: "PHASE SHIFT", value: 0.12, desc: "12% chance to phase through any hit" }
  },
  crimson: {
    id: "crimson", name: "CRIMSON SHRIKE", desc: "Blood-red war paint. Lifesteal on every kill.",
    priceMb: 1500, priceCoins: 0,
    hullColor: "#cc1133", hullDark: "#4a0612", glowColor: "#ff3366", trailColor: "#ff3366",
    trailEffect: "afterglow", badge: "RARE", requires: null,
    ability: { type: "lifesteal", name: "LIFESTEAL", value: 0.08, desc: "Heal 8% max shield on every kill" }
  },

  // ─── 3,000–5,000 MB TIER ───────────────────────────────────────────────────
  golden: {
    id: "golden", name: "GOLDEN DRAGON", desc: "Gilded predator hull. Critical hits deal triple damage.",
    priceMb: 3000, priceCoins: 0,
    hullColor: "#ffd700", hullDark: "#8a6d0c", glowColor: "#ffe44d", trailColor: "#ffe44d",
    trailEffect: "sparkle", badge: "EPIC", requires: null,
    ability: { type: "critBoost", name: "TRI-STRIKE", value: 0.10, desc: "+10% critical chance; crits deal x3 instead of x2" }
  },
  emerald: {
    id: "emerald", name: "EMERALD VIPER", desc: "Bio-luminescent coil. Slowly regenerates shield in combat.",
    priceMb: 3500, priceCoins: 0,
    hullColor: "#34d399", hullDark: "#0c4a30", glowColor: "#6fffb0", trailColor: "#6fffb0",
    trailEffect: "afterglow", badge: "EPIC", requires: null,
    ability: { type: "regen", name: "BIO REGEN", value: 0.5, desc: "Regenerate 0.5 shield per second during combat" }
  },
  phantom: {
    id: "phantom", name: "PHANTOM WRAITH", desc: "Ethereal hull. Firing pierces through one extra enemy.",
    priceMb: 4500, priceCoins: 0,
    hullColor: "#9933ff", hullDark: "#2e0c4a", glowColor: "#cc66ff", trailColor: "#cc66ff",
    trailEffect: "mist", badge: "EPIC", requires: null,
    ability: { type: "pierce", name: "PIERCE", value: 1, desc: "Lasers pass through 1 additional enemy" }
  },
  cobalt: {
    id: "cobalt", name: "COBALT BARRACUDA", desc: "Tactical blue. Magnetic field pulls in patches 25% farther.",
    priceMb: 5000, priceCoins: 0,
    hullColor: "#3366ff", hullDark: "#0a1e66", glowColor: "#6699ff", trailColor: "#6699ff",
    trailEffect: "faint", badge: "EPIC", requires: null,
    ability: { type: "magnet", name: "EXTENDED MAGNET", value: 1.25, desc: "Magnetic pickup radius multiplied by 1.25" }
  },

  // ─── 8,000–15,000 MB TIER ──────────────────────────────────────────────────
  inferno: {
    id: "inferno", name: "INFERNO PHOENIX", desc: "Burning wings. Damages all enemies on screen for 2 sec every 30s.",
    priceMb: 8000, priceCoins: 0,
    hullColor: "#ff4400", hullDark: "#661100", glowColor: "#ffaa00", trailColor: "#ffaa00",
    trailEffect: "season", badge: "LEGENDARY", requires: null,
    ability: { type: "burnNova", name: "BURN NOVA", value: 30, desc: "Every 30s, deal 1 damage to all on-screen enemies" }
  },
  glacier: {
    id: "glacier", name: "GLACIER WARDEN", desc: "Cryo-armor. Slows any enemy that hits you by 40% for 1.5s.",
    priceMb: 9000, priceCoins: 0,
    hullColor: "#88ddff", hullDark: "#1a4a66", glowColor: "#cceeff", trailColor: "#cceeff",
    trailEffect: "faint", badge: "LEGENDARY", requires: null,
    ability: { type: "freeze", name: "CRYO RETORT", value: 0.40, desc: "Enemies that hit you are slowed 40% for 1.5s" }
  },
  obsidian: {
    id: "obsidian", name: "OBSIDIAN TITAN", desc: "Dense volcanic hull. +25 max shield, +20% damage resistance.",
    priceMb: 12000, priceCoins: 0,
    hullColor: "#222233", hullDark: "#0a0a14", glowColor: "#8888aa", trailColor: "#8888aa",
    trailEffect: "afterglow", badge: "LEGENDARY", requires: null,
    ability: { type: "fortify", name: "FORTIFY", value: 0.20, desc: "Take 20% less damage from all sources" }
  },
  volt: {
    id: "volt", name: "VOLT RAVAGER", desc: "Tesla coils. Chain lightning arcs between 3 nearest enemies on hit.",
    priceMb: 14000, priceCoins: 0,
    hullColor: "#ffee00", hullDark: "#665c00", glowColor: "#ffffff", trailColor: "#ffee00",
    trailEffect: "lightning", badge: "LEGENDARY", requires: null,
    ability: { type: "chain", name: "CHAIN LIGHTNING", value: 3, desc: "Hits arc to 3 nearest enemies for 50% damage" }
  },
  jade: {
    id: "jade", name: "JADE PHANTOM", desc: "Imperial green armor. Earn 1.5x MB from all sources.",
    priceMb: 15000, priceCoins: 0,
    hullColor: "#11aa55", hullDark: "#054a22", glowColor: "#33ff88", trailColor: "#33ff88",
    trailEffect: "afterglow", badge: "LEGENDARY", requires: null,
    ability: { type: "creditBoost", name: "DOUBLE DREDGE", value: 1.5, desc: "Earn 50% more MB from all sources" }
  },

  // ─── 20,000–40,000 MB TIER ─────────────────────────────────────────────────
  solar: {
    id: "solar", name: "SOLAR CRUSADER", desc: "Radiant energy. Every 20s grants 30s of FREE supercharge fill.",
    priceMb: 20000, priceCoins: 0,
    hullColor: "#ffaa00", hullDark: "#663300", glowColor: "#ffff44", trailColor: "#ffff44",
    trailEffect: "season", badge: "LEGENDARY", requires: null,
    ability: { type: "freeSuper", name: "SOLAR FLARE", value: 20, desc: "Every 20s, next 30s of supercharge is free (no penalty on use)" }
  },
  void: {
    id: "void", name: "VOID STALKER", desc: "Black-hole generator. Pulls enemies toward you while you stand still.",
    priceMb: 25000, priceCoins: 0,
    hullColor: "#1a0033", hullDark: "#000010", glowColor: "#aa00ff", trailColor: "#aa00ff",
    trailEffect: "mist", badge: "LEGENDARY", requires: null,
    ability: { type: "blackhole", name: "GRAVITY WELL", value: 80, desc: "While idle, pull enemies within 80px toward you" }
  },
  mirage: {
    id: "mirage", name: "MIRAGE DUPLICANT", desc: "Holographic decoy. Every 25s spawns a phantom that distracts enemies.",
    priceMb: 30000, priceCoins: 0,
    hullColor: "#ffccdd", hullDark: "#664455", glowColor: "#ffaacc", trailColor: "#ffaacc",
    trailEffect: "rainbow", badge: "LEGENDARY", requires: null,
    ability: { type: "decoy", name: "HOLOGRAM", value: 25, desc: "Every 25s, spawn a decoy that absorbs 1 hit" }
  },
  quantum: {
    id: "quantum", name: "QUANTUM SHIFT", desc: "Dimensional slip. On death, 30% chance to revive with full shield.",
    priceMb: 40000, priceCoins: 0,
    hullColor: "#00ffee", hullDark: "#004a44", glowColor: "#88ffff", trailColor: "#88ffff",
    trailEffect: "rainbow", badge: "LEGENDARY", requires: null,
    ability: { type: "revive", name: "QUANTUM REWIND", value: 0.30, desc: "30% chance to fully restore shield on death (once per run)" }
  },

  // ─── COIN TIER (PCM diamonds) ──────────────────────────────────────────────
  omega: {
    id: "omega", name: "OMEGA PREDATOR", desc: "Top-tier omega alloy. Doubles the effect of all other abilities.",
    priceMb: 0, priceCoins: 2,
    hullColor: "#ffffff", hullDark: "#888888", glowColor: "#ffdd00", trailColor: "#ffdd00",
    trailEffect: "season", badge: "LEGENDARY", requires: null,
    ability: { type: "omegaBoost", name: "OMEGA AMPLIFIER", value: 2, desc: "Doubles the magnitude of all skin abilities (this is passive)" }
  },
  sapphire: {
    id: "sapphire", name: "SAPPHIRE SOVEREIGN", desc: "Royal blue plating. +5% MB on every hit, stacks with combo.",
    priceMb: 0, priceCoins: 1,
    hullColor: "#0033cc", hullDark: "#001144", glowColor: "#4488ff", trailColor: "#4488ff",
    trailEffect: "faint", badge: "VIP", requires: null,
    ability: { type: "comboBoost", name: "SOVEREIGN STACK", value: 0.05, desc: "+5% MB per current combo tier" }
  },
  ruby: {
    id: "ruby", name: "RUBY RAVEN", desc: "Crimson plating. Killing an enemy grants +1 supercharge instantly.",
    priceMb: 0, priceCoins: 1,
    hullColor: "#cc0022", hullDark: "#44000a", glowColor: "#ff4455", trailColor: "#ff4455",
    trailEffect: "sparkle", badge: "VIP", requires: null,
    ability: { type: "killCharge", name: "BLOOD QUOTA", value: 1, desc: "Each kill grants +1 supercharge (max cap respected)" }
  },

  // ─── PRESTIGE-GATED ────────────────────────────────────────────────────────
  nebula: {
    id: "nebula", name: "NEBULA WEAVER", desc: "Stardust hull. Spawns 3 homing missiles every 15 seconds.",
    priceMb: 0, priceCoins: 0,
    hullColor: "#ff66cc", hullDark: "#441133", glowColor: "#ffaaee", trailColor: "#ffaaee",
    trailEffect: "rainbow", badge: "LEGENDARY", requires: { prestige: 1 },
    ability: { type: "homing", name: "STARFIRE SALVO", value: 15, desc: "Every 15s, fire 3 homing missiles at nearest enemies" }
  },
  eclipse: {
    id: "eclipse", name: "ECLIPSE OVERLORD", desc: "Coronal mass ejection. +50% damage to bosses, +30% damage to elites.",
    priceMb: 0, priceCoins: 0,
    hullColor: "#ff2200", hullDark: "#1a0000", glowColor: "#ffaa00", trailColor: "#ffaa00",
    trailEffect: "season", badge: "LEGENDARY", requires: { prestige: 2 },
    ability: { type: "bossBoost", name: "CORONAL STRIKE", value: 0.50, desc: "+50% damage vs bosses, +30% vs elites" }
  },
  celestial: {
    id: "celestial", name: "CELESTIAL DRAGON", desc: "Cosmic armor. +1 life (extra continue) per run.",
    priceMb: 0, priceCoins: 0,
    hullColor: "#ffdd00", hullDark: "#886600", glowColor: "#ffffff", trailColor: "#ffffff",
    trailEffect: "season", badge: "LEGENDARY", requires: { prestige: 3 },
    ability: { type: "extraLife", name: "GUARDIAN ANGEL", value: 1, desc: "Start each run with 1 extra life (continue on death)" }
  },
  abyss: {
    id: "abyss", name: "ABYSSAL LEVIATHAN", desc: "Deep-sea plating. While shield is above 80%, fire rate is doubled.",
    priceMb: 0, priceCoins: 0,
    hullColor: "#001144", hullDark: "#000010", glowColor: "#0066ff", trailColor: "#0066ff",
    trailEffect: "mist", badge: "LEGENDARY", requires: { prestige: 4 },
    ability: { type: "highHealthBoost", name: "TIDAL FURY", value: 2, desc: "Above 80% shield: fire rate doubled" }
  },
  storm: {
    id: "storm", name: "STORM CALLER", desc: "Tempest armor. Every 5s, lightning strikes a random enemy for 5 damage.",
    priceMb: 0, priceCoins: 0,
    hullColor: "#aaaaff", hullDark: "#222266", glowColor: "#ffffff", trailColor: "#aaaaff",
    trailEffect: "lightning", badge: "LEGENDARY", requires: { prestige: 5 },
    ability: { type: "lightningStrike", name: "TEMPEST", value: 5, desc: "Every 5s, strike a random enemy for 5 damage" }
  },

  // ─── LEVEL-GATED ──────────────────────────────────────────────────────────
  dawn: {
    id: "dawn", name: "DAWN BREAKER", desc: "Solar plates. +10% MB earned at the start of every run.",
    priceMb: 0, priceCoins: 0,
    hullColor: "#ffcc00", hullDark: "#664400", glowColor: "#ffffee", trailColor: "#ffffee",
    trailEffect: "sparkle", badge: "RARE", requires: { level: 5 },
    ability: { type: "runStartBoost", name: "MORNING LIGHT", value: 0.10, desc: "+10% MB at start of every run" }
  },
  dusk: {
    id: "dusk", name: "DUSK HUNTER", desc: "Twilight plating. Visibility range +20% (see enemies off-screen).",
    priceMb: 0, priceCoins: 0,
    hullColor: "#cc6600", hullDark: "#4a2200", glowColor: "#ffaa44", trailColor: "#ffaa44",
    trailEffect: "afterglow", badge: "RARE", requires: { level: 8 },
    ability: { type: "vision", name: "NIGHT VISION", value: 0.20, desc: "+20% off-screen enemy warning" }
  },
  typhoon: {
    id: "typhoon", name: "TYPHOON MAW", desc: "Cyclone plating. While in a combo of x3+, lasers are 30% faster.",
    priceMb: 0, priceCoins: 0,
    hullColor: "#445566", hullDark: "#112233", glowColor: "#aabbcc", trailColor: "#aabbcc",
    trailEffect: "lightning", badge: "EPIC", requires: { level: 10 },
    ability: { type: "comboFireRate", name: "EYE OF STORM", value: 0.30, desc: "At x3+ combo, lasers fire 30% faster" }
  },

  // ─── ACHIEVEMENT-LINKED ────────────────────────────────────────────────────
  omega_x: {
    id: "omega_x", name: "OMEGA-X", desc: "Encrypted tier-X omega. Earned by reaching highscore 50k.",
    priceMb: 0, priceCoins: 5,
    hullColor: "#dd00ff", hullDark: "#440055", glowColor: "#ff88ff", trailColor: "#ff88ff",
    trailEffect: "rainbow", badge: "LEGENDARY", requires: { highscore: 50000 },
    ability: { type: "allStats", name: "OMEGA-X PROTOCOL", value: 1.10, desc: "+10% to ALL positive effects (credit, damage, crit, regen)" }
  },

  // ─── SEASON PASS EXCLUSIVE ─────────────────────────────────────────────────
  season: {
    id: "season", name: "SEASON PASS HULL", desc: "Exclusive gold seasonal hull. +15% prestige points earned.",
    priceMb: 0, priceCoins: 3,
    hullColor: "#ffd700", hullDark: "#b8960c", glowColor: "#ffe44d", trailColor: "#ffe44d",
    trailEffect: "season", badge: "SEASON", requires: { seasonLevel: 5 },
    ability: { type: "prestigeBoost", name: "SEASONAL FAVOR", value: 0.15, desc: "+15% prestige points gained from runs" }
  },

  // ─── NEW: TIER-EXPANSION 2026 ──────────────────────────────────────────────
  archon: {
    id: "archon", name: "ARCHON SENTINEL", desc: "Platinum warlord. +1 simultaneous turret slot.",
    priceMb: 50000, priceCoins: 0,
    hullColor: "#ddeeff", hullDark: "#445566", glowColor: "#ffffff", trailColor: "#ddeeff",
    trailEffect: "season", badge: "LEGENDARY", requires: null,
    ability: { type: "turretSlot", name: "WARLORD", value: 1, desc: "+1 extra auto-turret (stacks with upgrade)" }
  },
  pulsar: {
    id: "pulsar", name: "PULSAR STORM", desc: "Magnetic hull. Powerups last 50% longer.",
    priceMb: 0, priceCoins: 2,
    hullColor: "#ff00ff", hullDark: "#440044", glowColor: "#ff88ff", trailColor: "#ff88ff",
    trailEffect: "rainbow", badge: "LEGENDARY", requires: { level: 12 },
    ability: { type: "powerupBoost", name: "EXTENDED PULSE", value: 1.5, desc: "All powerup durations ×1.5" }
  },
  azurium: {
    id: "azurium", name: "AZURIUM PHANTOM", desc: "Mythic alien alloy. Once per run, on death, time freezes for 3s.",
    priceMb: 0, priceCoins: 4,
    hullColor: "#00ffaa", hullDark: "#005544", glowColor: "#88ffee", trailColor: "#88ffee",
    trailEffect: "season", badge: "LEGENDARY", requires: { prestige: 6 },
    ability: { type: "timeFreeze", name: "CHRONO STASIS", value: 3, desc: "Once per run, on death, freeze all enemies for 3s while you revive" }
  }
};

// Skin trail effects (visual only — no gameplay impact)
const SKIN_EFFECTS = {
  none: function() { /* no trail */ },
  faint: function(ctx, x, y, color) {
    ctx.save();
    ctx.globalAlpha = 0.15;
    ctx.fillStyle = color;
    ctx.fillRect(x - 2, y, 4, 8);
    ctx.restore();
  },
  sparkle: function(ctx, x, y, color) {
    if (Math.random() > 0.5) {
      ctx.save();
      ctx.globalAlpha = 0.6 + Math.random() * 0.4;
      ctx.fillStyle = "#ffffff";
      ctx.beginPath();
      ctx.arc(x + (Math.random() - 0.5) * 20, y + Math.random() * 10, 1 + Math.random() * 2, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }
  },
  afterglow: function(ctx, x, y, color) {
    ctx.save();
    ctx.globalAlpha = 0.3;
    ctx.fillStyle = color;
    ctx.fillRect(x - 4, y, 8, 12);
    ctx.restore();
  },
  mist: function(ctx, x, y, color) {
    ctx.save();
    ctx.globalAlpha = 0.2;
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(x, y + 5, 8 + Math.random() * 4, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  },
  lightning: function(ctx, x, y, color) {
    if (Math.random() > 0.7) {
      ctx.save();
      ctx.globalAlpha = 0.5;
      ctx.strokeStyle = color;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(x + (Math.random() - 0.5) * 10, y);
      ctx.lineTo(x + (Math.random() - 0.5) * 5, y + 10);
      ctx.stroke();
      ctx.restore();
    }
  },
  rainbow: function(ctx, x, y, color) {
    const rainbowColors = ["#ff0000", "#ff8800", "#ffff00", "#00ff00", "#0088ff", "#8800ff"];
    const c = rainbowColors[Math.floor(Date.now() / 200) % rainbowColors.length];
    ctx.save();
    ctx.globalAlpha = 0.4;
    ctx.fillStyle = c;
    ctx.fillRect(x - 3, y, 6, 10);
    ctx.restore();
  },
  season: function(ctx, x, y, color) {
    ctx.save();
    ctx.globalAlpha = 0.3;
    ctx.fillStyle = "#ffd700";
    ctx.fillRect(x - 5, y - 3, 10, 14);
    ctx.restore();
    if (Math.random() > 0.6) {
      ctx.save();
      ctx.globalAlpha = 0.8;
      ctx.fillStyle = "#ffffff";
      ctx.font = "10px sans-serif";
      ctx.textAlign = "center";
      ctx.fillText("+", x, y - 5);
      ctx.restore();
    }
  }
};

// Expose to window for cross-script access
window.SPACE_SKINS = SPACE_SKINS;
window.SKIN_EFFECTS = SKIN_EFFECTS;

// Helper: total skin count for UI
window.SKIN_COUNT = Object.keys(SPACE_SKINS).length;
