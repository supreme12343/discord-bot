/* ============================================================
   PCM SPACE PROTOCOL - SAVE DATA MODULE (API-BACKED)
   ------------------------------------------------------------
   Replaces localStorage with server-side API calls so progress
   persists across devices and survives browser clears.

   API endpoints (relative to the page origin):
     GET  /api/spacegame/save?user_id=<id>
     POST /api/spacegame/save
           Body: { user_id, save }
     POST /api/spacegame/reset
           Body: { user_id }
     GET  /api/spacegame/highscore?user_id=<id>
     POST /api/spacegame/highscore
           Body: { user_id, value }
     POST /api/spacegame/convert
           Body: { user_id, direction, amount }
           direction: "mb_to_coin" (20 MB = 1 PCM) or "coin_to_mb" (1 PCM = 20 MB)
=========================================================== */

const SPACEGAME_SAVE_KEY = "pcm_space_save_v1";
const SPACEGAME_HIGHSCORE_KEY = "pcm_space_highscore";

const CONVERSION_RATE = 20; // 20 MB = 1 PCM coin

function _getUserId(){
    const params = new URLSearchParams(window.location.search);
    const uid = params.get("user_id");
    if(uid) return uid;
    try{
        const raw = localStorage.getItem("pcm_session_v1");
        if(raw){
            const s = JSON.parse(raw);
            if(s && s.user_id) return s.user_id;
        }
    }catch(e){}
    return null;
}
window.DarknetData_getUserId = _getUserId;

async function _apiGet(path){
    const uid = _getUserId();
    if(!uid) return null;
    const url = path + "?user_id=" + encodeURIComponent(uid);
    try{
        const r = await fetch(url, { credentials: "same-origin" });
        if(!r.ok) return null;
        const d = await r.json();
        return d && d.ok ? d.data : null;
    }catch(e){
        console.warn("[SPACE] API GET failed:", path, e);
        return null;
    }
}

async function _apiPost(path, body){
    try{
        const r = await fetch(path, {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            credentials: "same-origin",
            body: JSON.stringify(body)
        });
        if(!r.ok) return null;
        const d = await r.json();
        return d && d.ok;
    }catch(e){
        console.warn("[SPACE] API POST failed:", path, e);
        return false;
    }
}

function defaultSave(){
    return {
        credits: 150,
        difficulty: 1,
        upgrades: { integrity: 0, shieldWidth: 0, speed: 0, superCharge: 0, turretStart: 0, shieldGen: 0, magneticField: 0, critHack: 0 },
        prestige: { level: 0, points: 0 },
        pcmCoins: 0,
        skinId: "default",
        equippedSkin: "default",
        dailyBonusStreak: 0,
        dailyBonusLastClaim: null,
        missions: { active: [], completed: [] },
        achievements: {},
        totalRecovered: 0,
        totalBossKills: 0,
        totalPowerups: 0,
        totalSupercharges: 0,
        levelsReached: 1
    };
}

