"""Minecraft-style snow golem state machine, surface attachment, and snowball projectiles."""

from __future__ import annotations

import logging
import math
import random
from typing import List, Optional, Tuple

from PySide6.QtGui import QPainter

from .effects import EffectSystem
from .golem_art import SCARF_COLORS, GolemArtCache, GolemSpriteSet, draw_golem
from .height_map import HeightMapManager
from .window_tracker import Surface

# ---------------------------------------------------------------------------
# Tunable golem constants
# ---------------------------------------------------------------------------
GOLEM_ENABLED = True
GOLEM_COUNT = 3  # Range 0..4
WALK_SPEED_RANGE: Tuple[float, float] = (20.0, 35.0)
WAVE_DISTANCE = 120.0
SCARE_DISTANCE = 36.0
SCARE_LINGER_SEC = 1.5
THROW_INTERVAL_RANGE: Tuple[float, float] = (8.0, 18.0)

STATE_IDLE = 0
STATE_WALK = 1
STATE_WAVE = 2
STATE_SCARED = 3
STATE_FALL = 4


class Snowball:
    """Thrown snowball projectile with gravity."""

    __slots__ = ("x", "y", "prev_y", "vx", "vy", "source_hwnd", "active")

    def __init__(self, x: float, y: float, vx: float, vy: float, source_hwnd: int) -> None:
        self.x = x
        self.y = y
        self.prev_y = y
        self.vx = vx
        self.vy = vy
        self.source_hwnd = source_hwnd
        self.active = True


