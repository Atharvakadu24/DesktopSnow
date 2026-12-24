"""Autonomous red snowplow truck ("Snow Removal Event") across monitors."""

from __future__ import annotations

import logging
import math
import random
from typing import TYPE_CHECKING, List, Optional, Tuple

import numpy as np
from PySide6.QtGui import QPainter

from .effects import EffectSystem
from .golem import GolemManager
from .height_map import MELT_RADIUS, MELT_RATE, MELT_TRIGGER_DISTANCE, HeightMapManager
from .snowplow_art import SnowplowArtCache, SnowplowSpriteSet, draw_berm, draw_snowplow
from .window_tracker import Surface

if TYPE_CHECKING:
    from .overlay_window import OverlayWindow

# ---------------------------------------------------------------------------
# Tunable snowplow constants
# ---------------------------------------------------------------------------
PLOW_ENABLED = True
IDLE_SECONDS_BEFORE_PLOW = 25.0   # Seconds of no snow interaction before auto-plow
COOLDOWN_AFTER_PLOW = 45.0        # Seconds before the next automatic plow run
PLOW_SPEED = 110.0                # Driving speed while plowing (logical px/s)
MIN_PILE_HEIGHT_TO_PLOW = 8.0     # Minimum peak height (px) to trigger auto-plow
MAX_BERM_HEIGHT = 30.0            # Maximum visual height of pushed snow berm (px)
MAX_SURFACES_PER_RUN = 2          # Max surfaces plowed in one automatic event
MAX_SEGMENTS_PER_RUN = 3          # Max visible segments plowed on one surface
MIN_SEGMENT_WIDTH = 120.0         # Skip visible segments narrower than this (px)
MAX_RUN_DURATION_SEC = 60.0       # Watchdog: max total duration of one plow run
MAX_STATE_DURATION_SEC = 20.0     # Watchdog: max time spent in any single state

# Debug overrides (enabled via --debug-plow)
DEBUG_PLOW = False

STATE_IDLE = "IDLE"
STATE_ARRIVE = "ARRIVE"
STATE_PLOW = "PLOW"
STATE_DUMP = "DUMP"
STATE_LEAVE = "LEAVE"
STATE_WAIT_NEXT_SURFACE = "WAIT_NEXT"
STATE_ABORT_FALL = "ABORT_FALL"


class DumpedChunk:
    """Tumbling snow chunk dumped off the edge of a surface."""

    __slots__ = ("x", "y", "vx", "vy", "rot", "rot_speed", "scale", "start_y", "fade_dist", "alpha")

    def __init__(
        self,
        x: float,
        y: float,
        vx: float,
        vy: float,
        rot_speed: float,
        scale: float,
        fade_dist: float,
    ) -> None:
        self.x = x
        self.y = y
        self.vx = vx
        self.vy = vy
        self.rot = 0.0
        self.rot_speed = rot_speed
        self.scale = scale
        self.start_y = y
        self.fade_dist = fade_dist
        self.alpha = 1.0


