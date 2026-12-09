// Agent injected into bhd.exe (Resident Evil HD Remaster, Steam build 24426527).
// Saves and loads the game state using the game's own routines, without touching biodata.bin,
// without opening any screen and without counting as a typewriter save.
//
// SAVE: asks the game to write the current game into a scratch slot in memory (0x490b90), copies the slot
//       and puts the slot's original contents back.
// LOAD: asks the game to recreate the whole game area and hands it the saved state as it starts -- the
//       same path the Load Game menu takes, which rebuilds the character, weapon, room, enemies and items
//       from scratch. Nothing is patched on live objects.
'use strict';

const GM_PTR = ptr(0xcf2f28);          // sGameManager*
const AREA_PTR = ptr(0xd597d0);        // sArea*
const GUI_PTR = ptr(0xcf24a4);         // object the title screen resets before starting a game
const AGAME_DTI = ptr(0xcedcc8);       // aGame type
const CS_OFF = 0x5370;                 // cSaveData embedded in sGameManager
const CS_SIZE = 0xdf380;
const SLOT = 0xdf20, WORK = 0xb0, MIRROR = 0x6fa50;
const SCRATCH = 7;                     // slot used as scratch space; its original contents are always restored
const GM_STAGE = 0xe4750, GM_ROOM = 0xe4754;
const JOB_TTL = 1500;                  // ms: a request made outside normal gameplay is dropped
const AUTO_DELAY = 20;                 // frames to wait after entering a room before the automatic save

const fnGather = new NativeFunction(ptr(0x490b90), 'void', ['pointer', 'int'], 'thiscall');
const fnApply = new NativeFunction(ptr(0x48fd60), 'void', ['pointer', 'int'], 'thiscall');
const fnSetLoadGame = new NativeFunction(ptr(0x469370), 'void', ['pointer', 'int'], 'thiscall');
const fnResetGui = new NativeFunction(ptr(0x4d2660), 'void', ['pointer'], 'thiscall');
const user32 = Process.getModuleByName('user32.dll');
const GetAsyncKeyState = new NativeFunction(user32.getExportByName('GetAsyncKeyState'), 'int16', ['int']);
const GetForegroundWindow = new NativeFunction(user32.getExportByName('GetForegroundWindow'), 'pointer', []);
const GetWindowThreadProcessId = new NativeFunction(user32.getExportByName('GetWindowThreadProcessId'), 'uint32', ['pointer', 'pointer']);
const pidBuf = Memory.alloc(4);

let cfg = {save: 0x74, load: 0x75, history: [0x70, 0x71, 0x72, 0x73], autoRoom: true};
// manual: the manual save state. hist: room-start states, newest (index 0) to oldest.
const states = {manual: null, hist: []};
let histLoaded = false;   // has the trainer handed over the history stored on disk yet?
const queue = [];
let lastTick = 0, roomKey = null, autoCountdown = -1;

// File journal, flushed at every step: if the game goes down it shows exactly where.
let logFile = null;
function dbg(s) {
    if (!logFile) return;
    try { logFile.write(new Date().toISOString().substr(11, 12) + ' ' + s + '\n'); logFile.flush(); } catch (e) {}
}
Process.setExceptionHandler(d => {
    if (d.type === 'system') return false;   // ordinary C++ exceptions from other modules, handled by the game
    let bt = '';
    try { bt = Thread.backtrace(d.context, Backtracer.FUZZY).slice(0, 20).map(a => a.toString(16)).join('<'); } catch (e) {}
    dbg('EXCEPTION ' + d.type + ' at ' + d.address + ' mem=' + JSON.stringify(d.memory) + ' stack=' + bt);
    return false;
});

function gm() { return GM_PTR.readPointer(); }
function slotInfo(p) {
    return {
        stage: p.add(0xa8).readS32(), room: p.add(0xac).readS32(), cut: p.add(0xb0).readS32(),
        pos: [p.add(0x120).readFloat(), p.add(0x124).readFloat(), p.add(0x128).readFloat()],
        hp: p.add(0x134).readS32(), weapon: p.add(0xd4).readS32(), time: p.add(0xd0).readFloat(),
    };
}
function infoOf(bytes) { return slotInfo(ptr(bytes.unwrap())); }

// The gather routine writes to two copies of the slot, so the whole cSaveData block is backed up and restored.
function capture() {
    const g = gm(), cs = g.add(CS_OFF);
    const backup = cs.readByteArray(CS_SIZE);
    fnGather(cs, SCRATCH);
    const slot = cs.add(WORK + SCRATCH * SLOT);
    const info = slotInfo(slot);
    const data = slot.readByteArray(SLOT);
    cs.writeByteArray(backup);
    return {info: info, data: data};
}

