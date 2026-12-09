"""Save-state trainer for Resident Evil HD Remaster (Steam, build 24426527).

Normal use:  start-trainer.bat   (or: python trainer.py)
Demo:        python trainer.py --demo
Testing:     python trainer.py --auto "save;5;load;12;history=2;12"

In a terminal it shows a fixed panel with the stored states (no scrolling). Every event is also written to
trainer.log. With --auto, or when the output is not a terminal, it prints line by line instead.
"""
import json
import os
import sys
import time

import frida

HERE = os.path.dirname(os.path.abspath(__file__))
STATES = os.path.join(HERE, "states")
CONFIG = os.path.join(HERE, "config.json")
LOGFILE = os.path.join(HERE, "trainer.log")
PROCESS = "bhd.exe"
STEAM_URL = "steam://rungameid/304240"
SLOT = 0xDF20

# first bytes of the functions the agent uses; if they do not match, the game was updated and the trainer
# must not act
SIGNATURES = {
    0x47D6E0: "558bec83e4f083ec388bc15657894424",
    0x490B90: "558bec83e4f083ec288bc1568b35f473",
    0x48FD60: "515355568b742414578bf969ce20df00",
    0x464EE0: "83ec4456578bf98b8f5804000081f9f4",
}
VK = {"F%d" % i: 0x6F + i for i in range(1, 13)}
VK.update({"INSERT": 0x2D, "HOME": 0x24, "END": 0x23, "PAGEUP": 0x21, "PAGEDOWN": 0x22, "PAUSE": 0x13, "": 0})
VK_NAME = {v: k for k, v in VK.items() if k}
DEFAULT = {
    "room_history": ["F1", "F2", "F3", "F4"],
    "save": "F5",
    "load": "F6",
    "auto_save_on_room_change": True,
}

# ------------------------------------------------------------------------------------------------ panel
PANEL = {"on": False, "keys": [], "save": "", "load": "", "hist": [], "manual": None,
         "event": "", "notice": "", "status": "starting...", "mark": None}

# ANSI colors
R, B, DIM = "\x1b[0m", "\x1b[1m", "\x1b[90m"
RED, GREEN, YELLOW, CYAN, WHITE = "\x1b[91m", "\x1b[92m", "\x1b[93m", "\x1b[96m", "\x1b[97m"
BADGE, BADGE_ON, TITLE = "\x1b[48;5;238m\x1b[97m", "\x1b[48;5;28m\x1b[97m", "\x1b[48;5;88m\x1b[97m"
WIDTH = 66