class SnowplowCoordinator:
    """Coordinates a single global snowplow truck across all monitor overlays."""

    TRUCK_LEN = 84.0
    BLADE_OFFSET_X = 76.0  # Distance from truck rear x to blade scraping front

    def __init__(self, seed: int | None = None) -> None:
        self._rng = random.Random(seed)
        self._art = SnowplowArtCache()

        self.enabled: bool = PLOW_ENABLED
        self.debug_log: bool = DEBUG_PLOW
        self.idle_threshold: float = IDLE_SECONDS_BEFORE_PLOW
        self.min_pile_height: float = MIN_PILE_HEIGHT_TO_PLOW

        self.idle_timer: float = 0.0
        self.cooldown_timer: float = 0.0
        self._check_timer: float = 0.0

        self.state: str = STATE_IDLE
        self._active_overlay: Optional[OverlayWindow] = None
        self._active_hwnd: int = 0
        self._active_identity: Tuple[int, int, str] = (0, 0, "")
        self._active_title: str = ""
        self._run_elapsed: float = 0.0
        self._state_elapsed: float = 0.0
        self._segments_queue: List[Tuple[float, float]] = []
        self._seg_l: float = 0.0
        self._seg_r: float = 0.0
        self._surfaces_done: int = 0
        self._segments_done: int = 0
        self._visited_hwnds: set[int] = set()

        # Truck kinematics & animation
        self.x: float = 0.0
        self.y: float = 0.0
        self.vy: float = 0.0
        self.opacity: float = 1.0
        self.state_timer: float = 0.0
        self.anim_t: float = 0.0
        self.wheel_angle: float = 0.0
        self.squash_x: float = 1.0
        self.squash_y: float = 1.0
        self.blade_raise: float = 0.0
        self.blade_tilt: float = 0.0
        self.exhaust_acc: float = 0.0
        self.spray_acc: float = 0.0
        self.last_scraped_col: int = -1

        # Pushed snow berm state
        self.berm_volume: float = 0.0
        self.berm_height: float = 0.0
        self.berm_width: float = 0.0

        self._chunks: List[DumpedChunk] = []

    def enable_debug_mode(self) -> None:
        self.debug_log = True
        self.idle_threshold = 3.0
        self.min_pile_height = 2.0

    def reset_idle_timer(self) -> None:
        """Reset the global 'last snow interaction' timer."""
        self.idle_timer = 0.0

    def _set_state(self, new_state: str) -> None:
        self.state = new_state
        self._state_elapsed = 0.0
        if self.debug_log:
            print(f"[PLOW] state={new_state} title={self._active_title!r}", flush=True)

    def _score_surface(
        self, surf: Surface, hm: HeightMapManager, min_peak: float
    ) -> Optional[Tuple[float, List[Tuple[float, float]]]]:
        pile = hm._piles.get(surf.hwnd)
        if pile is None or not pile.has_snow:
            return None

        qualifying_segs: List[Tuple[float, float]] = []
        best_peak = 0.0
        best_avg = 0.0
        total_snow = 0.0

        for seg_l, seg_r in surf.visible_segments:
            w = seg_r - seg_l
            if w < MIN_SEGMENT_WIDTH:
                continue
            c0 = max(0, int(math.floor(seg_l - pile.left)))
            c1 = min(len(pile.heights), int(math.ceil(seg_r - pile.left)))
            if c1 - c0 < 10:
                continue
            sub = pile.heights[c0:c1]
            peak = float(np.max(sub))
            avg = float(np.mean(sub))
            best_peak = max(best_peak, peak)
            if w >= 150.0:
                best_avg = max(best_avg, avg)
            if peak >= 1.0:
                qualifying_segs.append((seg_l, seg_r))
                total_snow += float(np.sum(sub))

        if not qualifying_segs:
            return None
        if best_peak < min_peak and best_avg < 4.0:
            return None

        # Prefer regular window tops over taskbar when snow amounts are similar
        score = total_snow * (0.80 if surf.is_taskbar else 1.0)
        return score, qualifying_segs

    def _pick_best_target(
        self, overlays: List[OverlayWindow], min_peak: float
    ) -> Optional[Tuple[OverlayWindow, Surface, List[Tuple[float, float]]]]:
        best: Optional[Tuple[float, OverlayWindow, Surface, List[Tuple[float, float]]]] = None
        for ov in overlays:
            if ov._paused:
                continue
            hm = ov._height_map
            for surf in hm.surfaces:
                if surf.hwnd in self._visited_hwnds:
                    continue
                scored = self._score_surface(surf, hm, min_peak)
                if scored is None:
                    continue
                score, segs = scored
                if best is None or score > best[0]:
                    best = (score, ov, surf, segs)
        if best is None:
            return None
        return best[1], best[2], best[3]

    def call_now(self, overlays: List[OverlayWindow]) -> bool:
        """Start a plow run immediately on the best surface with snow."""
        if self.state != STATE_IDLE:
            return False
        self._visited_hwnds.clear()
        self._surfaces_done = 0
        target = self._pick_best_target(overlays, min_peak=1.5)
        if target is None:
            return False
        self._begin_surface(*target)
        return True

    def _begin_surface(
        self,
        ov: OverlayWindow,
        surf: Surface,
        segs: List[Tuple[float, float]],
    ) -> None:
        self._active_overlay = ov
        self._active_hwnd = surf.hwnd
        self._active_identity = surf.identity
        self._active_title = surf.title
        self._run_elapsed = 0.0
        self._visited_hwnds.add(surf.hwnd)
        self._segments_queue = sorted(segs, key=lambda s: s[0])[:MAX_SEGMENTS_PER_RUN]
        self._segments_done = 0
        self._start_next_segment(surf)

    def _start_next_segment(self, surf: Surface) -> None:
        seg_l, seg_r = self._segments_queue.pop(0)
        self._seg_l = seg_l
        self._seg_r = seg_r
        self._segments_done += 1

        self.berm_volume = 0.0
        self.berm_height = 0.0
        self.berm_width = 0.0
        self.last_scraped_col = -1
        self.opacity = 1.0
        self.blade_raise = 5.0
        self.blade_tilt = 0.0
        self.squash_x = 1.0
        self.squash_y = 1.0

        # If segment starts at screen left edge, drive in from off-screen
        if seg_l <= 6.0:
            self.x = -self.TRUCK_LEN
            self.y = surf.top_y
            self.vy = 0.0
        else:
            self.x = seg_l + 4.0
            self.y = surf.top_y - 44.0
            self.vy = 60.0

        self.state_timer = 0.45
        self._set_state(STATE_ARRIVE)

    def on_clear_all_snow(self) -> None:
        """Dissolve berm into puffs and let the truck finish leaving."""
        self.reset_idle_timer()
        if self.state in (STATE_ARRIVE, STATE_PLOW, STATE_DUMP):
            self._dissolve_berm_to_puffs()
            self._segments_queue.clear()
            self._surfaces_done = MAX_SURFACES_PER_RUN
            self.blade_raise = 6.0
            self.state_timer = 0.35
            self._set_state(STATE_LEAVE)

    def _dissolve_berm_to_puffs(self) -> None:
        if self._active_overlay is not None and self.berm_height > 0.5:
            eff = self._active_overlay._effects
            bx = self.x + self.BLADE_OFFSET_X
            for _ in range(min(14, max(4, int(self.berm_height)))):
                eff.spawn_puff(
                    bx + self._rng.uniform(0.0, max(6.0, self.berm_width)),
                    self.y - self._rng.uniform(1.0, self.berm_height),
                )
        self.berm_volume = 0.0
        self.berm_height = 0.0
        self.berm_width = 0.0

    def _update_berm_geometry(self) -> None:
        if self.berm_volume <= 0.1:
            self.berm_height = 0.0
            self.berm_width = 0.0
            return
        # Volume ~ 0.5 * width * height; grow smoothly up to MAX_BERM_HEIGHT (30 px)
        self.berm_height = min(MAX_BERM_HEIGHT, math.sqrt(self.berm_volume * 0.55))
        self.berm_width = min(44.0, 12.0 + self.berm_height * 0.95)

    def melt_berm_at(
        self, ov: OverlayWindow, cursor_x: float, cursor_y: float, dt: float
    ) -> bool:
        """Allow hover-melt to melt the pushed snow berm during a run."""
        if ov is not self._active_overlay or self.berm_volume <= 0.1:
            return False
        if self.state not in (STATE_PLOW, STATE_DUMP):
            return False

        bx = self.x + self.BLADE_OFFSET_X
        cx = bx + self.berm_width * 0.5
        if abs(cursor_x - cx) > MELT_RADIUS + self.berm_width * 0.5:
            return False
        if not (self.y - self.berm_height - MELT_TRIGGER_DISTANCE <= cursor_y <= self.y + MELT_TRIGGER_DISTANCE):
            return False

        melted = min(self.berm_volume, MELT_RATE * 14.0 * dt)
        self.berm_volume = max(0.0, self.berm_volume - melted)
        self._update_berm_geometry()
        eff = ov._effects
        eff.set_glow(True, cursor_x, cursor_y, dt)
        if self._rng.random() < 0.45:
            eff.spawn_droplet(cx + self._rng.uniform(-8.0, 8.0), self.y - self.berm_height * 0.4)
        if self._rng.random() < 0.30:
            eff.spawn_puff(cx + self._rng.uniform(-8.0, 8.0), self.y - self.berm_height * 0.8)
        self.reset_idle_timer()
        return True

    def update(self, dt: float, overlays: List[OverlayWindow]) -> None:
        if dt <= 0.0:
            return
        self.anim_t += dt

        # Update falling dumped chunks even after truck finishes
        if self._chunks:
            alive: List[DumpedChunk] = []
            for ch in self._chunks:
                ch.vy += 380.0 * dt
                ch.x += ch.vx * dt
                ch.y += ch.vy * dt
                ch.rot += ch.rot_speed * dt
                fallen = ch.y - ch.start_y
                if fallen > ch.fade_dist:
                    ch.alpha = max(0.0, 1.0 - (fallen - ch.fade_dist) / 80.0)
                if ch.alpha > 0.02 and ch.y < 3000.0:
                    alive.append(ch)
            self._chunks = alive

        if self.state == STATE_IDLE:
            if not any(not ov._paused for ov in overlays):
                return
            if not self.enabled:
                return
            if self.cooldown_timer > 0.0:
                self.cooldown_timer = max(0.0, self.cooldown_timer - dt)
                return
            self.idle_timer = min(self.idle_threshold + 5.0, self.idle_timer + dt)
            if self.idle_timer >= self.idle_threshold:
                self._check_timer -= dt
                if self._check_timer <= 0.0:
                    self._check_timer = 2.5
                    self._visited_hwnds.clear()
                    self._surfaces_done = 0
                    target = self._pick_best_target(overlays, self.min_pile_height)
                    if target is not None:
                        self._begin_surface(*target)
            return

        if self.state != STATE_IDLE:
            self._run_elapsed += dt
            self._state_elapsed += dt
            if (
                self._run_elapsed > MAX_RUN_DURATION_SEC
                or self._state_elapsed > MAX_STATE_DURATION_SEC
            ):
                logging.getLogger("DesktopSnow").warning(
                    "Snowplow watchdog aborted stuck run (state=%s, run=%.1fs, state_t=%.1fs)",
                    self.state,
                    self._run_elapsed,
                    self._state_elapsed,
                )
                self._dissolve_berm_to_puffs()
                self._finish_run()
                return

        if self.state == STATE_WAIT_NEXT_SURFACE:
            self.state_timer -= dt
            if self.state_timer <= 0.0:
                target = self._pick_best_target(overlays, self.min_pile_height)
                if target is not None:
                    self._begin_surface(*target)
                else:
                    self._finish_run()
            return

        ov = self._active_overlay
        if ov is None or ov not in overlays or ov._paused:
            if ov is not None:
                self._dissolve_berm_to_puffs()
            self._finish_run()
            return

        # Recover squash/stretch
        rec = min(1.0, dt * 10.0)
        self.squash_x += (1.0 - self.squash_x) * rec
        self.squash_y += (1.0 - self.squash_y) * rec

        if self.state == STATE_ABORT_FALL:
            self.vy += 520.0 * dt
            self.y += self.vy * dt
            self.opacity = max(0.0, self.opacity - dt * 1.8)
            if self.opacity <= 0.02 or self.y > ov.height() + 80.0:
                self._finish_run()
            return

        # Locate attached surface
        hm = ov._height_map
        eff = ov._effects
        surf = next((s for s in hm.surfaces if s.hwnd == self._active_hwnd), None)
        if surf is None or surf.identity != self._active_identity:
            self._dissolve_berm_to_puffs()
            self.vy = 0.0
            self._set_state(STATE_ABORT_FALL)
            return

        # Check if current segment is still visible (not occluded by a front window)
        active_seg: Optional[Tuple[float, float]] = None
        for sl, sr in surf.visible_segments:
            if sr >= self._seg_l + 20.0 and sl <= self._seg_r - 20.0:
                active_seg = (sl, sr)
                break

        if active_seg is None:
            # Segment became covered by another window -> abort cleanly
            self._dissolve_berm_to_puffs()
            self.vy = 0.0
            self._set_state(STATE_ABORT_FALL)
            return

        self._seg_l, self._seg_r = active_seg

        # Emit occasional grey exhaust puffs from rear stack
        self.exhaust_acc += dt * (4.5 if self.state == STATE_PLOW else 2.2)
        while self.exhaust_acc >= 1.0:
            self.exhaust_acc -= 1.0
            eff.spawn_exhaust(self.x + 8.0, self.y - 40.0)

        if self.state == STATE_ARRIVE:
            if self.y < surf.top_y:
                self.vy += 520.0 * dt
                self.y += self.vy * dt
                if self.y >= surf.top_y:
                    self.y = surf.top_y
                    self.vy = 0.0
                    self.squash_x = 1.18
                    self.squash_y = 0.84
                    eff.spawn_puff(self.x + 20.0, self.y)
                    eff.spawn_puff(self.x + 50.0, self.y)
            else:
                self.y = surf.top_y
                if self.x < self._seg_l + 2.0:
                    self.x = min(self._seg_l + 2.0, self.x + PLOW_SPEED * dt)
                    self.wheel_angle += PLOW_SPEED * dt * 6.0
                else:
                    self.state_timer -= dt
                    if self.state_timer <= 0.0:
                        self.blade_raise = 0.0
                        self._set_state(STATE_PLOW)

        elif self.state == STATE_PLOW:
            self.y = surf.top_y
            self.x += PLOW_SPEED * dt
            self.wheel_angle += PLOW_SPEED * dt * 6.0
            self.blade_raise += (0.0 - self.blade_raise) * min(1.0, dt * 10.0)

            # Destroy any golem hit by the moving truck, and scare ones slightly further ahead
            ov._golems.destroy_in_plow(self.x + 56.0, self.y, eff, radius=34.0)
            ov._golems.scare_from_point(self.x + 95.0, self.y - 20.0, radius=70.0)

            # Raise blade slightly over user-built snowballs/snowmen so they are never destroyed
            blade_front = self.x + self.BLADE_OFFSET_X
            pl = ov._phys_rect[0]
            dpr = max(1.0, ov._screen.devicePixelRatio())
            blade_front_phys = pl + blade_front * dpr
            near_user_build = any(
                b.hwnd == surf.hwnd and abs(b.x - blade_front_phys) < 28.0 * dpr
                for b in ov._builder.balls
            ) or any(
                sm.hwnd == surf.hwnd and abs(sm.x - blade_front_phys) < 34.0 * dpr
                for sm in ov._builder.snowmen
            )
            if near_user_build:
                self.blade_raise = 10.0
            pile = hm._piles.get(surf.hwnd)
            scraped_this_frame = 0.0
            if pile is not None and pile.has_snow:
                c_start = max(0, int(math.floor(self._seg_l - pile.left)))
                c_end = min(len(pile.heights) - 1, int(math.ceil(self._seg_r - pile.left)))
                scrape_hi = min(c_end, int(math.floor(blade_front - pile.left)))
                scrape_lo = max(c_start, self.last_scraped_col if self.last_scraped_col >= c_start else c_start)
                if scrape_hi >= scrape_lo:
                    sub = pile.heights[scrape_lo : scrape_hi + 1]
                    vol = float(np.sum(sub))
                    if vol > 0.0:
                        scraped_this_frame += vol
                        sub.fill(0.0)
                        pile.dirty = True
                    # Smooth 6 px taper just ahead of blade so no hard vertical wall appears
                    for ahead in range(1, 7):
                        ac = scrape_hi + ahead
                        if ac <= c_end and pile.heights[ac] > 0.05:
                            factor = ahead / 7.0
                            removed = float(pile.heights[ac]) * (1.0 - factor)
                            pile.heights[ac] *= factor
                            scraped_this_frame += removed
                            pile.dirty = True
                    self.last_scraped_col = scrape_hi + 1
                    if float(np.max(pile.heights)) <= 0.03:
                        pile.heights.fill(0.0)
                        pile.has_snow = False
                        pile.dirty = False
                        hm._refresh_draw_surfaces()

            if scraped_this_frame > 0.0:
                self.berm_volume += scraped_this_frame
                self._update_berm_geometry()
                self.spray_acc += min(3.0, scraped_this_frame * 0.08)
                while self.spray_acc >= 1.0:
                    self.spray_acc -= 1.0
                    eff.spawn_puff(
                        blade_front + self._rng.uniform(-4.0, 10.0),
                        self.y - self._rng.uniform(4.0, max(6.0, self.berm_height)),
                    )

            # Check right edge of visible segment
            if blade_front >= self._seg_r - 2.0:
                self.x = self._seg_r - self.BLADE_OFFSET_X - 2.0
                self._trigger_dump(ov)

        elif self.state == STATE_DUMP:
            self.y = surf.top_y
            self.blade_raise += (8.0 - self.blade_raise) * min(1.0, dt * 10.0)
            self.blade_tilt += (-24.0 - self.blade_tilt) * min(1.0, dt * 10.0)
            self.state_timer -= dt
            if self.state_timer <= 0.0:
                self.state_timer = 0.6
                self._set_state(STATE_LEAVE)

        elif self.state == STATE_LEAVE:
            self.y = surf.top_y
            self.state_timer -= dt
            if self.state_timer <= 0.0:
                # If more visible segments on this surface, jump to next
                if self._segments_queue:
                    self._start_next_segment(surf)
                    return

                self.x += PLOW_SPEED * 1.15 * dt
                self.wheel_angle += PLOW_SPEED * 1.15 * dt * 6.0
                # If surface goes to screen right edge, drive off; otherwise fade out
                if self._seg_r < ov.width() - 12.0:
                    self.opacity = max(0.0, self.opacity - dt * 2.2)

                if self.opacity <= 0.02 or self.x > ov.width() + 20.0:
                    self._surfaces_done += 1
                    if self._surfaces_done < MAX_SURFACES_PER_RUN:
                        self.state_timer = 3.0
                        self._set_state(STATE_WAIT_NEXT_SURFACE)
                    else:
                        self._finish_run()

    def _trigger_dump(self, ov: OverlayWindow) -> None:
        self._set_state(STATE_DUMP)
        self.state_timer = 0.35
        self.squash_x = 1.12
        self.squash_y = 0.88

        edge_x = self._seg_r
        eff = ov._effects
        num_chunks = min(20, max(8, int(self.berm_height * 0.65))) if self.berm_height > 0.5 else 0
        for _ in range(num_chunks):
            self._chunks.append(
                DumpedChunk(
                    x=edge_x + self._rng.uniform(-4.0, 12.0),
                    y=self.y - self._rng.uniform(2.0, max(4.0, self.berm_height * 0.8)),
                    vx=self._rng.uniform(18.0, 68.0),
                    vy=self._rng.uniform(-45.0, 25.0),
                    rot_speed=self._rng.uniform(-6.0, 6.0),
                    scale=self._rng.uniform(0.65, 1.35),
                    fade_dist=self._rng.uniform(140.0, 230.0),
                )
            )
        for _ in range(min(10, max(3, num_chunks // 2))):
            eff.spawn_puff(edge_x + self._rng.uniform(0.0, 14.0), self.y - 6.0)

        self.berm_volume = 0.0
        self.berm_height = 0.0
        self.berm_width = 0.0

    def _finish_run(self) -> None:
        self._active_overlay = None
        self._active_hwnd = 0
        self._active_title = ""
        self._segments_queue.clear()
        self.berm_volume = 0.0
        self.berm_height = 0.0
        self.berm_width = 0.0
        self.idle_timer = 0.0
        self.cooldown_timer = COOLDOWN_AFTER_PLOW
        self._set_state(STATE_IDLE)

    def draw_for_overlay(self, painter: QPainter, ov: OverlayWindow, dpr: float) -> None:
        sprites = self._art.get(dpr)

        # Draw falling dumped chunks on the active/last overlay
        if self._chunks and (ov is self._active_overlay or self._active_overlay is None):
            for ch in self._chunks:
                painter.save()
                painter.setOpacity(ch.alpha)
                painter.translate(ch.x, ch.y)
                painter.rotate(math.degrees(ch.rot))
                painter.scale(ch.scale, ch.scale)
                painter.drawPixmap(-5, -5, sprites.chunk_pix)
                painter.restore()
            painter.setOpacity(1.0)

        if ov is not self._active_overlay:
            return
        if self.state in (STATE_IDLE, STATE_WAIT_NEXT_SURFACE):
            return

        # Subtle suspension bounce while driving + engine rumble shake on arrive
        bounce_y = 0.0
        if self.state == STATE_PLOW or (self.state == STATE_LEAVE and self.state_timer <= 0.0):
            bounce_y = -abs(math.sin(self.anim_t * 16.0)) * 1.4
        elif self.state == STATE_ARRIVE and self.vy == 0.0:
            bounce_y = math.sin(self.anim_t * 45.0) * 0.8

        draw_snowplow(
            painter=painter,
            sprites=sprites,
            x=self.x,
            y=self.y,
            wheel_angle_deg=self.wheel_angle,
            bounce_y=bounce_y,
            squash_x=self.squash_x,
            squash_y=self.squash_y,
            blade_raise_px=self.blade_raise,
            blade_tilt_deg=self.blade_tilt,
            beacon_phase=self.anim_t * 8.0,
            opacity=self.opacity,
        )

        if self.berm_height > 0.5:
            draw_berm(
                painter=painter,
                blade_front_x=self.x + self.BLADE_OFFSET_X,
                ledge_y=self.y,
                berm_height=self.berm_height,
                berm_width=self.berm_width,
                wobble_t=self.anim_t,
            )
