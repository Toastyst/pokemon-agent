"""
Executor - Handles actual execution of actions against the pokemon-agent server.

Key methods:
  - get_state(): fetch current game state
  - execute_actions(): send action list to server
  - step(): send single action, return new state
  - interact(): press A to interact with whatever is in front
  - navigate_toward(): greedy walk toward target coordinates using collision grid
  - check_special_tile(): detect warps, stairs, doors

Uses state_parser for proper collision grid coordinate mapping:
  grid_row = player_y - 3
  grid_col = player_x + 1
"""

import time
import requests
from typing import List, Dict, Any, Optional, Tuple

from pokemon_agent.agent.utils.state_parser import (
    parse_game_state,
    get_collision_grid,
    is_walkable,
    is_warp_tile,
    get_walkable_directions,
    grid_to_coords,
    coords_to_grid,
)

# Map geography: for each map, the direction to reach a destination map.
# Key: (current_map, destination_map_substring) -> direction
# This allows GPS to understand "go to Pallet Town" from "Viridian City" = south.
MAP_GEOGRAPHY: Dict[str, Dict[str, str]] = {
    # Viridian City area
    "viridian city": {"pallet town": "south", "route 1": "south", "viridian forest": "south"},
    "viridian forest": {"viridian city": "north", "pewter city": "south"},
    "route 1": {"viridian city": "south", "pallet town": "north"},
    "pallet town": {"viridian city": "north", "route 1": "north", "oak": "north"},
    # Pewter City area
    "pewter city": {"viridian forest": "north", "route 2": "south", "mt. moon": "east"},
    # Cerulean City area
    "cerulean city": {"route 4": "east", "route 5": "south", "saffron city": "south"},
    # Vermilion City area
    "vermilion city": {"route 6": "north", "saffron city": "south", "lavender town": "south"},
    # Celadon City area
    "celadon city": {"route 7": "west", "route 8": "east", "saffron city": "west"},
    # Lavender Town area
    "lavender town": {"vermilion city": "north", "route 10": "south", "rock tunnel": "east"},
    # Fuchsia City area
    "fuchsia city": {"route 15": "west", "route 18": "east", "safari zone": "west"},
    # Saffron City area
    "saffron city": {"cerulean city": "north", "vermilion city": "north", "celadon city": "east"},
    # General: any map with "route" in name going to a city
}

# Reverse lookup: if destination is a substring, find direction
def _get_geography_direction(current_map: str, destination_substring: str) -> Optional[str]:
    """Look up the cardinal direction from current_map to destination."""
    current_lower = current_map.lower()
    dest_lower = destination_substring.lower()
    # Direct match
    if current_lower in MAP_GEOGRAPHY:
        for dest_key, direction in MAP_GEOGRAPHY[current_lower].items():
            if dest_key in dest_lower or dest_lower in dest_key:
                return direction
    # Fuzzy: check if any geography key is substring of current map
    for geo_map, destinations in MAP_GEOGRAPHY.items():
        if geo_map in current_lower or current_lower in geo_map:
            for dest_key, direction in destinations.items():
                if dest_key in dest_lower or dest_lower in dest_key:
                    return direction
    return None