class SnowGolem:
    """Autonomous snow golem attached to a visible window or taskbar surface."""

    def __init__(
        self,
        sprites: GolemSpriteSet,
        x: float,
        y: float,
        hwnd: int,
        rng: random.Random,
    ) -> None:
        self.sprites = sprites
        self.x = x
        self.y = y
        self.vy = 0.0
        self.vx = 0.0
        self.hwnd = hwnd
        self.rng = rng

        self.state = STATE_IDLE
        self.state_timer = rng.uniform(1.5, 4.0)
        self.facing = 1 if rng.random() < 0.5 else -1
        self.walk_speed = rng.uniform(*WALK_SPEED_RANGE)

        self.anim_t = rng.uniform(0.0, 50.0)
        self.throw_timer = rng.uniform(*THROW_INTERVAL_RANGE)
        self.scare_linger = 0.0
        self.scare_cooldown = 0.0

        self.squash_x = 1.0
        self.squash_y = 1.0
        self.bounce_count = 0
        self.dent_acc = 0.0

        self.look_dir = 0.0
        self.look_target = 0.0
        self.blink_timer = rng.uniform(1.8, 4.5)
        self.blink_amount = 0.0
        self.surface_lost_timer = 0.0
        self._last_top_y = y

    def _find_attached_surface(
        self, surfaces: List[Surface]
    ) -> Optional[Surface]:
        for s in surfaces:
            if s.hwnd == self.hwnd:
                return s
        return None

    def _is_on_visible_segment(self, surf: Surface, x: float) -> Optional[Tuple[float, float]]:
        for seg_l, seg_r in surf.visible_segments:
            if seg_l <= x <= seg_r:
                return seg_l, seg_r
        return None

    def _pick_landing_surface(
        self, surfaces: List[Surface], x: float, prev_y: float, new_y: float, height_map: HeightMapManager
    ) -> Optional[Tuple[Surface, float]]:
        best: Optional[Tuple[Surface, float]] = None
        for s in surfaces:
            seg = self._is_on_visible_segment(s, x)
            if seg is None:
                continue
            if seg[1] - seg[0] < 24.0:
                continue
            pile = height_map._piles.get(s.hwnd)
            surf_y = s.top_y - (pile.height_at(x) if pile is not None else 0.0)
            if prev_y - 6.0 <= surf_y <= new_y + 10.0:
                if best is None or surf_y < best[1]:
                    best = (s, surf_y)
        return best

    def _respawn(
        self,
        surfaces: List[Surface],
        screen_w: float,
        height_map: HeightMapManager,
        others: Optional[List["SnowGolem"]] = None,
    ) -> None:
        # Spread golems across distinct window surfaces first, then taskbar, >= 60 px apart
        occupied_hwnds = {g.hwnd for g in others if g is not self} if others else set()
        candidates: List[Tuple[Surface, Tuple[float, float]]] = []
        fresh_candidates: List[Tuple[Surface, Tuple[float, float]]] = []
        taskbar_cands: List[Tuple[Surface, Tuple[float, float]]] = []
        for s in surfaces:
            for seg in s.visible_segments:
                if seg[1] - seg[0] >= 48.0:
                    if s.is_taskbar:
                        taskbar_cands.append((s, seg))
                    else:
                        candidates.append((s, seg))
                        if s.hwnd not in occupied_hwnds:
                            fresh_candidates.append((s, seg))

        pool = fresh_candidates or candidates or taskbar_cands
        if pool:
            surf, seg = self.rng.choice(pool)
            self.hwnd = surf.hwnd
            margin = min(20.0, (seg[1] - seg[0]) * 0.25)
            lo_x, hi_x = seg[0] + margin, seg[1] - margin
            chosen_x = self.rng.uniform(lo_x, hi_x)
            if others and hi_x > lo_x:
                same_surf_xs = [g.x for g in others if g is not self and g.hwnd == surf.hwnd]
                for _ in range(12):
                    cand_x = self.rng.uniform(lo_x, hi_x)
                    if all(abs(cand_x - ox) >= 60.0 for ox in same_surf_xs):
                        chosen_x = cand_x
                        break
            self.x = chosen_x
            pile = height_map._piles.get(surf.hwnd)
            self.y = surf.top_y - (pile.height_at(self.x) if pile is not None else 0.0)
            self._last_top_y = surf.top_y
            self.surface_lost_timer = 0.0
            self.state = STATE_IDLE
        else:
            self.hwnd = 0
            self.x = self.rng.uniform(40.0, max(60.0, screen_w - 40.0))
            self.y = -20.0
            self.state = STATE_FALL
            logging.getLogger("DesktopSnow").info(
                "Golem spawn fall: reason='no surface' x=%.1f y=%.1f", self.x, self.y
            )

        self.vy = 0.0
        self.vx = 0.0
        self.state_timer = self.rng.uniform(1.5, 3.5)
        self.squash_x = 1.0
        self.squash_y = 1.0
        self.bounce_count = 0

    def update(
        self,
        dt: float,
        surfaces: List[Surface],
        height_map: HeightMapManager,
        effects: EffectSystem,
        snowballs: List[Snowball],
        cursor_x: float,
        cursor_y: float,
        screen_w: float,
        screen_h: float,
    ) -> None:
        if dt <= 0.0:
            return
        self.anim_t += dt

        # Recover squash/stretch smoothly toward (1, 1)
        recover = min(1.0, dt * 10.0)
        self.squash_x += (1.0 - self.squash_x) * recover
        self.squash_y += (1.0 - self.squash_y) * recover

        # Blinking
        self.blink_timer -= dt
        if self.blink_timer <= 0.0:
            if self.blink_timer > -0.14:
                self.blink_amount = 1.0
            else:
                self.blink_amount = 0.0
                self.blink_timer = self.rng.uniform(2.2, 5.5)
        else:
            self.blink_amount = 0.0

        if self.scare_cooldown > 0.0:
            self.scare_cooldown = max(0.0, self.scare_cooldown - dt)

        # Falling state
        if self.state == STATE_FALL:
            prev_y = self.y
            self.vy += 540.0 * dt
            self.x += self.vx * dt
            self.y += self.vy * dt
            self.x = max(16.0, min(screen_w - 16.0, self.x))

            # Stretch slightly while falling fast
            if self.vy > 120.0:
                self.squash_x = 0.88
                self.squash_y = 1.14

            landing = self._pick_landing_surface(
                surfaces, self.x, prev_y, self.y, height_map
            )
            if landing is not None:
                surf, surf_y = landing
                self.y = surf_y
                self.hwnd = surf.hwnd
                effects.spawn_puff(self.x - 4.0, self.y)
                effects.spawn_puff(self.x + 4.0, self.y)
                self.squash_x = 1.24
                self.squash_y = 0.78
                if self.vy > 180.0 and self.bounce_count < 1:
                    self.vy = -self.vy * 0.28
                    self.bounce_count += 1
                else:
                    self.vy = 0.0
                    self.vx = 0.0
                    self.bounce_count = 0
                    self.state = STATE_IDLE
                    self.state_timer = self.rng.uniform(1.0, 2.5)
            elif self.y >= screen_h - 4.0:
                if surfaces:
                    self._respawn(surfaces, screen_w, height_map)
                else:
                    # Stay gently on bottom edge if desktop has zero surfaces
                    self.y = screen_h - 4.0
                    self.vy = 0.0
                    self.vx = 0.0
                    self.state = STATE_IDLE
            return

        # Attached state: verify surface and visible segment with 0.3s grace period
        surf = self._find_attached_surface(surfaces)
        seg = self._is_on_visible_segment(surf, self.x) if surf is not None else None
        if surf is None or seg is None:
            self.surface_lost_timer += dt
            if self.surface_lost_timer < 0.30:
                return
            reason = (
                "attached window gone"
                if surf is None
                else ("no surface" if not surfaces else "segment covered")
            )
            logging.getLogger("DesktopSnow").info(
                "Golem fell: reason=%r hwnd=%d x=%.1f y=%.1f",
                reason,
                self.hwnd,
                self.x,
                self.y,
            )
            self.state = STATE_FALL
            self.vy = 0.0
            self.vx = 0.0
            self.bounce_count = 0
            self.surface_lost_timer = 0.0
            return
        self.surface_lost_timer = 0.0
        self._last_top_y = surf.top_y

        # Follow window X if segment shifted, and follow pile height smoothly (hover-safe)
        seg_l, seg_r = seg
        margin = min(14.0, (seg_r - seg_l) * 0.25)
        self.x = max(seg_l + margin, min(seg_r - margin, self.x))

        pile = height_map._piles.get(surf.hwnd)
        target_y = surf.top_y - (pile.height_at(self.x) if pile is not None else 0.0)
        smooth = min(1.0, dt * 14.0)
        self.y += (target_y - self.y) * smooth

        # Cursor distance check (centered around golem torso)
        dx_c = cursor_x - self.x
        dy_c = cursor_y - (self.y - 26.0 * self.sprites.scale)
        dist_c = math.hypot(dx_c, dy_c)

        if dist_c <= SCARE_DISTANCE and self.scare_cooldown <= 0.0:
            self.scare_linger += dt
            if self.scare_linger >= SCARE_LINGER_SEC:
                self.state = STATE_SCARED
                self.state_timer = 1.1
                self.scare_linger = 0.0
                self.scare_cooldown = 3.0
                self.facing = -1 if dx_c >= 0.0 else 1
                self.squash_x = 0.85
                self.squash_y = 1.18
        else:
            self.scare_linger = max(0.0, self.scare_linger - dt * 1.5)

        if self.state != STATE_SCARED:
            if dist_c <= WAVE_DISTANCE:
                self.state = STATE_WAVE
                self.facing = 1 if dx_c >= 0.0 else -1
                self.look_dir = self.facing * 0.8
            elif self.state == STATE_WAVE:
                self.state = STATE_IDLE
                self.state_timer = self.rng.uniform(1.2, 3.0)

        # State behavior
        if self.state == STATE_SCARED:
            self.state_timer -= dt
            speed = 78.0
            self.x += self.facing * speed * dt
            if self.x <= seg_l + margin:
                self.x = seg_l + margin
                self.facing = 1
            elif self.x >= seg_r - margin:
                self.x = seg_r - margin
                self.facing = -1
            if self.state_timer <= 0.0:
                self.state = STATE_IDLE
                self.state_timer = self.rng.uniform(1.5, 3.0)

        elif self.state == STATE_WALK:
            self.state_timer -= dt
            move = self.facing * self.walk_speed * dt
            self.x += move
            if self.x <= seg_l + margin:
                self.x = seg_l + margin
                self.facing = 1
            elif self.x >= seg_r - margin:
                self.x = seg_r - margin
                self.facing = -1

            # Leave tiny footprint dents in deep snow
            if pile is not None and pile.has_snow:
                self.dent_acc += abs(move)
                if self.dent_acc >= 10.0:
                    self.dent_acc = 0.0
                    col = int(round(self.x - pile.left))
                    if 1 <= col < len(pile.heights) - 1 and pile.heights[col] > 1.5:
                        pile.heights[col] = max(0.0, pile.heights[col] - 0.35)
                        pile.dirty = True

            self.look_dir += (self.facing * 0.6 - self.look_dir) * min(1.0, dt * 6.0)
            if self.state_timer <= 0.0:
                self.state = STATE_IDLE
                self.state_timer = self.rng.uniform(1.8, 4.5)

        elif self.state == STATE_IDLE:
            self.state_timer -= dt
            if self.rng.random() < dt * 0.7:
                self.look_target = self.rng.uniform(-1.0, 1.0)
            self.look_dir += (self.look_target - self.look_dir) * min(1.0, dt * 4.0)

            # Occasional snowball throw
            self.throw_timer -= dt
            if self.throw_timer <= 0.0:
                self.throw_timer = self.rng.uniform(*THROW_INTERVAL_RANGE)
                if len(snowballs) < 12:
                    vx = self.facing * self.rng.uniform(90.0, 175.0)
                    vy = -self.rng.uniform(120.0, 200.0)
                    snowballs.append(
                        Snowball(
                            self.x + self.facing * 10.0,
                            self.y - 26.0 * self.sprites.scale,
                            vx,
                            vy,
                            self.hwnd,
                        )
                    )
                    self.squash_x = 1.12
                    self.squash_y = 0.90

            if self.state_timer <= 0.0 and seg_r - seg_l > 35.0:
                self.state = STATE_WALK
                self.state_timer = self.rng.uniform(2.5, 6.0)
                self.walk_speed = self.rng.uniform(*WALK_SPEED_RANGE)
                if self.rng.random() < 0.35:
                    self.facing *= -1

    def draw(self, painter: QPainter) -> None:
        t = self.anim_t
        tilt_deg = 0.0
        bob_y = 0.0
        wave_angle = 8.0
        sx, sy = self.squash_x, self.squash_y

        if self.state == STATE_WALK:
            tilt_deg = math.sin(t * 9.0) * 5.5
            bob_y = -abs(math.sin(t * 9.0)) * 2.2
        elif self.state == STATE_SCARED:
            tilt_deg = math.sin(t * 16.0) * 8.0
            bob_y = -abs(math.sin(t * 14.0)) * 5.5
        elif self.state == STATE_WAVE:
            wave_angle = -42.0 + math.sin(t * 11.0) * 26.0
        else:
            # Subtle breathing squash
            breath = math.sin(t * 2.2) * 0.025
            sx *= 1.0 + breath
            sy *= 1.0 - breath

        scarf_sway = math.sin(t * 3.4) * 1.1
        draw_golem(
            painter=painter,
            sprites=self.sprites,
            x=self.x,
            y=self.y,
            facing=self.facing,
            tilt_deg=tilt_deg,
            squash_x=sx,
            squash_y=sy,
            look_offset_x=self.look_dir,
            blink_amount=self.blink_amount,
            wave_angle_deg=wave_angle,
            scarf_sway=scarf_sway,
            scared=(self.state == STATE_SCARED),
            bob_y=bob_y,
        )