def clock(seconds):
    s = int(seconds)
    return "%d:%02d:%02d" % (s // 3600, s // 60 % 60, s % 60)


def describe(it):
    return "stage %d  room %-3d  time %s  hp %d" % (it["stage"], it["room"], clock(it["time"]), it["hp"])


def row(key, it, highlight=False, loaded=False):
    badge = "%s %-3s%s" % (BADGE_ON if loaded else BADGE, key, R)
    if not it:
        return "   %s  %s(empty)%s" % (badge, DIM, R)
    tone = WHITE + B if highlight else R
    text = "%sStage %d%s %s·%s %sRoom %-3d%s" % (tone, it["stage"], R, DIM, R, tone, it["room"], R)
    extra = "   %stime%s %s%s%s   %shp%s %s%d%s" % (DIM, R, CYAN, clock(it["time"]), R, DIM, R, GREEN, it["hp"], R)
    mark = "   %s◄ loaded%s" % (GREEN, R) if loaded else ""
    return "   %s  %s%s%s" % (badge, text, extra, mark)


def event_color(text):
    if "ERROR" in text or "WARNING" in text:
        return RED
    if "LOADED" in text:
        return GREEN
    if "SAVED" in text:
        return YELLOW
    if "ignored" in text:
        return DIM
    return CYAN


def render():
    if not PANEL["on"]:
        return
    status = PANEL["status"]
    dot = GREEN if status == "active" else RED if status in ("ERROR", "closed") else YELLOW
    title = "  RESIDENT EVIL HD  ·  SAVE STATE"
    right = "● %s  " % status
    pad = " " * max(1, WIDTH - len(title) - len(right))
    lines = ["",
             " %s%s%s%s%s%s%s" % (TITLE, B, title, pad, dot, right.replace("●", "●" + WHITE), R),
             "",
             "  %s%sROOM STARTS%s  %snewest first%s" % (B, YELLOW, R, DIM, R)]
    for i, key in enumerate(PANEL["keys"]):
        it = PANEL["hist"][i] if i < len(PANEL["hist"]) else None
        lines.append(row(key, it, highlight=(i == 0), loaded=(PANEL["mark"] == key and it is not None)))
    lines += ["",
              "  %s%sMANUAL SAVE%s  %s%s saves · %s loads%s" % (B, YELLOW, R, DIM, PANEL["save"], PANEL["load"], R),
              row(PANEL["load"], PANEL["manual"], loaded=(PANEL["mark"] == "manual" and PANEL["manual"] is not None)),
              "",
              "  %s%sLAST EVENT%s" % (B, YELLOW, R)]
    ev = PANEL["event"]
    if ev:
        stamp, _, text = ev.partition(" ")
        lines.append("   %s%s%s  %s%s%s" % (DIM, stamp.strip("[]"), R, event_color(text), text, R))
    else:
        lines.append("   %s-%s" % (DIM, R))
    if PANEL["notice"]:
        lines += ["", "  %s%s%s" % (RED, PANEL["notice"], R)]
    lines += ["", "  %sClose the game to stop the trainer.%s" % (DIM, R)]
    # move the cursor home, redraw and clear whatever is left: nothing scrolls
    sys.stdout.write("\x1b[H" + "".join(l + "\x1b[K\n" for l in lines) + "\x1b[J")
    sys.stdout.flush()


def log(text):
    stamp = time.strftime("[%H:%M:%S]")
    try:
        with open(LOGFILE, "a", encoding="utf-8") as f:
            f.write("%s %s %s\n" % (time.strftime("%Y-%m-%d"), stamp, text))
    except OSError:
        pass
    if PANEL["on"]:
        PANEL["event"] = "%s %s" % (stamp, text)
        render()
    else:
        print(stamp, text, flush=True)


def log_history(reason):
    """In line-by-line mode, list the history; in the panel it is always visible."""
    if PANEL["on"]:
        log("room history updated (%s)" % reason)
        return
    log("room history (%s):" % reason)
    if not PANEL["hist"]:
        log("  (empty)")
    for key, it in zip(PANEL["keys"], PANEL["hist"]):
        log("  %-3s %s" % (key, describe(it)))


# ------------------------------------------------------------------------------------------------ files
def load_config():
    cfg = dict(DEFAULT)
    if os.path.exists(CONFIG):
        try:
            stored = json.load(open(CONFIG, encoding="utf-8-sig"))
        except ValueError:
            stored = {}
        cfg.update({k: v for k, v in stored.items() if k in DEFAULT})
    json.dump(cfg, open(CONFIG, "w", encoding="utf-8"), indent=2)
    return cfg


def hist_path(i):
    return os.path.join(STATES, "room%d.bin" % (i + 1))


def read_state(path):
    if os.path.exists(path) and os.path.getsize(path) == SLOT:
        return open(path, "rb").read()
    return None


def load_history(depth):
    out = []
    for i in range(depth):
        data = read_state(hist_path(i))
        if data is None:
            break
        out.append(data)
    return out


def write_history(blob, count, depth):
    for i in range(max(depth, 12)):
        path = hist_path(i)
        if i < count:
            open(path, "wb").write(blob[i * SLOT:(i + 1) * SLOT])
        elif os.path.exists(path):
            os.remove(path)


# ------------------------------------------------------------------------------------------------- game
def attach():
    launched = False
    while True:
        try:
            return frida.attach(PROCESS)
        except frida.ProcessNotFoundError:
            if not launched:
                PANEL["status"] = "waiting for the game..."
                log("game not running; starting it through Steam...")
                os.startfile(STEAM_URL)
                launched = True
            time.sleep(2)


def check_version(session):
    """Wait for the game code to be ready in memory and check that it is the known build."""
    probe = session.create_script(
        "rpc.exports={r(a,n){try{return Array.from(new Uint8Array(ptr(a).readByteArray(n)))}catch(e){return null}}}")
    probe.load()
    deadline = time.time() + 90
    ok = False
    while time.time() < deadline and not ok:
        ok = True
        for addr, sig in SIGNATURES.items():
            got = probe.exports_sync.r(addr, len(sig) // 2)
            if got is None or bytes(got).hex() != sig:
                ok = False
        if not ok:
            time.sleep(2)
    probe.unload()
    return ok


def main():
    auto = sys.argv[sys.argv.index("--auto") + 1].split(";") if "--auto" in sys.argv else None
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
    cfg = load_config()
    hist_keys = [k.upper() for k in cfg["room_history"]]
    depth = len(hist_keys)
    PANEL.update(keys=hist_keys, save=cfg["save"].upper(), load=cfg["load"].upper())
    if auto is None and sys.stdout.isatty():
        os.system("")                    # turns on ANSI escape sequences in the Windows console
        sys.stdout.write("\x1b[2J\x1b[?25l")
        PANEL["on"] = True
        render()
    os.makedirs(STATES, exist_ok=True)

    if "--demo" in sys.argv:             # show the panel with sample data, without starting the game
        PANEL.update(status="active", mark="F2", manual={"stage": 1, "room": 5, "time": 2050, "hp": 432},
                     hist=[{"stage": 1, "room": 3, "time": 2026, "hp": 960}, {"stage": 1, "room": 18, "time": 2176, "hp": 960},
                           {"stage": 1, "room": 5, "time": 1990, "hp": 960}])
        PANEL["event"] = "%s LOADED F2 - stage 1 room 18" % time.strftime("[%H:%M:%S]")
        render()
        input("\n  (demo) press Enter to close ")
        sys.stdout.write("\x1b[?25h")
        return 0

    session = attach()
    PANEL["status"] = "checking game version..."
    render()
    if not check_version(session):
        PANEL["status"] = "ERROR"
        log("ERROR: the game code is not the known build (game updated?). Nothing was changed.")
        return 1
    alive = {"v": True}
    session.on("detached", lambda *a: alive.update(v=False))
    script = session.create_script(open(os.path.join(HERE, "agent.js"), encoding="utf-8").read())

    def on_message(msg, data):
        if msg["type"] != "send":
            log("AGENT ERROR: %s" % msg.get("description"))
            return
        p = msg["payload"]
        ev = p.get("ev")
        if ev == "saved":
            open(os.path.join(STATES, "manual.bin"), "wb").write(data)
            PANEL["manual"] = p["info"]
            log("SAVED (manual) - stage %d room %d" % (p["info"]["stage"], p["info"]["room"]))
        elif ev == "history":
            write_history(data or b"", len(p["items"]), depth)
            PANEL["hist"] = p["items"]
            PANEL["mark"] = None                     # entered a new room: no state is "loaded" any more
            log_history(p["reason"])
        elif ev == "loaded":
            i = p["info"]
            name = "LOADED manual save" if p["which"] == "manual" else "LOADED %s" % hist_keys[p["index"]]
            PANEL["mark"] = "manual" if p["which"] == "manual" else hist_keys[p["index"]]
            log("%s - stage %d room %d" % (name, i["stage"], i["room"]))
        elif ev == "applied":
            pass
        elif ev == "ignored":
            log("request ignored: %s" % p["reason"])
        else:
            log("agent: %s" % json.dumps(p))

    script.on("message", on_message)
    script.load()
    api = script.exports_sync
    api.configure({
        "save": VK[cfg["save"].upper()], "load": VK[cfg["load"].upper()],
        "history": [VK[k] for k in hist_keys],
        "autoRoom": bool(cfg["auto_save_on_room_change"]),
        "logPath": os.path.join(HERE, "agent.log"),
    })
    manual = read_state(os.path.join(STATES, "manual.bin"))
    if manual:
        PANEL["manual"] = api.set_manual(list(manual))
    PANEL["hist"] = api.set_history([list(b) for b in load_history(depth)])

    used = set(api.game_keys())
    mine = {VK[cfg["save"].upper()], VK[cfg["load"].upper()]} | {VK[k] for k in hist_keys}
    clash = sorted(VK_NAME.get(v, hex(v)) for v in used & mine)
    if clash:
        PANEL["notice"] = "WARNING: the game binds %s to keyboard actions; those keys trigger both." % ", ".join(clash)
    PANEL["status"] = "active"
    if PANEL["on"]:
        log("trainer started")
    else:
        log("trainer active.  %s = back to room start (%s = newest) | %s = manual save | %s = manual load" % (
            "/".join(hist_keys), hist_keys[0], PANEL["save"], PANEL["load"]))
        log(PANEL["notice"] or "no trainer key is bound to a keyboard action in the game.")
        log_history("stored on disk")
        log("manual save: %s" % (describe(PANEL["manual"]) if PANEL["manual"] else "(none)"))
    try:
        if auto:
            for step in auto:
                if step.replace(".", "").isdigit():
                    time.sleep(float(step))
                elif step.startswith("history="):
                    api.trigger("history", int(step[8:]) - 1)
                    time.sleep(0.5)
                else:
                    api.trigger(step, 0)
                    time.sleep(0.5)
                log("status: %s" % json.dumps(api.status()))
        else:
            while alive["v"]:
                time.sleep(0.3)
            PANEL["status"] = "closed"
            log("game closed; trainer stopped.")
    except KeyboardInterrupt:
        pass
    finally:
        try:
            session.detach()
        except Exception:
            pass
        if PANEL["on"]:
            sys.stdout.write("\x1b[?25h")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