class Executor:
    DIRECTIONS = ["walk_up", "walk_down", "walk_left", "walk_right"]
    DIR_DELTA = {
        "walk_up":    (0, -1),
        "walk_down":  (0, 1),
        "walk_left":  (-1, 0),
        "walk_right": (1, 0),
    }

    def __init__(self, base_url: str = "http://localhost:8765", timeout: int = 30):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def get_state(self) -> Optional[Dict[str, Any]]:
        """Fetch and parse current game state from server."""
        try:
            resp = requests.get(f"{self.base_url}/state", timeout=self.timeout)
            if resp.status_code == 200:
                return parse_game_state(resp.json())
            return None
        except Exception as e:
            print(f"[Executor] State error: {e}")
            return None

    def get_screenshot_b64(self) -> Optional[str]:
        """Fetch current screenshot from server and return as base64 string."""
        try:
            resp = requests.get(f"{self.base_url}/screenshot", timeout=self.timeout)
            if resp.status_code == 200:
                import base64
                return base64.b64encode(resp.content).decode("utf-8")
            return None
        except Exception as e:
            print(f"[Executor] Screenshot error: {e}")
            return None

    def execute_actions(self, actions: List[str], delay: float = 0.3) -> bool:
        """Send a list of actions to the server. Returns True on success."""
        try:
            resp = requests.post(
                f"{self.base_url}/action",
                json={"actions": actions},
                timeout=self.timeout
            )
            if delay > 0:
                time.sleep(delay)
            return resp.status_code == 200
        except Exception as e:
            print(f"[Executor] Action error: {e}")
            return False

    DIRECTION_MAP = {
        # Map both walk_* and press_* (directions) to server walk_* — walk
        # uses 60-frame tick (fast).  press_* for directions is treated as
        # movement (not dialog) so we don't want the 240-frame dialog wait.
        "walk_up": "walk_up",
        "walk_down": "walk_down",
        "walk_left": "walk_left",
        "walk_right": "walk_right",
        "press_up": "walk_up",
        "press_down": "walk_down",
        "press_left": "walk_left",
        "press_right": "walk_right",
    }

    def step(self, action: str, delay: float = 0.2) -> Optional[Dict[str, Any]]:
        """Send a single action and return the new state.

        Maps walk_* actions to press_* for reliability — press holds the
        button for 8 frames then waits 240 frames, avoiding partial tile
        transitions that can eat inputs after warps.

        Args:
            action: The action to execute (press_a, press_b, press_down, etc.)
            delay: Seconds to wait after the action before returning state.
                   Default 0.2 for navigation; battle contexts should use 2.0
                   to allow battle events/animations to render on the dashboard.
        """
        # Map walk directions to press directions for reliability
        server_action = self.DIRECTION_MAP.get(action, action)

        try:
            resp = requests.post(
                f"{self.base_url}/action",
                json={"actions": [server_action]},
                timeout=self.timeout
            )
            if resp.status_code != 200:
                return None

            try:
                result = resp.json()
                if "state_after" in result and result["state_after"]:
                    time.sleep(delay)
                    return parse_game_state(result["state_after"])
            except Exception:
                pass

            time.sleep(delay)
            return self.get_state()
        except Exception as e:
            print(f"[Executor] Step error: {e}")
            return None

    def interact(self, max_dialog_steps: int = 10) -> Optional[Dict[str, Any]]:
        """
        Press A to interact. If dialog opens, advance through it.
        Returns final state after interaction.
        """
        self.execute_actions(["press_a"])
        state = self.get_state()

        if state and state.get("dialog", {}).get("active"):
            for _ in range(max_dialog_steps):
                self.execute_actions(["press_a"], delay=0.5)
                state = self.get_state()
                if state and not state.get("dialog", {}).get("active"):
                    break

        return state

    def simulate_actions(self, actions: list[str], state: Dict[str, Any]) -> tuple[list[str], list[str]]:
        """
        Simulate walk actions against the collision grid from the current state.
        Returns (valid_prefix, rejected_suffix).
        
        Checks each step sequentially. Stops at first collision.
        Press actions are always accepted.
        Warp tiles (from the warps array) are accepted — the server handles transitions.
        Out-of-bounds is blocked.
        """
        MAX_SIM_STEPS = 15
        
        DIR_DELTA = {
            "walk_up":    (0, -1),
            "walk_down":  (0, 1),
            "walk_left":  (-1, 0),
            "walk_right": (1, 0),
        }
        
        # Build set of known warp coords from the server's warps array
        warp_coords = set()
        for warp in state.get("raw", {}).get("warps", []):
            warp_coords.add((warp.get("x"), warp.get("y")))
        
        valid = []
        sim_x = state.get("x", 0)
        sim_y = state.get("y", 0)
        
        for i, action in enumerate(actions):
            if i >= MAX_SIM_STEPS:
                return valid, actions[len(valid):]
            
            if action in ("press_a", "press_b"):
                valid.append(action)
                continue
            
            dx, dy = DIR_DELTA.get(action, (0, 0))
            next_x, next_y = sim_x + dx, sim_y + dy
            
            # Check walkability — use grid, but also accept known warp tiles
            if not is_walkable(state, next_x, next_y):
                # Allow if it's a known warp tile (server-confirmed)
                if (next_x, next_y) not in warp_coords:
                    # Allow walking off a doormat warp tile in any direction.
                    # Doormat warps (dest_map=0xFF) fire when walking OFF the tile,
                    # even if the adjacent tile is marked as a wall in the collision grid.
                    if (sim_x, sim_y) not in warp_coords:
                        return valid, actions[len(valid):]
            
            valid.append(action)
            sim_x, sim_y = next_x, next_y
            
            # If we just stepped onto a warp tile, truncate here.
            # Remaining actions would execute in the wrong map after the warp.
            # The LLM will propose post-warp actions on the next turn.
            if (sim_x, sim_y) in warp_coords:
                return valid, actions[len(valid):]
        
        return valid, []
    
    def get_walkable(self, state: Dict[str, Any]) -> List[str]:
        """Return list of walkable directions from current position."""
        return get_walkable_directions(state)

    def find_warp_for_objective(self, state: Dict[str, Any],
                                objective: str) -> Optional[Tuple[int, int]]:
        """Find a warp tile whose destination matches the objective text.

        Returns (x, y) of the matching warp tile, or None if no match.
        Used by BFS to path directly to building entrances.

        Handles two types of warps:
        1. Named destinations (e.g. "Viridian City Pokemon Center") — matched by
           word overlap between hint and dest_name.
        2. Map-connection exits (dest_map == 0xFF, dest_name like "Map 255") —
           these are "walk off the edge" exits. Matched by direction from
           player to warp tile when hint suggests exiting/leaving.
        """
        if not objective:
            return None
        hint_lower = objective.lower()
        state_warps = state.get("warps", []) or state.get("raw", {}).get("warps", [])
        if not state_warps:
            return None

        px, py = state.get("x", 0), state.get("y", 0)

        # Separate warps into named and map-connection types
        named_warps = []
        connection_warps = []
        for w in state_warps:
            if w.get("dest_map") == 0xFF:
                connection_warps.append(w)
            else:
                named_warps.append(w)

        # --- 1. Try named warps first (higher priority) ---
        best_warp_match = None
        best_warp_score = -1
        for w in named_warps:
            dest_name = w.get("dest_name", "")
            if not dest_name:
                continue
            dest_lower = dest_name.lower()
            # Score: count how many significant words from the hint appear in dest_name
            score = 0
            hint_words = hint_lower.split()
            for word in hint_words:
                if len(word) >= 4 and word in dest_lower:
                    score += 10
                elif len(word) >= 3 and word in dest_lower:
                    score += 5
            # Also check if dest_name words appear in hint (bidirectional)
            dest_words = dest_lower.replace("'", "").replace("the ", "").split()
            for word in dest_words:
                if len(word) >= 4 and word in hint_lower:
                    score += 3
            # Penalize distance slightly so closer warps win on ties
            dist = abs(w.get("x", 0) - px) + abs(w.get("y", 0) - py)
            score -= dist * 0.01
            if score > best_warp_score:
                best_warp_score = score
                best_warp_match = w
        if best_warp_match and best_warp_score >= 5:
            return (best_warp_match.get("x", 0), best_warp_match.get("y", 0))

        # --- 2. Try map-connection exits (dest_map == 0xFF) ---
        # These are "walk off the edge" exits. Match by direction from player
        # to the warp tile when the hint suggests exiting/leaving.
        exit_keywords = ["exit", "leave", "go out", "walk out", "get out",
                         "north", "south", "east", "west", "up", "down",
                         "out", "outside", "outdoor"]
        hint_suggests_exit = any(kw in hint_lower for kw in exit_keywords)

        if hint_suggests_exit and connection_warps:
            # Extract desired direction from hint
            desired_dir = None
            for d in ["north", "south", "east", "west"]:
                if d in hint_lower:
                    desired_dir = d
                    break
            # If no explicit direction but hint says "exit/leave", infer from
            # warp position relative to player (pick the farthest one in the
            # direction that leads out of the building).
            if not desired_dir:
                # Pick the connection warp that is farthest from the player
                # in any direction (likely the actual exit)
                best_conn = max(connection_warps,
                                key=lambda w: abs(w.get("x", 0) - px) + abs(w.get("y", 0) - py))
                return (best_conn.get("x", 0), best_conn.get("y", 0))

            # Pick the warp in the desired direction
            dir_to_delta = {
                "north": (0, -1), "south": (0, 1),
                "east": (1, 0), "west": (-1, 0),
            }
            dx, dy = dir_to_delta[desired_dir]
            best_conn = None
            best_dist = -1
            for w in connection_warps:
                wdx = w.get("x", 0) - px
                wdy = w.get("y", 0) - py
                # Dot product with desired direction gives alignment
                alignment = wdx * dx + wdy * dy
                dist = abs(wdx) + abs(wdy)
                # Prefer warps in the desired direction (high alignment),
                # but also prefer closer ones (low dist) among ties
                score = alignment - dist * 0.01
                if score > best_dist:
                    best_dist = score
                    best_conn = w
            if best_conn:
                return (best_conn.get("x", 0), best_conn.get("y", 0))

        return None

    def find_npc_interaction_target(self, state: Dict[str, Any],
                                     npc_x: int, npc_y: int) -> Optional[Tuple[Tuple[int, int], str]]:
        """Find the best standing position to interact with an NPC via counter.

        In Pokemon Red, NPCs behind counters can be interacted with from a
        walkable tile adjacent to the counter (on the opposite side from the NPC).
        The game routes the A-press interaction through the counter to the NPC.

        This function finds the nearest walkable tile adjacent to the NPC that is
        on the same side as the player, returning (stand_x, stand_y, face_direction).

        Returns: (stand_position, direction_to_face) or None if no valid tile found.
        """
        # Check 4 adjacent tiles to the NPC
        candidates = [
            ((npc_x, npc_y - 1), "press_up"),    # stand below NPC, face up — most common for counters
            ((npc_x, npc_y + 1), "press_down"),  # stand above NPC, face down
            ((npc_x - 1, npc_y), "press_right"), # stand right of NPC, face left
            ((npc_x + 1, npc_y), "press_left"),  # stand left of NPC, face right
        ]

        # Filter to walkable tiles only
        valid = []
        for (sx, sy), face_dir in candidates:
            if is_walkable(state, sx, sy):
                valid.append(((sx, sy), face_dir))

        if not valid:
            return None

        # Pick the closest one to the player
        px, py = state.get("x", 0), state.get("y", 0)
        valid.sort(key=lambda v: abs(v[0][0] - px) + abs(v[0][1] - py))
        return valid[0]

    def is_counter_npc(self, state: Dict[str, Any], npc_x: int, npc_y: int) -> bool:
        """Check if an NPC appears to be behind a counter (not directly walkable from player).

        Heuristic: If the NPC's tile is not walkable from the player's current
        position because there's a non-walkable tile (likely counter) between them,
        and there's at least one walkable adjacent tile to the NPC.
        """
        # Check if any tile adjacent to the NPC is walkable
        for dx, dy in [(0, -1), (0, 1), (-1, 0), (1, 0)]:
            if is_walkable(state, npc_x + dx, npc_y + dy):
                return True
        return False

    def pick_intermediate_target(self, state: Dict[str, Any],
                                direction_hint: str = "",
                                max_range: int = 7) -> Optional[Tuple[int, int]]:
        """Pick a walkable tile in the visible grid to use as an intermediate
        target when no explicit target_position is set.

        Strategy: Pick the walkable tile closest to the map edge in the
        direction of travel. E.g. for "go north" pick the northernmost
        walkable tile visible. This creates steady progress toward the exit
        without oscillation — each step the target shifts forward as the
        viewport shifts.

        IMPORTANT: Only returns tiles with VALID game coordinates (both x,y
        >= 0). Off-map tiles from the grid edge are rejected because they
        correspond to map-connection exits (e.g. Pallet Town north → Route 1)
        that are reached by walking off the edge, not by pathing to a specific
        coordinate. The last walkable tile *before* the edge is returned instead.

        If direction_hint contains a cardinal direction, restrict to tiles
        in that half-plane and pick the one closest to the leading edge.

        If no direction hint, pick the walkable tile closest to any edge.

        Returns (x, y) game coordinate or None if no walkable tiles found.
        """
        grid = get_collision_grid(state)
        if grid is None:
            return None

        px, py = state.get("x", 0), state.get("y", 0)
        rows, cols = len(grid), len(grid[0])

        # Parse direction from hint — support both cardinal names and press_* directions
        hint_dir = None
        if direction_hint:
            hint_lower = direction_hint.lower()
            # Check cardinal direction names first
            for d in ["north", "south", "east", "west"]:
                if d in hint_lower:
                    hint_dir = d
                    break
            # If no cardinal name found, check press_* format (from GPS)
            if hint_dir is None:
                dir_map = {
                    "press_up": "north", "press_down": "south",
                    "press_left": "west", "press_right": "east",
                    "walk_up": "north", "walk_down": "south",
                    "walk_left": "west", "walk_right": "east",
                }
                for press_key, cardinal in dir_map.items():
                    if press_key in hint_lower:
                        hint_dir = cardinal
                        break

        best = None
        best_score = -1
        for gr in range(rows):
            for gc in range(cols):
                if not grid[gr][gc]:
                    continue  # blocked
                gx, gy = grid_to_coords(gr, gc, px, py)
                # Skip off-map coordinates — they are unreachable via BFS.
                # Map connections (walking off-edge) are handled by the LLM
                # following GPS direction, not by pathing to a coordinate.
                if gx < 0 or gy < 0:
                    continue
                # Skip tiles outside the viewport grid bounds
                if abs(gx - px) > cols - 1 or abs(gy - py) > rows - 1:
                    continue
                # Skip current position
                if gx == px and gy == py:
                    continue
                dist = abs(gx - px) + abs(gy - py)
                if dist > max_range:
                    continue

                if hint_dir == "north":
                    # Prefer smallest gy (furthest north / top of screen)
                    # Score: higher = row 0 is best.  Among same-row tiles, prefer
                    # those with more open neighbors (likely on main paths, not dead ends)
                    score = rows - gr
                    if gr == 0:
                        score += 5
                    # Bonus: count walkable neighbors (open tiles = main corridor)
                    open_neighbors = 0
                    for dgr, dgc in [(-1,0),(1,0),(0,-1),(0,1)]:
                        ngr, ngc = gr+dgr, gc+dgc
                        if 0 <= ngr < rows and 0 <= ngc < len(grid[0]) and grid[ngr][ngc]:
                            open_neighbors += 1
                    score += open_neighbors * 0.1
                elif hint_dir == "south":
                    score = gr
                    if gr == rows - 1:
                        score += 5
                elif hint_dir == "west":
                    score = cols - gc
                    if gc == 0:
                        score += 5
                elif hint_dir == "east":
                    score = gc
                    if gc == cols - 1:
                        score += 5
                else:
                    # No direction: prefer any edge
                    score = max(
                        gr, rows - 1 - gr,
                        gc, cols - 1 - gc
                    )

                if score > best_score:
                    best_score = score
                    best = (gx, gy)

        # Validate: if best tile is unreachable via BFS, try next-best candidates
        # This prevents targeting dead-end tiles that look good by score alone
        if best is not None:
            from collections import deque as _deque
            px, py = state.get("x", 0), state.get("y", 0)
            # Quick BFS check (limited depth for performance)
            reachable = False
            queue = _deque([(px, py)])
            visited = {(px, py)}
            for _ in range(50):
                if not queue:
                    break
                cx, cy = queue.popleft()
                if cx == best[0] and cy == best[1]:
                    reachable = True
                    break
                for dx, dy in [(0,-1),(0,1),(-1,0),(1,0)]:
                    nx, ny = cx+dx, cy+dy
                    if (nx, ny) in visited:
                        continue
                    if not is_walkable(state, nx, ny):
                        continue
                    visited.add((nx, ny))
                    queue.append((nx, ny))
            if not reachable:
                # best is unreachable — collect all candidates and try next-best
                candidates = []
                for gr in range(rows):
                    for gc in range(len(grid[0])):
                        if not grid[gr][gc]:
                            continue
                        gx, gy = grid_to_coords(gr, gc, px, py)
                        if gx < 0 or gy < 0:
                            continue
                        if gx == px and gy == py:
                            continue
                        dist = abs(gx - px) + abs(gy - py)
                        if dist > max_range:
                            continue
                        # Recalculate score
                        if hint_dir == "north":
                            s = rows - gr
                            if gr == 0: s += 5
                            on = 0
                            for dgr, dgc in [(-1,0),(1,0),(0,-1),(0,1)]:
                                ngr, ngc = gr+dgr, gc+dgc
                                if 0 <= ngr < rows and 0 <= ngc < len(grid[0]) and grid[ngr][ngc]:
                                    on += 1
                            s += on * 0.1
                        elif hint_dir == "south":
                            s = gr
                            if gr == rows-1: s += 5
                        elif hint_dir == "west":
                            s = cols - gc
                            if gc == 0: s += 5
                        elif hint_dir == "east":
                            s = gc
                            if gc == len(grid[0])-1: s += 5
                        else:
                            s = max(gr, rows-1-gr, gc, len(grid[0])-1-gc)
                        candidates.append((s, gx, gy))
                candidates.sort(reverse=True)
                # Find first reachable candidate
                for s, cand_x, cand_y in candidates:
                    if cand_x == px and cand_y == py:
                        continue
                    # BFS check for this candidate
                    queue = _deque([(px, py)])
                    visited = {(px, py)}
                    found = False
                    for _ in range(50):
                        if not queue:
                            break
                        cx, cy = queue.popleft()
                        if cx == cand_x and cy == cand_y:
                            found = True
                            break
                        for dx, dy in [(0,-1),(0,1),(-1,0),(1,0)]:
                            nx, ny = cx+dx, cy+dy
                            if (nx, ny) in visited:
                                continue
                            if not is_walkable(state, nx, ny):
                                continue
                            visited.add((nx, ny))
                            queue.append((nx, ny))
                    if found:
                        return (cand_x, cand_y)
                # No reachable candidate found — return None (let GPS handle it)
                return None

        return best

    def _is_walkable_no_sprite(self, state: Dict[str, Any], x: int, y: int) -> bool:
        """Check if a tile is walkable using ONLY the collision grid (ignoring sprites).
        Used by BFS pathfinding — sprites are dynamic (NPCs move, items get picked up)
        and should not be treated as permanent obstacles for path planning."""
        grid = get_collision_grid(state)
        if grid is None:
            return False
        player_x, player_y = state.get("x", 0), state.get("y", 0)
        gc, gr = coords_to_grid(x, y, player_x, player_y)
        if 0 <= gr < len(grid) and 0 <= gc < len(grid[0]):
            return grid[gr][gc]
        return False

    def compute_path(self, target_x: int, target_y: int, state: Dict[str, Any], max_steps: int = 15) -> List[str]:
        """
        Compute a path from current position to target coordinates using
        the server's real A* pathfinding (POST /pathfind).

        The server has direct access to the emulator's collision grid and
        uses a proper A* implementation with Manhattan distance heuristic.

        Returns list of walk actions (may be empty if no path found).
        Does NOT execute anything — just returns the path.
        """
        start_x = state.get("x", 0)
        start_y = state.get("y", 0)
        if start_x == target_x and start_y == target_y:
            return []

        try:
            resp = requests.post(
                f"{self.base_url}/pathfind",
                json={"start": [start_x, start_y], "goal": [target_x, target_y]},
                timeout=5,
            )
            if resp.status_code == 200:
                data = resp.json()
                path = data.get("path", [])
                return path[:max_steps] if path else []
        except Exception as e:
            print(f"  [Path] Server pathfind failed: {e}, falling back to GPS")

        # Fallback: return empty — caller will use GPS direction
        return []

    def walk(self, direction: str, steps: int = 1) -> Optional[Dict[str, Any]]:
        """Walk in a direction for N steps. Returns final state."""
        actions = [direction] * steps
        self.execute_actions(actions, delay=0.2)
        return self.get_state()

    def navigate_toward(
        self,
        target_x: int,
        target_y: int,
        state: Dict[str, Any],
        max_steps: int = 30,
    ) -> Tuple[Dict[str, Any], List[str]]:
        """
        Navigate toward target coordinates.
        
        Two modes:
        1. BFS pathfinding when target is within the visible collision grid
        2. Directional walk when target is outside the grid (e.g., warp tiles)
           - Walks in the general direction of the target
           - Re-checks walkability after each step
           - The server handles transitions (warps, map changes)
        
        Returns (final_state, actions_taken).
        """
        from collections import deque

        start_x = state.get("x", 0)
        start_y = state.get("y", 0)

        if start_x == target_x and start_y == target_y:
            return state, []

        deltas = [
            ("walk_up",    0, -1),
            ("walk_down",  0, 1),
            ("walk_left",  -1, 0),
            ("walk_right", 1, 0),
        ]

        # Determine if target is inside the collision grid
        grid = get_collision_grid(state)
        player_x, player_y = state.get("x", 0), state.get("y", 0)
        tgc, tgr = coords_to_grid(target_x, target_y, player_x, player_y)
        target_in_grid = (grid is not None
                          and 0 <= tgr < len(grid)
                          and 0 <= tgc < len(grid[0]))

        if target_in_grid and is_walkable(state, target_x, target_y):
            # Mode 1: BFS within visible grid
            path_actions = self._bfs_path(
                start_x, start_y, target_x, target_y, state, deltas, max_steps
            )
        else:
            # Mode 2: Directional walk toward target (may be outside grid)
            path_actions = self._directional_walk(
                target_x, target_y, state, deltas, max_steps
            )

        if not path_actions:
            return state, []

        # Execute the computed path
        current_state = state
        for action in path_actions[:max_steps]:
            current_state = self.step(action) or current_state

        return current_state, path_actions[:max_steps]

    def _bfs_path(
        self,
        start_x: int, start_y: int,
        target_x: int, target_y: int,
        state: Dict[str, Any],
        deltas: list,
        max_steps: int,
    ) -> Optional[List[str]]:
        """BFS pathfinding within the visible collision grid.
        Excludes warp tiles unless the target IS a warp tile (to avoid
        accidentally pathing through warps that lead elsewhere)."""
        from collections import deque

        target_is_warp = is_warp_tile(state, target_x, target_y)

        queue = deque([(start_x, start_y, [])])
        visited = {(start_x, start_y)}

        while queue:
            cx, cy, actions = queue.popleft()

            if cx == target_x and cy == target_y:
                return actions

            if len(actions) >= max_steps:
                continue

            for action_name, dx, dy in deltas:
                nx, ny = cx + dx, cy + dy
                if (nx, ny) in visited:
                    continue
                if not is_walkable(state, nx, ny):
                    continue
                # Skip warp tiles unless the target is that exact warp
                if is_warp_tile(state, nx, ny) and (nx, ny) != (target_x, target_y):
                    continue
                visited.add((nx, ny))
                queue.append((nx, ny, actions + [action_name]))

        return None

    def _directional_walk(
        self,
        target_x: int, target_y: int,
        state: Dict[str, Any],
        deltas: list,
        max_steps: int,
    ) -> List[str]:
        """
        Walk in the general direction of target, even if it's outside the grid.
        Uses BFS within the visible grid to find the best next step toward target.
        Re-evaluates the grid after each step.
        """
        actions = []
        current_state = state

        for _ in range(max_steps):
            x = current_state.get("x", 0)
            y = current_state.get("y", 0)

            if x == target_x and y == target_y:
                break

            # Check if target is now within the visible grid
            grid = get_collision_grid(current_state)
            if grid:
                cur_x, cur_y = current_state.get("x", 0), current_state.get("y", 0)
                tgc, tgr = coords_to_grid(target_x, target_y, cur_x, cur_y)
                target_in_grid = (0 <= tgr < len(grid) and 0 <= tgc < len(grid[0]))
                if target_in_grid and is_walkable(current_state, target_x, target_y):
                    # Target is visible — use BFS for optimal path
                    bfs_actions = self._bfs_path(
                        x, y, target_x, target_y, current_state, deltas, max_steps - len(actions)
                    )
                    if bfs_actions:
                        for action in bfs_actions:
                            current_state = self.step(action) or current_state
                            actions.append(action)
                        return actions

            # Target not in grid — pick direction that reduces distance to target
            dx = target_x - x
            dy = target_y - y

            # Build prioritized direction list: primary axis first, then perpendicular
            walkable = set(get_walkable_directions(current_state))

            # Try the direct directions first, then perpendicular
            ordered_dirs = []
            if abs(dy) >= abs(dx):
                # Prioritize vertical
                if dy < 0:
                    ordered_dirs.append(("walk_up", 0, -1))
                elif dy > 0:
                    ordered_dirs.append(("walk_down", 0, 1))
                if dx < 0:
                    ordered_dirs.append(("walk_left", -1, 0))
                elif dx > 0:
                    ordered_dirs.append(("walk_right", 1, 0))
            else:
                # Prioritize horizontal
                if dx < 0:
                    ordered_dirs.append(("walk_left", -1, 0))
                elif dx > 0:
                    ordered_dirs.append(("walk_right", 1, 0))
                if dy < 0:
                    ordered_dirs.append(("walk_up", 0, -1))
                elif dy > 0:
                    ordered_dirs.append(("walk_down", 0, 1))

            # Also try remaining perpendicular directions
            for dname, ddx, ddy in deltas:
                if (dname, ddx, ddy) not in ordered_dirs:
                    ordered_dirs.append((dname, ddx, ddy))

            chosen = None
            for action_name, ddx, ddy in ordered_dirs:
                if action_name in walkable:
                    chosen = action_name
                    break

            if not chosen:
                break

            current_state = self.step(chosen) or current_state
            actions.append(chosen)

        return actions

    def find_nearest_warp(self, state: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Find the nearest warp tile to the current position."""
        x = state.get("x", 0)
        y = state.get("y", 0)
        warps = state.get("warps", []) or state.get("raw", {}).get("warps", [])

        nearest = None
        nearest_dist = float("inf")

        for warp in warps:
            wx, wy = warp.get("x", -99), warp.get("y", -99)
            dist = abs(wx - x) + abs(wy - y)
            if dist < nearest_dist:
                nearest_dist = dist
                nearest = warp

        return nearest

    def check_special_tile(self, state: Dict[str, Any]) -> Optional[str]:
        """Check if the player is standing on or adjacent to a special tile."""
        x = state.get("x", 0)
        y = state.get("y", 0)
        raw = state.get("raw", {})
        tile_ids = raw.get("collision", {}).get("tile_ids", [])

        grid_col, grid_row = coords_to_grid(x, y, x, y)

        if 0 <= grid_row < len(tile_ids) and 0 <= grid_col < len(tile_ids[0]):
            tile_id = tile_ids[grid_row][grid_col]

            # Warp to 1F (stairs down)
            if tile_id == 8:
                return "warp_down"
            # Warp pad
            if tile_id in (0x10, 0x18):
                return "warp_pad"
            # Stairs
            if tile_id in (0x19, 0x20, 0x21):
                return "stairs"
            # Door
            if tile_id in (0x30, 0x31, 0x32):
                return "door"

        return None

    def get_suggested_direction(self, state: Dict[str, Any], chosen_starter: str = "",
                                 avoid_map_names: Optional[List[str]] = None,
                                 target_position: Optional[Tuple[int, int]] = None,
                                 skip_positions: Optional[set] = None,
                                 direction_hint: str = "",
                                 avoid_same_family: bool = False,
                                 planned_path: Optional[List[str]] = None) -> Optional[str]:
        """GPS tool: return a single suggested direction, or None when at target.

        Priority:
        0. If planned_path (BFS route) is set, return its first step.
        1. If target_position is set, use server /pathfind to get the actual
           first step on a wall-aware path. If /pathfind returns a path, use
           its first step. If /pathfind returns empty (target outside viewport
           or truly unreachable), return None — let the LLM decide.
        2. Fall back to nearest exit warp.
        3. If no warp found, return None.

        Why: a pure Manhattan-greedy fallback picks the direction that reduces
        dx+dy the most WITHOUT checking walls. This caused the agent to walk
        into dead-ends even when a 2-tile /pathfind would have shown the
        correct route to a gap in the wall.
        """
        # 0. If BFS path is available, use its first step as the GPS hint
        if planned_path:
            return planned_path[0]
        px = state.get("x", 0)
        py = state.get("y", 0)
        current_map_id = state.get("map", {}).get("map_id", -1)
        current_map_name = state.get("map", {}).get("map_name", "")
        avoid = set(avoid_map_names or [])

        # 1. If we have an explicit target position, ask the server's A* for
        # the first step. This makes GPS wall-aware.
        if target_position is not None:
            tx, ty = target_position
            dx = tx - px
            dy = ty - py
            # Already on target?
            if dx == 0 and dy == 0:
                return None  # press A if interact, else at target

            # Try server A* /pathfind for the actual first step
            path = None
            try:
                path = self.compute_path(tx, ty, state)
                if path:
                    first_step = path[0]
                    # Validate first_step maps to a press_ action
                    if isinstance(first_step, str) and first_step.startswith("walk_"):
                        return f"press_{first_step.replace('walk_', '')}" if not first_step.startswith("press_") else first_step
                    elif isinstance(first_step, str) and first_step.startswith("press_"):
                        return first_step
                    else:
                        print(f"  [GPS] Unexpected pathfind step format: {first_step!r}")
                        path = None  # fall through to projection
            except Exception as e:
                print(f"  [GPS] /pathfind failed: {e}")
                path = None

            if path is None:
                # Target is off-viewport (or unreachable). Project it onto
                # the nearest edge of the viewport so A* has a reachable
                # goal that still points toward the objective.
                # Viewport: 10 cols (px-4 .. px+5), 9 rows (py-4 .. py+4)
                proj_x = tx
                proj_y = ty
                if tx < px - 4:
                    proj_x = px - 4
                elif tx > px + 5:
                    proj_x = px + 5
                if ty < py - 4:
                    proj_y = py - 4
                elif ty > py + 4:
                    proj_y = py + 4
                # Only project if the projected point differs from player
                if proj_x != px or proj_y != py:
                    try:
                        path = self.compute_path(proj_x, proj_y, state)
                        if path:
                            first_step = path[0]
                            if isinstance(first_step, str) and first_step.startswith("walk_"):
                                print(f"  [GPS] Target ({tx},{ty}) off-viewport → projected ({proj_x},{proj_y})")
                                return f"press_{first_step.replace('walk_', '')}"
                            elif isinstance(first_step, str) and first_step.startswith("press_"):
                                print(f"  [GPS] Target ({tx},{ty}) off-viewport → projected ({proj_x},{proj_y})")
                                return first_step
                    except Exception as e:
                        print(f"  [GPS] Projected pathfind also failed: {e}")

            # No pathfind result at all — return None, let LLM decide
            return None

        # 1b. If direction_hint matches a known warp destination, target it directly.
        #     This ensures "Heal at Pokemon Center" paths to the Pokecenter warp,
        #     not just the nearest exit warp.
        if direction_hint:
            warp_pos = self.find_warp_for_objective(state, direction_hint)
            if warp_pos:
                wx, wy = warp_pos
                print(f"  [GPS-exec] Warp match for '{direction_hint[:40]}': "
                      f"({wx},{wy}) (score≥5)")
                dx = wx - px
                dy = wy - py
                if abs(dx) >= abs(dy):
                    primary = "press_right" if dx > 0 else "press_left"
                    secondary = "press_down" if dy > 0 else "press_up"
                else:
                    primary = "press_down" if dy > 0 else "press_up"
                    secondary = "press_right" if dx > 0 else "press_left"
                # Check walkability
                dir_to_delta = {
                    "press_up": (0, -1), "press_down": (0, 1),
                    "press_left": (-1, 0), "press_right": (1, 0),
                }
                pdx, pdy = dir_to_delta[primary]
                if is_walkable(state, px + pdx, py + pdy):
                    return primary
                sdx, sdy = dir_to_delta[secondary]
                if is_walkable(state, px + sdx, py + sdy):
                    return secondary
                return primary  # fallback

        # 2. If we have a chosen starter, guide to nearest unchecked pokeball
        # Labels are unreliable — the LLM identifies content via dialog.
        # Strategy: find nearest unchecked ball, move to an adjacent walkable
        # tile, then face the ball.  The LLM presses A to interact.
        if chosen_starter:
            _unchecked = []
            for sp in state.get("sprites", []):
                if sp.get("type") != "item":
                    continue
                _sp_pos = (sp.get("x"), sp.get("y"))
                if skip_positions and _sp_pos in skip_positions:
                    continue
                _unchecked.append(_sp_pos)
            if _unchecked:
                # Sort by distance to player
                _unchecked.sort(key=lambda b: abs(b[0] - px) + abs(b[1] - py))
                for sx, sy in _unchecked:
                    dx = sx - px
                    dy = sy - py
                    dist = abs(dx) + abs(dy)
                    if dist <= 1:
                        # Already adjacent — return direction to face the ball
                        face_dir = None
                        if dx == 0 and dy == -1:
                            face_dir = "press_up"
                        elif dx == 0 and dy == 1:
                            face_dir = "press_down"
                        elif dx == -1 and dy == 0:
                            face_dir = "press_left"
                        elif dx == 1 and dy == 0:
                            face_dir = "press_right"
                        if face_dir is None:
                            return None  # on top of item
                        facing = state.get("player", {}).get("facing", "")
                        dir_to_facing = {
                            "press_up": "up", "press_down": "down",
                            "press_left": "left", "press_right": "right",
                        }
                        if dir_to_facing.get(face_dir) == facing:
                            return None  # already facing — press A now
                        return face_dir
                    # Not adjacent — find best walkable neighbor to stand on
                    neighbors = [
                        (sx, sy + 1), (sx, sy - 1),
                        (sx + 1, sy), (sx - 1, sy),
                    ]
                    best_nx, best_ny, best_nd = None, None, 999
                    for nx, ny in neighbors:
                        if not is_walkable(state, nx, ny):
                            continue
                        nd = abs(nx - px) + abs(ny - py)
                        if nd < best_nd:
                            best_nd = nd
                            best_nx, best_ny = nx, ny
                    if best_nx is not None:
                        ndx = best_nx - px
                        ndy = best_ny - py
                        # Determine primary direction toward best neighbor
                        if abs(ndx) >= abs(ndy):
                            primary = "press_right" if ndx > 0 else "press_left"
                            secondary = "press_down" if ndy > 0 else "press_up"
                        else:
                            primary = "press_down" if ndy > 0 else "press_up"
                            secondary = "press_right" if ndx > 0 else "press_left"
                        # Check if primary direction is walkable from current pos
                        dir_to_delta = {
                            "press_up": (0, -1), "press_down": (0, 1),
                            "press_left": (-1, 0), "press_right": (1, 0),
                        }
                        pdx, pdy = dir_to_delta[primary]
                        if is_walkable(state, px + pdx, py + pdy):
                            return primary
                        # Primary blocked — try secondary
                        sdx, sdy = dir_to_delta[secondary]
                        if is_walkable(state, px + sdx, py + sdy):
                            return secondary
                        # Both blocked — let the LLM pick from walkable dirs
                        print(f"  [GPS-exec] Both primary ({primary}) and secondary ({secondary}) blocked")
                print(f"  [GPS-exec] No walkable path to any unchecked ball")
            else:
                print(f"  [GPS-exec] No unchecked balls on this map")

        # Fall back to nearest exit warp
        warps = state.get("warps", []) or state.get("raw", {}).get("warps", [])
        exit_warps = []
        # Extract building family name for same-family avoidance (e.g. "Red's House")
        map_family = current_map_name.split("2F")[0].split("1F")[0].split("3F")[0].strip() if current_map_name else ""
        for w in warps:
            dest_map = w.get("dest_map", -1)
            dest_name = w.get("dest_name", "")
            if dest_map == current_map_id:
                continue
            # Only avoid explicitly blacklisted maps (from completed objectives).
            # Use substring matching so "Viridian City" matches "Viridian Pokecenter".
            if dest_name in avoid or any(a.lower() in dest_name.lower() or dest_name.lower() in a.lower() for a in avoid):
                print(f"  [GPS-exec] Skipping warp at ({w.get('x')},{w.get('y')}) → {dest_name} (in avoid)")
                continue
            # When avoid_same_family is set, filter out warps to other floors
            # of the same building (prevents 1F stairs→2F→1F loops during EXIT).
            # Do NOT filter doormats (dest_map=255) — those are real exits.
            if avoid_same_family and dest_map != 255 and map_family and map_family in dest_name:
                continue
            exit_warps.append(w)

        if not exit_warps:
            # No exit warps found — the map may have a boundary exit (e.g.,
            # Pallet Town north to Route 1) that isn't a warp entry.
            # Entry-point resolution is handled by main_loop before calling GPS.
            # If the objective suggests a cardinal direction, use it as GPS.
            hint_lower = (direction_hint or "").lower()
            dir_map = {"north": "press_up", "south": "press_down",
                       "west": "press_left", "east": "press_right"}
            for d in ["north", "south", "east", "west"]:
                if d in hint_lower:
                    action = dir_map[d]
                    # Verify walkability before returning
                    delta_map = {"press_up": (0, -1), "press_down": (0, 1),
                                 "press_left": (-1, 0), "press_right": (1, 0)}
                    dx, dy = delta_map[action]
                    if is_walkable(state, px + dx, py + dy):
                        print(f"  [GPS-exec] No warps, using objective direction: {action} ({d})")
                        return action
                    else:
                        print(f"  [GPS-exec] Objective direction {action} blocked, trying pathfinder")
                        # Direction blocked — fall through to pathfinder below
                        break
            # Try map geography: extract destination name from objective
            # e.g. "head to pallet town" → look up direction from current map
            geo_dir = _get_geography_direction(current_map_name, direction_hint or "")
            if geo_dir:
                action = dir_map[geo_dir]
                delta_map = {"press_up": (0, -1), "press_down": (0, 1),
                             "press_left": (-1, 0), "press_right": (1, 0)}
                dx, dy = delta_map[action]
                if is_walkable(state, px + dx, py + dy):
                    print(f"  [GPS-exec] No warps, geography says {geo_dir} → {action}")
                    return action
                else:
                    print(f"  [GPS-exec] Geography direction {action} blocked, trying pathfinder")
                    # Direction blocked — fall through to pathfinder below

            # Cardinal direction from objective/geography is blocked — use
            # pathfinder to find the actual first step toward the target.
            # Pick a target in the direction the geography suggests so A*
            # can find a wall-aware route around buildings.
            if geo_dir:
                delta_map = {"north": (0, -4), "south": (0, 4),
                             "west": (-4, 0), "east": (4, 0)}
                tdx, tdy = delta_map[geo_dir]
                path = self.compute_path(px + tdx, py + tdy, state)
                if path:
                    first_step = path[0]
                    if first_step.startswith("walk_"):
                        print(f"  [GPS-exec] Geography {geo_dir} blocked, pathfinder suggests: {first_step}")
                        return f"press_{first_step.replace('walk_', '')}"
                    elif first_step.startswith("press_"):
                        return first_step

            # No direction hint either — return None, LLM decides from grid
            return None

        # Check map geography FIRST — if the objective mentions a connected map
        # (e.g. "head to Route 1" from Pallet Town), the direction hint should
        # guide toward the map boundary, NOT toward a building warp.
        geo_dir = _get_geography_direction(current_map_name, direction_hint or "")
        if geo_dir:
            dir_map = {"north": "press_up", "south": "press_down",
                       "west": "press_left", "east": "press_right"}
            print(f"  [GPS-exec] Geography says {geo_dir} → {dir_map[geo_dir]} (ignoring {len(exit_warps)} warps)")
            return dir_map[geo_dir]

        print(f"  [GPS-exec] exit_warps after filter: {[(w.get('x'),w.get('y'),w.get('dest_name')) for w in exit_warps]}")

        # If we have a direction hint, prefer warps in that direction.
        # This helps distinguish "exit the map north" from "enter building".
        if direction_hint:
            hint_lower = direction_hint.lower()
            # Extract cardinal direction from hint
            desired_dir = None
            for d in ["north", "south", "east", "west"]:
                if d in hint_lower:
                    desired_dir = d
                    break
            if desired_dir:
                # Score warps: prefer ones on the desired side of the player
                # (e.g., "north" → prefer warps with y < py)
                def warp_directional_score(w):
                    wx, wy = w.get("x", 0), w.get("y", 0)
                    dist = abs(wx - px) + abs(wy - py)
                    bonus = 0
                    if desired_dir == "north" and wy < py:
                        bonus = -10  # prefer north
                    elif desired_dir == "south" and wy > py:
                        bonus = -10
                    elif desired_dir == "east" and wx > px:
                        bonus = -10
                    elif desired_dir == "west" and wx < px:
                        bonus = -10
                    return dist + bonus
                # Check: are ANY warps on the desired side?
                dir_to_delta = {
                    "north": (0, -1), "south": (0, 1),
                    "east": (1, 0), "west": (-1, 0),
                }
                ddx, ddy = dir_to_delta[desired_dir]
                any_in_desired_dir = any(
                    (w.get("x", 0) - px) * ddx + (w.get("y", 0) - py) * ddy > 0
                    for w in exit_warps
                )
                if not any_in_desired_dir:
                    # All warps are in the opposite direction — ignore them
                    # and fall back to the direction hint (walk off map edge)
                    dir_map = {"north": "press_up", "south": "press_down",
                               "west": "press_left", "east": "press_right"}
                    print(f"  [GPS-exec] No warps toward {desired_dir} — using direction hint")
                    return dir_map[desired_dir]
                best = min(exit_warps, key=warp_directional_score)
            else:
                # No explicit direction in hint — try map geography
                geo_dir = _get_geography_direction(current_map_name, direction_hint or "")
                if geo_dir:
                    dir_map = {"north": "press_up", "south": "press_down",
                               "west": "press_left", "east": "press_right"}
                    print(f"  [GPS-exec] No direction hint, geography says {geo_dir} → {dir_map[geo_dir]}")
                    return dir_map[geo_dir]
                best = min(exit_warps, key=lambda w: abs(w.get("x", 0) - px) + abs(w.get("y", 0) - py))
        else:
            # No direction_hint at all — try map geography before nearest warp
            geo_dir = _get_geography_direction(current_map_name, direction_hint or "")
            if geo_dir:
                dir_map = {"north": "press_up", "south": "press_down",
                           "west": "press_left", "east": "press_right"}
                print(f"  [GPS-exec] No hint, geography says {geo_dir} → {dir_map[geo_dir]}")
                return dir_map[geo_dir]
            best = min(exit_warps, key=lambda w: abs(w.get("x", 0) - px) + abs(w.get("y", 0) - py))
        wx, wy = best.get("x", 0), best.get("y", 0)
        dx = wx - px
        dy = wy - py

        if abs(dx) >= abs(dy):
            primary = "press_right" if dx > 0 else "press_left"
            secondary = "press_down" if dy > 0 else "press_up"
        else:
            primary = "press_down" if dy > 0 else "press_up"
            secondary = "press_right" if dx > 0 else "press_left"
        dir_to_delta = {
            "press_up": (0, -1), "press_down": (0, 1),
            "press_left": (-1, 0), "press_right": (1, 0),
        }
        # Check walkability of the first step toward the warp
        pdx, pdy = dir_to_delta[primary]
        nx, ny = px + pdx, py + pdy
        is_warp_tile = any(w.get("x") == nx and w.get("y") == ny for w in exit_warps)
        # Also check if the next tile is a warp leading to an avoid map
        # (e.g., Oak's Lab doormat in Pallet Town when we just exited)
        next_is_avoid_warp = False
        if avoid:
            for w in state.get("warps", []):
                if w.get("x") == nx and w.get("y") == ny and w.get("dest_name") in avoid:
                    next_is_avoid_warp = True
                    break
        if next_is_avoid_warp:
            pass  # treat as blocked, try secondary
        elif is_warp_tile or is_walkable(state, nx, ny):
            return primary
        # Primary blocked — try secondary
        sdx, sdy = dir_to_delta[secondary]
        snx, sny = px + sdx, py + sdy
        is_warp_tile_2 = any(w.get("x") == snx and w.get("y") == sny for w in exit_warps)
        next_is_avoid_warp_2 = False
        if avoid:
            for w in state.get("warps", []):
                if w.get("x") == snx and w.get("y") == sny and w.get("dest_name") in avoid:
                    next_is_avoid_warp_2 = True
                    break
        if next_is_avoid_warp_2:
            pass  # treat as blocked
        elif is_warp_tile_2 or is_walkable(state, snx, sny):
            return secondary
        # Both blocked — return primary anyway
        print(f"  [GPS-exec] Exit warp path blocked, returning primary: {primary}")
        return primary