class GolemManager:
    """Manages active snow golems and thrown snowballs for one monitor overlay."""

    def __init__(self, dpr: float = 1.0, seed: int | None = None) -> None:
        self._dpr = max(1.0, float(dpr))
        self._rng = random.Random(seed)
        self._art = GolemArtCache()
        self._golems: List[SnowGolem] = []
        self._snowballs: List[Snowball] = []
        self._enabled = GOLEM_ENABLED
        self._max_count = GOLEM_COUNT if GOLEM_ENABLED else 0
        self._desired_count = self._pick_desired_count()
        self._spawn_timer: float = 0.4
        self._vary_timer: float = self._rng.uniform(25.0, 45.0)

    def _pick_desired_count(self) -> int:
        if not self._enabled or self._max_count <= 0:
            return 0
        return self._rng.randint(1, self._max_count)

    @property
    def _target_count(self) -> int:
        return self._max_count

    def set_dpr(self, dpr: float) -> None:
        self._dpr = max(1.0, float(dpr))
        for g in self._golems:
            g.sprites = self._art.get(
                self._dpr,
                g.sprites.scale,
                g.sprites.scarf_idx,
                g.sprites.head_scale,
                g.sprites.body_ratio,
            )

    def set_config(self, count: int, enabled: bool) -> None:
        self._enabled = enabled
        self._max_count = max(0, min(4, int(count))) if enabled else 0
        if self._max_count == 0:
            self._desired_count = 0
            self._golems.clear()
        else:
            self._desired_count = min(self._desired_count or 1, self._max_count)
            if len(self._golems) > self._max_count:
                del self._golems[self._max_count:]

    def destroy_in_plow(
        self, plow_x: float, plow_y: float, effects: EffectSystem, radius: float = 34.0
    ) -> int:
        """Destroy any golem hit by the moving snowplow truck, spawning snow puffs."""
        if not self._golems:
            return 0
        destroyed = 0
        kept: List[SnowGolem] = []
        for g in self._golems:
            if abs(g.x - plow_x) <= radius and abs(g.y - plow_y) <= 32.0:
                destroyed += 1
                for _ in range(10):
                    effects.spawn_puff(
                        g.x + self._rng.uniform(-10.0, 10.0),
                        g.y - self._rng.uniform(4.0, 26.0),
                    )
            else:
                kept.append(g)
        if destroyed > 0:
            self._golems = kept
            self._spawn_timer = self._rng.uniform(6.0, 12.0)
        return destroyed

    def scare_from_point(self, x: float, y: float, radius: float = 100.0) -> None:
        """Make any golem within radius hop away from an approaching snowplow."""
        for g in self._golems:
            if g.state in (STATE_FALL, STATE_SCARED):
                continue
            dx = g.x - x
            dy = (g.y - 24.0) - y
            if math.hypot(dx, dy) <= radius:
                g.state = STATE_SCARED
                g.state_timer = 1.15
                g.scare_linger = 0.0
                g.scare_cooldown = 2.5
                g.facing = -1
                g.squash_x = 0.84
                g.squash_y = 1.20

    def _spawn_golem(
        self, surfaces: List[Surface], screen_w: float, height_map: HeightMapManager
    ) -> SnowGolem:
        # Random smaller scales (0.50..0.88) and varied body/head proportions
        scale = self._rng.uniform(0.50, 0.88)
        head_scale = self._rng.uniform(0.88, 1.14)
        body_ratio = self._rng.uniform(0.88, 1.14)
        scarf_idx = self._rng.randrange(len(SCARF_COLORS))
        sprites = self._art.get(self._dpr, scale, scarf_idx, head_scale, body_ratio)
        g = SnowGolem(sprites, screen_w * 0.5, -30.0, 0, self._rng)
        g._respawn(surfaces, screen_w, height_map, others=self._golems)
        return g

    def update(
        self,
        dt: float,
        surfaces: List[Surface],
        height_map: HeightMapManager,
        effects: EffectSystem,
        cursor_x: float,
        cursor_y: float,
        screen_w: float,
        screen_h: float,
    ) -> None:
        if not self._enabled or self._max_count == 0:
            self._golems.clear()
            self._snowballs.clear()
            return

        # Periodically vary desired golem count between 1 and max_count
        self._vary_timer -= dt
        if self._vary_timer <= 0.0:
            self._vary_timer = self._rng.uniform(25.0, 50.0)
            self._desired_count = self._pick_desired_count()
            if len(self._golems) > self._desired_count:
                removed = self._golems.pop()
                effects.spawn_puff(removed.x, removed.y - 12.0)

        # Stagger spawning one at a time
        if len(self._golems) < self._desired_count and surfaces:
            self._spawn_timer -= dt
            if self._spawn_timer <= 0.0:
                self._golems.append(self._spawn_golem(surfaces, screen_w, height_map))
                self._spawn_timer = self._rng.uniform(2.5, 8.0)

        # Prevent golems on the same surface from overlapping each other
        for i in range(len(self._golems)):
            gi = self._golems[i]
            if gi.state != STATE_WALK:
                continue
            for j in range(i + 1, len(self._golems)):
                gj = self._golems[j]
                if gi.hwnd == gj.hwnd and abs(gi.x - gj.x) < 42.0:
                    if gi.x <= gj.x:
                        gi.facing = -1
                        gj.facing = 1
                    else:
                        gi.facing = 1
                        gj.facing = -1

        for g in self._golems:
            g.update(
                dt,
                surfaces,
                height_map,
                effects,
                self._snowballs,
                cursor_x,
                cursor_y,
                screen_w,
                screen_h,
            )

        # Update thrown snowballs
        if self._snowballs:
            alive: List[Snowball] = []
            for sb in self._snowballs:
                sb.prev_y = sb.y
                sb.vy += 320.0 * dt
                sb.x += sb.vx * dt
                sb.y += sb.vy * dt

                landed = False
                if sb.vy > 0.0:
                    for s in surfaces:
                        if s.hwnd == sb.source_hwnd and sb.vy < 90.0:
                            continue
                        if s.left <= sb.x <= s.right:
                            pile = height_map._piles.get(s.hwnd)
                            if pile is not None and pile.is_x_visible(sb.x):
                                sy = s.top_y - pile.height_at(sb.x)
                                if sb.prev_y - 3.0 <= sy <= sb.y + 3.0:
                                    pile.add_snow(sb.x, 5.0)
                                    height_map._refresh_draw_surfaces()
                                    effects.spawn_puff(sb.x, sy)
                                    landed = True
                                    break
                if not landed and 0.0 <= sb.x <= screen_w and sb.y <= screen_h + 10.0:
                    alive.append(sb)
            self._snowballs = alive

    def draw(self, painter: QPainter) -> None:
        if not self._enabled:
            return
        for g in self._golems:
            g.draw(painter)
        for sb in self._snowballs:
            if self._golems:
                pix = self._golems[0].sprites.snowball_pix
                half = self._golems[0].sprites.snowball_half
                painter.drawPixmap(int(sb.x) - half, int(sb.y) - half, pix)