async function loadSave(){
    const remote = await _apiGet("/api/spacegame/save");
    if(remote && typeof remote === "object"){
        const d = defaultSave();
        remote.upgrades = Object.assign(d.upgrades, remote.upgrades || {});
        remote.prestige = Object.assign(d.prestige, remote.prestige || {});
        remote.difficulty = remote.difficulty !== undefined ? remote.difficulty : 1;
        remote.credits = remote.credits !== undefined ? remote.credits : 150;
        remote.pcmCoins = remote.pcmCoins || 0;
        remote.skinId = remote.skinId || "default";
        remote.equippedSkin = remote.equippedSkin || "default";
        remote.dailyBonusStreak = remote.dailyBonusStreak || 0;
        remote.dailyBonusLastClaim = remote.dailyBonusLastClaim || null;
        remote.missions = remote.missions || { active: [], completed: [] };
        remote.achievements = remote.achievements || {};
        remote.totalRecovered = remote.totalRecovered || 0;
        remote.totalBossKills = remote.totalBossKills || 0;
        remote.totalPowerups = remote.totalPowerups || 0;
        remote.totalSupercharges = remote.totalSupercharges || 0;
        remote.levelsReached = remote.levelsReached || 1;
        return remote;
    }
    try{
        const raw = localStorage.getItem(SPACEGAME_SAVE_KEY);
        if(raw){
            const parsed = JSON.parse(raw);
            if(parsed && typeof parsed === "object"){
                const d = defaultSave();
                parsed.upgrades = Object.assign(d.upgrades, parsed.upgrades || {});
                parsed.prestige = Object.assign(d.prestige, parsed.prestige || {});
                parsed.difficulty = parsed.difficulty !== undefined ? parsed.difficulty : 1;
                parsed.credits = parsed.credits !== undefined ? parsed.credits : 150;
                parsed.pcmCoins = parsed.pcmCoins || 0;
                parsed.skinId = parsed.skinId || "default";
                parsed.equippedSkin = parsed.equippedSkin || "default";
                parsed.dailyBonusStreak = parsed.dailyBonusStreak || 0;
                parsed.dailyBonusLastClaim = parsed.dailyBonusLastClaim || null;
                parsed.missions = parsed.missions || { active: [], completed: [] };
                parsed.achievements = parsed.achievements || {};
                parsed.totalRecovered = parsed.totalRecovered || 0;
                parsed.totalBossKills = parsed.totalBossKills || 0;
                parsed.totalPowerups = parsed.totalPowerups || 0;
                parsed.totalSupercharges = parsed.totalSupercharges || 0;
                parsed.levelsReached = parsed.levelsReached || 1;
                return parsed;
            }
        }
    }catch(e){
        console.warn("[SPACE] localStorage fallback failed:", e);
    }
    return defaultSave();
}

async function saveGame(save){
    const uid = _getUserId();
    if(uid){
        const ok = await _apiPost("/api/spacegame/save", { user_id: uid, save });
        if(ok) return true;
    }
    try{
        localStorage.setItem(SPACEGAME_SAVE_KEY, JSON.stringify(save));
        return true;
    }catch(e){
        console.warn("[SPACE] Save failed:", e);
        return false;
    }
}

async function resetSave(){
    const uid = _getUserId();
    if(uid){
        await _apiPost("/api/spacegame/reset", { user_id: uid });
    }
    try{ localStorage.removeItem(SPACEGAME_SAVE_KEY); }catch(e){}
    return defaultSave();
}

async function loadHighscore(){
    const remote = await _apiGet("/api/spacegame/highscore");
    if(remote !== null) return remote;
    try{ return parseInt(localStorage.getItem(SPACEGAME_HIGHSCORE_KEY)) || 0; }
    catch(e){ return 0; }
}

async function saveHighscore(value){
    const uid = _getUserId();
    if(uid){
        await _apiPost("/api/spacegame/highscore", { user_id: uid, value });
    }
    try{ localStorage.setItem(SPACEGAME_HIGHSCORE_KEY, value); }
    catch(e){ console.warn("[SPACE] Highscore save failed:", e); }
}

// Currency conversion: 20 MB = 1 PCM coin
async function convertCurrency(direction, amount){
    const uid = _getUserId();
    if(!uid) return null;
    const ok = await _apiPost("/api/spacegame/convert", { user_id: uid, direction, amount });
    if(!ok) return null;
    // Reload save to get updated balances
    return await loadSave();
}

window.DarknetData = {
    KEY: SPACEGAME_SAVE_KEY,
    HIGHSCORE_KEY: SPACEGAME_HIGHSCORE_KEY,
    CONVERSION_RATE: CONVERSION_RATE,
    defaultSave: defaultSave,
    load: loadSave,
    save: saveGame,
    reset: resetSave,
    loadHighscore: loadHighscore,
    saveHighscore: saveHighscore,
    convertCurrency: convertCurrency,
    getUserId: _getUserId
};