// LOAD happens in two phases, because the game wipes the game data when it destroys the old game area:
//  phase 1 (here, during normal gameplay): ask the game to recreate the game area, like "quit to title and
//          come back";
//  phase 2 (first step of the new area, 0x464ee0 with state 0): apply the saved state and raise the
//          "loading game" flag, exactly what the Load Game menu leaves ready before the game starts.
let pending = null;
function requestReload(bytes) {
    const g = gm();
    pending = bytes;
    g.add(0xe477e).writeU8(1);
    const gui = GUI_PTR.readPointer();
    if (!gui.isNull()) fnResetGui(gui);
    const area = AREA_PTR.readPointer();
    const jump = new NativeFunction(area.readPointer().add(0x28).readPointer(), 'void', ['pointer', 'pointer'], 'thiscall');
    dbg('phase 1: request game area rebuild'); jump(area, AGAME_DTI);
    dbg('phase 1 ok');
}
function applyPending() {
    const bytes = pending;
    pending = null;
    const g = gm(), cs = g.add(CS_OFF);
    const backup = cs.readByteArray(CS_SIZE);
    cs.add(MIRROR + SCRATCH * SLOT).writeByteArray(bytes);
    cs.add(WORK + SCRATCH * SLOT).writeByteArray(bytes);
    dbg('phase 2: apply state'); fnApply(cs, SCRATCH);
    const info = slotInfo(cs.add(WORK + SCRATCH * SLOT));
    cs.writeByteArray(backup);
    fnSetLoadGame(g, 1);
    g.add(0xe477e).writeU8(1);
    dbg('phase 2 ok: stage ' + info.stage + ' room ' + info.room + ' weapon ' + info.weapon + ' hp ' + info.hp +
        ' | manager: stage ' + g.add(GM_STAGE).readS32() + ' room ' + g.add(GM_ROOM).readS32());
    return info;
}
// 0x464ee0: game area update (this = aGame, state at +0x458; 0 = first step, before it decides between a
// new game and a loaded game).
Interceptor.attach(ptr(0x464ee0), {
    onEnter() {
        if (!pending) return;
        try {
            if (this.context.ecx.add(0x458).readS32() !== 0) return;
            send({ev: 'applied', info: applyPending()});
        } catch (e) {
            pending = null;
            dbg('JS ERROR phase 2 ' + e + ' ' + e.stack);
            send({ev: 'error', msg: '' + e + '\n' + e.stack});
        }
    }
});

function sendHistory(reason) {
    const total = states.hist.length * SLOT;
    const blob = new Uint8Array(total);
    states.hist.forEach((b, i) => blob.set(new Uint8Array(b), i * SLOT));
    send({ev: 'history', reason: reason, items: states.hist.map(infoOf)}, total ? blob.buffer : null);
}
function saveManual() {
    const r = capture();
    states.manual = r.data;
    send({ev: 'saved', info: r.info}, r.data);
}
// Entering a room: the newest state goes in front and the others move down one position (F1->F2, F2->F3...).
function pushHistory() {
    const r = capture();
    states.hist.unshift(r.data);
    states.hist.length = Math.min(states.hist.length, cfg.history.length);
    sendHistory('new room');
}

