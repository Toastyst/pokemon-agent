# Toast's Pokemon Agent

Autonomous Pokemon Red agent — reads game memory via PyBoy emulator, navigates with A*, battles with hardcoded sequences, handles dialog via vision, all driven by an LLM.

## What It Does

Plays Pokemon Red automatically. Each game loop tick:
1. Reads full game state from RAM (position, map, collision grid, sprites, warps, battle, dialog)
2. Picks an objective from the guide (next badge, story trigger, etc.)
3. Navigates toward target using GPS heuristic + A* pathfinding
4. Executes actions (move, battle, talk to NPC, use item)
5. Repeats

Architecture: **emulator server** (PyBoy + FastAPI) ↔ **agent** (LLM loop) ↔ **dashboard** (live stream + controls).

## Quick Start

```bash
# Install dependencies
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Start the game server (needs a Pokemon Red ROM)
PYTHONPATH=. .venv/bin/python3 scripts/serve.py --rom ~/roms/pokemon_red.gb

# Open dashboard at http://localhost:8765/dashboard
```

## Project Layout

| Path | Purpose |
|------|---------|
| `scripts/serve.py` | FastAPI server entry point (port 8765) |
| `pokemon_agent/server/` | Emulator, REST API, collision grid, pathfinding |
| `pokemon_agent/agent/` | Main loop, executor (GPS + actions), LLM agents |
| `pokemon_agent/agent/llm/` | Navigation, battle, dialog, guide, critique agents |
| `pokemon_agent/agent/utils/state_parser.py` | Collision grid lookups, walkability checks |
| `memory/` | Persistent JSON stores (warps, items, battles, dialog facts) |
| `tools/gps_test.py` | CLI for debugging GPS/walkability |
| `trajectory.jsonl` | Record of agent movement paths |

## API Endpoints

| Endpoint | Description |
|----------|-------------|
| `GET /state` | Full game state JSON (player, map, collision, sprites, warps, battle, dialog) |
| `POST /action` | Execute a button press (press_up, press_down, press_left, press_right, press_a, press_b, press_start, press_select) |
| `POST /pathfind` | A* shortest path from start to goal on collision grid |
| `POST /nav` | Push navigation data to dashboard panel |
| `GET /screenshot` | Current frame as PNG |
| `GET /health` | Emulator ready check |

## Key Features

- **Collision grid**: reads VRAM tilemap at runtime, classified via per-tileset collision IDs from pokered disassembly
- **A\***: Manhattan heuristic, max 20 steps, respects walkable/blocked from ground-truth collision
- **GPS heuristic**: suggests single direction toward target, avoids warp-tile dead ends
- **Warp detection**: cross-references RAM warp entries + per-tileset tile IDs + sprite positions
- **Degeneracy handling**: detects uninitialized tilemap (map transitions) and falls back gracefully
- **Dashboard**: WebSocket stream with live reasoning, collision grid ASCII, A* path, objectives

## Config

`config.yaml` — LLM provider, model names, vision fallback settings.
`.env` — emulator ROM path, port (not committed).

## Recent Fixes

- Player position: `/state` now flattens `x`/`y` to top-level for all consumers that read flat keys
- GPS dead-end avoidance: skip directions pointing at warp tiles when navigating on same map
- Walkable directions: `_get_player_pos()` handles both nested and flat state formats
- Degenerate grid detection: catches same-tile-ID and >50-zero reads during map transitions
