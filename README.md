# Save-state trainer — Resident Evil HD Remaster

Hotkey save states for **Resident Evil HD Remaster** on PC (Steam), built for recording walkthroughs: make
a mistake in a room, press a key and you are back at the start of it — or up to four rooms back.

- Nothing shows up on the game screen.
- It does not use the typewriter, does not spend ink ribbons and does not count as an official save.
- The game's save file (`biodata.bin`) is never modified.

> Works only with Steam **build 24426527** (32-bit `bhd.exe`). If the game is updated, the trainer detects
> that the code changed and refuses to act.

## Keys

| Key | Action |
|---|---|
| **F1** | Back to the start of the current room |
| **F2 · F3 · F4** | Back to the start of the previous rooms, newest to oldest |
| **F5** | Save a manual state |
| **F6** | Load the manual state |

Keys are read only while the game window has focus and during normal gameplay; in a menu, on pause or in
a cutscene the request is ignored.

### Room history

Every time you enter a room the trainer stores the complete game state (inventory, health, weapon, killed
enemies, doors, play time) and pushes the history down: F3 → F4, F2 → F3, F1 → F2, new room into F1.

Loading **never changes** the history — only entering a room pushes it. An F3 pressed by accident does not
erase F1 and F2. After going back in time and playing on, the positions right behind F1 may point to a
later moment of the game; the panel shows the play time of each position.

In rooms that open with a cutscene, the state is stored when control returns to the player.

## Installation

1. Have the game installed through Steam, and [Python](https://www.python.org/downloads/) 3.11 or newer
   installed with **Add python.exe to PATH** checked.
2. Download or clone this repository into any folder.
3. Open `start-trainer.bat`.

On the first run it builds the Python environment and downloads the only dependency (Frida); that needs
internet access and takes about a minute. After that it starts right away. There are no hard-coded paths:
the folder can live on any drive.

## Usage

Open `start-trainer.bat`. It starts the game through Steam if it is not running, attaches the trainer and
closes by itself when the game closes. Then just load a save from the game menu.

The window shows a fixed panel with the room history, the manual save and the last event:

```
   RESIDENT EVIL HD  ·  SAVE STATE                       ● active

  ROOM STARTS  newest first
    F1   Stage 1 · Room 3     time 0:33:46   hp 960
    F2   Stage 1 · Room 18    time 0:36:16   hp 960   ◄ loaded
    F3   (empty)
    F4   (empty)

  MANUAL SAVE  F5 saves · F6 loads
    F6   Stage 1 · Room 5     time 0:34:10   hp 432

  LAST EVENT
   20:45:04  LOADED F2 - stage 1 room 18
```

`start-trainer.bat --demo` shows the panel with sample data, without starting the game.

## Configuration

`config.json` is created on the first run:

```json
{
  "room_history": ["F1", "F2", "F3", "F4"],
  "save": "F5",
  "load": "F6",
  "auto_save_on_room_change": true
}
```

- The history size is the number of keys in `room_history`.
- Accepted keys: `F1` to `F12`, `INSERT`, `HOME`, `END`, `PAGEUP`, `PAGEDOWN`, `PAUSE`.
- At startup the trainer reads the keys bound to the game's keyboard actions and warns about conflicts.

## Files

| Path | Contents |
|---|---|
| `trainer.py` | Main program: attaches to the game, draws the panel and stores the states on disk |
| `agent.js` | [Frida](https://frida.re) agent injected into the game: reads the keys and performs save/load |
| `start-trainer.bat` | Launcher; also sets up the Python environment on first run |
| `states/` | Stored states (`room1.bin`…, `manual.bin`), kept between sessions — not versioned |
| `trainer.log`, `agent.log` | Event log and the agent's step-by-step journal — not versioned |

## How it works

The game runs on MT Framework, whose reflection data exposes the names and offsets of classes and fields.
That made it possible to locate the routines the game itself uses to write and load a game; the trainer
simply calls them away from the typewriter.

**Save.** The agent asks the game to write the current game into a scratch slot in memory (`0x490b90`),
copies the 57 KB of the slot and puts the original contents back. The routine writes to two copies of the
slot, so the whole save block is backed up and restored on every use.

**Load**, in two phases, through the same path as the menu's *Load Game*:

1. during gameplay, request a rebuild of the game area (`aGame`), like "quit to title and come back";
2. on the first step of the new area (`0x464ee0`, state 0), apply the saved state (`0x48fd60`) and raise
   the "loading game" flag.

Both phases are needed because the game wipes the game data when it destroys the old area. This way the
character, the weapon in hand, the room, the enemies and the items are all created from scratch by the game
itself.

Everything runs on the game's main thread, inside a hook on the door check (`0x47d6e0`), which is only
called during normal gameplay.

### Approaches that did not work

- **Reloading through a room change (door).** Fast, but when reloading the same room the game does not
  recreate enemies, items and locks, and the character keeps its health and weapon.
- **Patching the live character** with the creation routines (`0x681320`, `0x6a49f0`, `0x6ac140`). It
  freezes or crashes the game, especially when going from "armed" to "unarmed".
- **Hooking hundreds of functions at once** with Frida. It crashes the game; tracing has to be limited to
  a few chosen functions.

## Notes

- Personal project, not affiliated with Capcom. For single-player use, at your own risk.
- Back up `biodata.bin` before the first use. It lives in `Steam\userdata\<id>\304240\remote\`.