// 0x47d6e0: door check, called every frame of normal gameplay (main thread).
// Used only as a safe point to run requests; a return value of 0 means no door transition is under way.
Interceptor.attach(ptr(0x47d6e0), {
    onLeave(ret) {
        const now = Date.now();
        lastTick = now;
        try {
            if (!histLoaded) return;      // wait for the trainer to hand over the history stored on disk
            const idle = ret.toInt32() === 0;
            const g = gm();
            const key = g.add(GM_STAGE).readS32() + '/' + g.add(GM_ROOM).readS32();
            if (key !== roomKey) {
                const first = roomKey === null;
                roomKey = key;
                // at startup: if the top of the history is already this room, keep it (it is the real room start)
                const top = states.hist.length ? infoOf(states.hist[0]) : null;
                const sameAsTop = first && top && (top.stage + '/' + top.room) === key;
                if (cfg.autoRoom && !sameAsTop) autoCountdown = AUTO_DELAY;
            }
            if (autoCountdown > 0) autoCountdown--;
            if (autoCountdown === 0 && idle && !queue.length) { autoCountdown = -1; pushHistory(); return; }

            while (queue.length && now - queue[0].ts > JOB_TTL) {
                send({ev: 'ignored', op: queue.shift().op, reason: 'not in normal gameplay (menu, pause or cutscene)'});
            }
            if (!queue.length || !idle) return;
            const job = queue.shift();
            if (job.op === 'save') {
                saveManual();
            } else if (job.op === 'load') {
                const bytes = states.manual;
                if (!bytes) { send({ev: 'ignored', op: job.op, reason: 'no manual save yet'}); return; }
                dbg('--- request: load manual');
                const info = infoOf(bytes);
                requestReload(bytes);
                autoCountdown = -1;
                roomKey = info.stage + '/' + info.room;   // the reloaded room does not create a new automatic entry
                send({ev: 'loaded', which: 'manual', info: info});   // the room history is left untouched
            } else {
                const k = job.index;
                const bytes = states.hist[k];
                if (!bytes) { send({ev: 'ignored', op: job.op, reason: 'empty history position'}); return; }
                dbg('--- request: load history ' + (k + 1));
                const info = infoOf(bytes);
                requestReload(bytes);
                autoCountdown = -1;
                roomKey = info.stage + '/' + info.room;
                // loading never changes the history: only entering a room pushes it. That way an F3 pressed
                // by accident does not erase F1 and F2.
                send({ev: 'loaded', which: 'history', index: k, info: info});
            }
        } catch (e) {
            dbg('JS ERROR ' + e + ' ' + e.stack);
            send({ev: 'error', msg: '' + e + '\n' + e.stack});
        }
    }
});

// Hotkeys: read inside the process, only while the game window is in the foreground.
const down = {};
function gameFocused() {
    const w = GetForegroundWindow();
    if (w.isNull()) return false;
    GetWindowThreadProcessId(w, pidBuf);
    return pidBuf.readU32() === Process.id;
}
function request(op, index) {
    if (Date.now() - lastTick > 500) { send({ev: 'ignored', op: op, reason: 'not in normal gameplay (menu, pause or cutscene)'}); return; }
    if (queue.length) return;            // one request at a time
    queue.push({op: op, index: index, ts: Date.now()});
}
setInterval(() => {
    const keys = [[cfg.save, 'save', 0], [cfg.load, 'load', 0]];
    cfg.history.forEach((vk, i) => keys.push([vk, 'history', i]));
    for (const [vk, op, index] of keys) {
        if (!vk) continue;
        const pressed = (GetAsyncKeyState(vk) & 0x8000) !== 0;
        if (pressed && !down[vk] && gameFocused()) request(op, index);
        down[vk] = pressed;
    }
}, 15);

function playerInfo() {
    try {
        const m = ptr(0xcf2e84).readPointer();
        if (m.isNull()) return null;
        const p = new NativeFunction(ptr(0x4ec600), 'pointer', ['pointer'], 'thiscall')(m);
        if (p.isNull()) return null;
        return {hp: p.add(0x13bc).readS32(), weapon: p.add(0x15d0).readS32(),
                pos: [p.add(0x40).readFloat().toFixed(1), p.add(0x48).readFloat().toFixed(1)]};
    } catch (e) { return null; }
}

rpc.exports = {
    configure(c) {
        cfg = Object.assign(cfg, c);
        if (c.logPath && !logFile) { logFile = new File(c.logPath, 'a'); dbg('=== agent started'); }
        return cfg;
    },
    setManual(bytes) { states.manual = new Uint8Array(bytes).buffer; return infoOf(states.manual); },
    // history stored on disk (newest first); called once at startup, even when empty
    setHistory(list) {
        states.hist = list.map(b => new Uint8Array(b).buffer).slice(0, cfg.history.length);
        histLoaded = true;
        return states.hist.map(infoOf);
    },
    trigger(op, index) { request(op, index || 0); return true; },
    // keys the game has bound to its 15 keyboard actions (Windows virtual-key codes)
    gameKeys() {
        const kb = ptr(0xd599a0).readPointer();
        const out = [];
        if (kb.isNull()) return out;
        for (let off = 0xa40; off <= 0xa78; off += 4) out.push(kb.add(off).readS32());
        return out;
    },
    status() {
        const g = gm();
        return {inGame: Date.now() - lastTick < 500, stage: g.add(GM_STAGE).readS32(), room: g.add(GM_ROOM).readS32(),
                hasManual: !!states.manual, history: states.hist.map(b => { const i = infoOf(b); return i.stage + '/' + i.room; }),
                player: playerInfo()};
    },
};
