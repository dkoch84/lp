import io
import math
import os
import threading
import time
import numpy as np
import pygame
import pygame.gfxdraw
from pygame._sdl2 import video as sdl2_video

from lp import arms, scene
from lp.scene import PANEL_BG, fit_text, parse_color
from lpcore.vinyl import packs
from lpcore.vinyl.settings import VinylSettings
from lpcore.vinyl.render import VinylRenderer
from lpcore.vinyl.catalog import (
    DARK_BG, INNER_GROOVE, OUTER_GROOVE, RECORD_SUPERSAMPLE)


TEXT_COLOR = (230, 230, 230)
DIM_TEXT = (80, 80, 80)
ACCENT = (200, 200, 200)

NEEDLE_COLOR = (200, 200, 200)
TONEARM_COLOR = (70, 70, 70)


def tonearm_points(rec_cx, rec_cy, record_size, frac):
    """Where the tonearm sits for a record centred at (rec_cx, rec_cy) with
    radius record_size, ``frac`` of the way through the album: (pivot,
    needle) as integer points. Shared with lp.video, which draws the arm
    itself, so the two can never disagree."""
    groove_range = (OUTER_GROOVE - INNER_GROOVE) * record_size
    needle_r = record_size * OUTER_GROOVE - frac * groove_range
    needle_angle = math.radians(-60)
    needle = (int(rec_cx + needle_r * math.cos(needle_angle)),
              int(rec_cy + needle_r * math.sin(needle_angle)))
    pivot = (int(rec_cx + record_size * 1.15), int(rec_cy - record_size * 0.9))
    return pivot, needle


def arm_surface(pivot, needle):
    """The tonearm as the scenes draw it: a light core in a dark casing, so it
    reads over pale panels and busy records alike. Drawn at three times the
    size and scaled down for smooth edges. Returns (surface, topleft)."""
    pad, up = 8, 3
    left, top = min(pivot[0], needle[0]) - pad, min(pivot[1], needle[1]) - pad
    w = abs(pivot[0] - needle[0]) + 2 * pad
    h = abs(pivot[1] - needle[1]) + 2 * pad
    big = pygame.Surface((w * up, h * up), pygame.SRCALPHA)
    a = pygame.Vector2(pivot[0] - left, pivot[1] - top) * up
    b = pygame.Vector2(needle[0] - left, needle[1] - top) * up
    along = (b - a).normalize() if a != b else pygame.Vector2(1, 0)
    across = pygame.Vector2(-along.y, along.x)
    for color, half, tip in (((25, 25, 28, 205), 3.0, 7.0), ((222, 222, 225, 255), 1.5, 5.0)):
        wide = across * half * up
        pygame.draw.polygon(big, color, (a + wide, b + wide, b - wide, a - wide))
        pygame.draw.circle(big, color, b, tip * up)
    return pygame.transform.smoothscale(big, (w, h)), (left, top)


















# Vinyl cache locations now live in lpcore (re-exported here for api.py et al.).





# --- Nebula noise helpers ---









# --- Nebula palette functions ---
# Each takes (brightness, blend, t1, t2, t3, hue_shift) and returns (r, g, b)




























































class Display:
    def __init__(self, config, player, port=8000, settings=None):
        self.player = player
        self.settings = settings or VinylSettings()
        self.vinyl = VinylRenderer(self.settings)
        self.port = port
        self.config = config.get('display', {})
        self.fullscreen = self.config.get('fullscreen', False)
        self.width = self.config.get('width', 1280)
        self.height = self.config.get('height', 720)
        self.url = self.config.get('url', 'https://lp.example.com')

        self._dirty = True
        # lp.video turns these off to get the frame without the record, or
        # without the arm (it composites those itself); _record_rect is
        # still computed either way.
        self.draw_record = True
        self.draw_arm = True
        self._art_path = None
        self._art_texture = None
        self._status_cache = None
        self._record_angle = 0.0
        self._record_texture = None
        self._record_texture_key = None
        self._grooves_texture = None
        self._grooves_texture_key = None
        self._shine_texture = None
        self._shine_texture_key = None
        self._text_cache = {}
        self._needle_tex = None
        # The scene around the record (lp.scene), rebuilt per album or look.
        self._scene_key = None
        self._scene = None
        self._scene_fonts = None
        self._arm_tex = None
        self._arm_key = None
        self._arm_kit = None         # (key, lp.arms.Arm, its textures)

        self.window = None
        self.renderer = None

        # Screenshot plumbing — request_screenshot() (called from API thread)
        # sets the event; the pygame loop captures the next frame and stores
        # PNG bytes for the requester to read.
        self._screenshot_event = threading.Event()
        self._screenshot_lock = threading.Lock()
        self._screenshot_data = None
        self._record_rect = None  # last-rendered record bounds, for screenshot blur

        player.on('play_start', self._mark_dirty)
        player.on('track_change', self._mark_dirty)
        player.on('album_end', self._mark_dirty)
        player.on('stop', self._mark_dirty)

    def _mark_dirty(self):
        self._dirty = True

    def request_screenshot(self, timeout=8.0):
        """Capture the current frame as PNG bytes. Thread-safe; intended to be
        called from the API thread. Returns bytes on success, None on timeout."""
        print('[share] request_screenshot called', flush=True)
        with self._screenshot_lock:
            self._screenshot_data = None
        self._dirty = True  # force a re-render so we capture the latest state
        self._screenshot_event.set()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._screenshot_lock:
                if self._screenshot_data is not None:
                    n = len(self._screenshot_data)
                    print(f'[share] request_screenshot got {n} bytes', flush=True)
                    return self._screenshot_data or None
            time.sleep(0.05)
        print('[share] request_screenshot TIMED OUT', flush=True)
        return None

    def _capture_screenshot_if_requested(self):
        """Called from the pygame loop, right after present()."""
        if not self._screenshot_event.is_set():
            return
        print('[share] _capture_screenshot_if_requested firing', flush=True)
        self._screenshot_event.clear()
        try:
            surf = self.renderer.to_surface()
            print(f'[share] to_surface size={surf.get_size()}', flush=True)
            # Normalize to the logical render resolution: when the window isn't
            # 16:9 the output is letterboxed, so crop to the centered render area
            # (matching SDL's logical-size scaling) before using logical-space
            # coords like _record_rect.
            ow, oh = surf.get_size()
            if (ow, oh) != (self.width, self.height):
                s = min(ow / self.width, oh / self.height)
                vw, vh = int(self.width * s), int(self.height * s)
                vx, vy = (ow - vw) // 2, (oh - vh) // 2
                surf = surf.subsurface(pygame.Rect(vx, vy, vw, vh)).copy()
                surf = pygame.transform.smoothscale(surf, (self.width, self.height))
                print(f'[share] de-letterboxed to {surf.get_size()}', flush=True)
            if self._record_rect is not None:
                rect = pygame.Rect(self._record_rect).clip(surf.get_rect())
                print(f'[share] record_rect={self._record_rect}, clipped={rect}', flush=True)
                if rect.width > 0 and rect.height > 0:
                    sub = surf.subsurface(rect).copy()
                    print(f'[share] subsurface ok, size={sub.get_size()}', flush=True)
                    if hasattr(pygame.transform, 'gaussian_blur'):
                        sub = pygame.transform.gaussian_blur(sub, 1)
                        print('[share] gaussian_blur ok', flush=True)
                    else:
                        sw, sh = sub.get_size()
                        small = pygame.transform.smoothscale(sub, (sw * 3 // 4, sh * 3 // 4))
                        sub = pygame.transform.smoothscale(small, (sw, sh))
                        print('[share] smoothscale-blur ok', flush=True)
                    surf.blit(sub, rect.topleft)
                    print('[share] blit back ok', flush=True)
            else:
                print('[share] no record_rect set', flush=True)
            # Downscale (or scale-to-fit) 1920×1080. PNG encoding stays small
            # enough and the saved image matches typical TV/display output.
            target_w, target_h = 1920, 1080
            if surf.get_size() != (target_w, target_h):
                surf = pygame.transform.smoothscale(surf, (target_w, target_h))
                print(f'[share] scaled to {target_w}x{target_h}', flush=True)
            buf = io.BytesIO()
            pygame.image.save(surf, buf, 'PNG')
            data = buf.getvalue()
            print(f'[share] PNG encoded: {len(data)} bytes', flush=True)
        except Exception as e:
            import traceback
            print(f'[share] EXCEPTION: {type(e).__name__}: {e}', flush=True)
            traceback.print_exc()
            data = b''
        with self._screenshot_lock:
            self._screenshot_data = data

    def run(self):
        # Tell SDL to use linear filtering when sampling textures. Without this,
        # SDL defaults to nearest-neighbor and the supersampled record texture
        # rotates with stair-stepped edges. Must be set before Renderer is created.
        os.environ.setdefault('SDL_HINT_RENDER_SCALE_QUALITY', '2')

        pygame.init()
        pygame.mixer.quit()  # Release audio device for VLC

        # self.width/height are the FIXED internal render resolution; all layout
        # math lives in that space. The window may be any size or fullscreen — the
        # renderer's logical size scales the render to fit, letterboxing to keep
        # aspect, so the look is identical at every window size.
        self.window = sdl2_video.Window('lp', size=(self.width, self.height))
        self.window.resizable = True
        if self.fullscreen:
            self.window.set_fullscreen(desktop=True)

        try:
            self.renderer = sdl2_video.Renderer(self.window, accelerated=1, vsync=True)
            print(f'display: GPU renderer, render res {self.width}x{self.height} (SS={RECORD_SUPERSAMPLE})', flush=True)
        except pygame.error as e:
            print(f'WARN: GPU renderer unavailable ({e}); falling back to software', flush=True)
            self.renderer = sdl2_video.Renderer(self.window, accelerated=0)

        self.renderer.logical_size = (self.width, self.height)

        # Window events that change the output size (or expose a stale frame) —
        # re-assert logical size and force a redraw, since we only present on dirty.
        resize_events = {getattr(pygame, n) for n in
                         ('WINDOWRESIZED', 'WINDOWSIZECHANGED', 'WINDOWEXPOSED',
                          'WINDOWMAXIMIZED', 'WINDOWRESTORED', 'VIDEORESIZE')
                         if hasattr(pygame, n)}

        self.clock = pygame.time.Clock()

        self._load_fonts()
        self._build_needle_texture()
        self._poll_counter = 0

        running = True
        while running:
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_q:
                        running = False
                    elif event.key == pygame.K_ESCAPE:
                        # Esc leaves fullscreen if in it, otherwise quits.
                        if self.fullscreen:
                            self._toggle_fullscreen()
                        else:
                            running = False
                    elif event.key in (pygame.K_f, pygame.K_F11):
                        self._toggle_fullscreen()
                elif event.type in resize_events:
                    self.renderer.logical_size = (self.width, self.height)
                    self._dirty = True

            self._poll_counter += 1
            if self._poll_counter >= 15:
                self._poll_counter = 0
                new_status = self.player.get_status()
                if new_status != self._status_cache:
                    self._status_cache = new_status
                    self._dirty = True

            playing = self._status_cache and self._status_cache.get('playing')

            if playing:
                self._record_angle = (self._record_angle + 0.8) % 360
                self._dirty = True

            if self._dirty:
                self._dirty = False
                self._render()
                self.renderer.present()
                self._capture_screenshot_if_requested()

            self.clock.tick(30)

        pygame.quit()

    def _toggle_fullscreen(self):
        self.fullscreen = not self.fullscreen
        if self.fullscreen:
            self.window.set_fullscreen(desktop=True)
        else:
            self.window.set_windowed()
        # New output size → recompute the letterbox scale, then redraw.
        self.renderer.logical_size = (self.width, self.height)
        self._dirty = True

    def _load_fonts(self):
        self._font_large = pygame.font.SysFont('sans', int(self.height * 0.03))
        self._font_medium = pygame.font.SysFont('sans', int(self.height * 0.026))
        self._font_small = pygame.font.SysFont('sans', int(self.height * 0.02))
        self._font_idle = pygame.font.SysFont('sans', int(self.height * 0.12))

    def _text_tex(self, key, font, text, color):
        """Get a cached text Texture; re-render only when content/color changes."""
        cached = self._text_cache.get(key)
        if cached and cached[0] == text and cached[1] == color:
            return cached[2], cached[3]
        surf = font.render(text, True, color)
        tex = sdl2_video.Texture.from_surface(self.renderer, surf)
        rect = surf.get_rect()
        self._text_cache[key] = (text, color, tex, rect)
        return tex, rect

    def _build_needle_texture(self):
        """Pre-build the small needle-tip circle as a Texture (drawn each frame)."""
        s = pygame.Surface((9, 9), pygame.SRCALPHA)
        pygame.draw.circle(s, NEEDLE_COLOR, (4, 4), 3)
        self._needle_tex = sdl2_video.Texture.from_surface(self.renderer, s)




























    def _render(self):
        status = self._status_cache or self.player.get_status()

        if not status.get('playing'):
            self._render_idle()
        else:
            self._render_playing(status)

    def _frame_color(self):
        return parse_color(self.settings.frame_color, DARK_BG)

    def _panel_color(self):
        return parse_color(self.settings.panel_color, PANEL_BG)

    def _render_idle(self):
        self._record_rect = None
        self.renderer.draw_color = self._frame_color()
        self.renderer.clear()

        tex, rect = self._text_tex('idle_lp', self._font_idle, 'lp', DIM_TEXT)
        dst = rect.copy()
        dst.center = (self.width // 2, self.height // 2 - int(self.height * 0.05))
        tex.draw(dstrect=dst)

        tex, rect = self._text_tex('idle_url', self._font_small, self.url, DIM_TEXT)
        dst = rect.copy()
        dst.center = (self.width // 2, self.height // 2 + int(self.height * 0.08))
        tex.draw(dstrect=dst)

    @property
    def has_scene(self):
        """False for the look the kiosk has always had, which keeps its own
        drawing code; any other layout, background or font is a scene."""
        st = self.settings
        return (st.layout, st.background, st.font) != ('side', 'plain', 'classic')

    def _render_playing(self, status):
        if self.has_scene:
            self._render_scene(status)
        else:
            self._render_original(status)

    def _build_scene(self, art_path, status):
        """Everything that holds still for a whole album: where things go,
        the backdrop texture, and the sleeve lying over the record."""
        st = self.settings
        if self._scene_fonts is None:
            self._scene_fonts = scene.Fonts()
        cover = scene.load_cover(art_path)
        pal = scene.cover_palette(cover)
        panel = self._panel_color()
        flip = st.layout != 'sleeve'
        w = self.width - (scene.art_width(self.width, self.height) if flip else 0)
        behind, inks = scene.background(st.background, cover, pal, w, self.height, flip, panel)
        spot = scene.place(st.layout, st.font, self._scene_fonts, inks, status,
                           self.width, self.height)
        surf = scene.backdrop(st.layout, st.background, cover, pal, spot,
                              self.width, self.height, panel)
        sleeve = None
        if st.layout == 'sleeve':
            over, at = scene.sleeve_surface(cover, spot, pal)
            tex = sdl2_video.Texture.from_surface(self.renderer, over)
            tex.blend_mode = pygame.BLENDMODE_BLEND
            sleeve = (tex, pygame.Rect(at, over.get_size()), over)
        ground = tuple(behind.reshape(-1, 3).mean(0))
        return (spot, inks, sdl2_video.Texture.from_surface(self.renderer, surf), sleeve, ground)

    def _render_scene(self, status):
        st = self.settings
        art_path, _ = self.player.get_current_song_info()
        key = (art_path, status.get('artist'), status.get('album'), status.get('date'),
               st.layout, st.background, st.font, self._panel_color())
        if key != self._scene_key:
            self._scene = self._build_scene(art_path, status)
            self._scene_key = key
        spot, inks, backdrop, sleeve, ground = self._scene

        self.renderer.draw_color = (0, 0, 0)
        self.renderer.clear()
        backdrop.draw(dstrect=pygame.Rect(0, 0, self.width, self.height))
        for word in spot.words + scene.track_words(spot, st.font, self._scene_fonts, inks, status):
            self._draw_word(word)

        cx, cy = spot.centre
        self._record_rect = pygame.Rect(cx - spot.radius, cy - spot.radius,
                                        2 * spot.radius, 2 * spot.radius)
        if self.draw_record:
            self._draw_record(status, art_path, self._record_rect, spot.radius)
        arm = self.draw_record and self.draw_arm
        in_groove = st.arm == 'groove'      # lies on the record: the sleeve covers it
        if arm and in_groove:
            self._draw_arm(status, art_path, (cx, cy), spot.radius, ground)
        if sleeve:
            sleeve[0].draw(dstrect=sleeve[1])
        if arm and not in_groove:
            self._draw_arm(status, art_path, (cx, cy), spot.radius, ground)

    def _draw_arm(self, status, art_path, centre, radius, ground, wait=False):
        """The tonearm of any look but the original's thin line. ``wait`` for
        a redrawn arm (a video) or keep the record turning (the screen)."""
        frac, kind = self._album_fraction(status), self.settings.arm
        if kind == 'line':
            ends = tonearm_points(*centre, radius, frac)
            if ends != self._arm_key:            # moves a pixel every few seconds
                surf, at = arm_surface(*ends)
                self._arm_tex = (sdl2_video.Texture.from_surface(self.renderer, surf),
                                 pygame.Rect(at, surf.get_size()))
                self._arm_tex[0].blend_mode = pygame.BLENDMODE_BLEND
                self._arm_key = ends
            self._arm_tex[0].draw(dstrect=self._arm_tex[1])
            return
        coloured = kind in arms.COLOURED
        if kind == 'groove':
            ground = None
        key = (kind, radius, coloured and (art_path, ground))
        if self._arm_kit is None or self._arm_kit[0] != key:
            accent = arms.PLAIN_ACCENT
            if coloured:
                accent = arms.accent_color(scene.cover_palette(scene.load_cover(art_path)), ground)
            self._arm_kit = (key, arms.Arm(kind, radius, accent, frac), None)
        _, arm, textures = self._arm_kit
        if arm.refit(frac, wait) or textures is None:
            textures = [self._sprite_texture(sprite) for sprite in arm.sprites]
            self._arm_kit = (key, arm, textures)
        for i, x, y, turn, scale in arm.poses(centre, frac):
            w, h = (n * scale for n in arm.sprites[i].surface.get_size())
            ax, ay = (n * scale for n in arm.sprites[i].anchor)
            textures[i].draw(dstrect=pygame.FRect(x - ax, y - ay, w, h), angle=turn, origin=(ax, ay))

    def _sprite_texture(self, sprite):
        # Smoothed explicitly: from_surface follows SDL's default, which
        # leaves a turned sprite with jagged edges.
        tex = sdl2_video.Texture(self.renderer, sprite.surface.get_size(), depth=32, scale_quality=2)
        tex.update(sprite.surface)
        tex.blend_mode = pygame.BLENDMODE_ADD if sprite.glow else pygame.BLENDMODE_BLEND
        return tex

    def arm_layer(self, status, rect):
        """The tonearm alone within ``rect``, as a Surface with alpha (for
        lp.video). Drawn over black and over white: the difference is what
        shows through, which works with any renderer."""
        art_path, _ = self.player.get_current_song_info()
        ground = self._scene[4] if self.has_scene else self._panel_color()
        shots = []
        for level in (0, 255):
            self.renderer.draw_color = (level, level, level)
            self.renderer.clear()
            self._draw_arm(status, art_path, self._record_rect.center,
                           self._record_rect.width // 2, ground, wait=True)
            self.renderer.present()
            shots.append(pygame.surfarray.array3d(
                self.renderer.to_surface().subsurface(rect)).astype(np.float32))
        alpha = np.clip(255 - (shots[1] - shots[0]).mean(2), 0, 255)
        shown = alpha
        if self.has_scene and self._scene[3] and self.settings.arm == 'groove':
            # The caller's frame already has the sleeve on it: hide what it covers.
            _, at, sleeve = self._scene[3]
            cover = pygame.Surface(rect.size, pygame.SRCALPHA, 32)
            cover.blit(sleeve, (at.x - rect.x, at.y - rect.y))
            shown = alpha * (1 - pygame.surfarray.array_alpha(cover) / 255)
        out = pygame.Surface(rect.size, pygame.SRCALPHA, 32)
        color = shots[0] * 255 / np.maximum(alpha, 1)[..., None]
        pygame.surfarray.blit_array(out, np.clip(color, 0, 255).astype(np.uint8))
        pygame.surfarray.pixels_alpha(out)[:] = shown.astype(np.uint8)
        return out

    def _draw_word(self, word):
        if not word.text:
            return
        cached = self._text_cache.get(('scene', word.slot))
        look = (word.text, word.color, word.font)
        if cached is None or cached[0] != look:
            surf = word.font.render(word.text, True, word.color)
            cached = (look, sdl2_video.Texture.from_surface(self.renderer, surf), surf.get_size())
            self._text_cache[('scene', word.slot)] = cached
        _, tex, (w, h) = cached
        x = word.x - w if word.right else word.x
        tex.draw(dstrect=pygame.Rect(x, word.baseline - word.font.get_ascent(), w, h))

    @staticmethod
    def _album_fraction(status):
        progress = status.get('progress', {})
        total = progress.get('album_duration', 0)
        return min(progress.get('elapsed', 0) / total, 1.0) if total > 0 else 0.0

    def _render_original(self, status):
        self.renderer.draw_color = self._frame_color()
        self.renderer.clear()

        art_width = int(self.height * 1.0)
        if art_width > int(self.width * 0.56):
            art_width = int(self.width * 0.56)
        meta_x = art_width
        meta_width = self.width - art_width

        # Album art — upload to a Texture once per art change
        art_path, _ = self.player.get_current_song_info()
        if art_path != self._art_path:
            self._art_path = art_path
            self._art_texture = None
            if art_path:
                try:
                    img = pygame.image.load(art_path)
                    art_surf = pygame.transform.smoothscale(img, (art_width, self.height))
                    self._art_texture = sdl2_video.Texture.from_surface(self.renderer, art_surf)
                except Exception:
                    self._art_texture = None

        if self._art_texture:
            self._art_texture.draw(dstrect=pygame.Rect(0, 0, art_width, self.height))
        else:
            self.renderer.draw_color = self._panel_color()
            self.renderer.fill_rect(pygame.Rect(0, 0, art_width, self.height))

        # Metadata panel
        self.renderer.draw_color = self._panel_color()
        self.renderer.fill_rect(pygame.Rect(meta_x, 0, meta_width, self.height))

        pad = int(meta_width * 0.08)
        x = meta_x + pad
        y = int(self.height * 0.08)

        # Artist
        if status.get('artist'):
            tex, rect = self._text_tex('artist', self._font_large, status['artist'], TEXT_COLOR)
            tex.draw(dstrect=pygame.Rect(x, y, rect.w, rect.h))
            y += rect.h + int(self.height * 0.015)

        # Album
        if status.get('album'):
            tex, rect = self._text_tex('album', self._font_large, status['album'], ACCENT)
            tex.draw(dstrect=pygame.Rect(x, y, rect.w, rect.h))
            y += rect.h + int(self.height * 0.012)

        # Year
        date = status.get('date') or ''
        year = date[:4] if len(date) >= 4 else date
        track_title = status.get('track_title')
        if year:
            tex, rect = self._text_tex('year', self._font_medium, year, DIM_TEXT)
            tex.draw(dstrect=pygame.Rect(x, y, rect.w, rect.h))
            # Tight gap when the track line follows, so year and track read as
            # one block under the album rather than as two loose lines.
            y += rect.h + int(self.height * (0.008 if track_title else 0.02))

        # Track: dim "n/total", then the title. This is the only line up here
        # that changes mid-album, and the number doubles as a position readout
        # (the needle shows where in the SIDE you are, not which track).
        if track_title:
            tx = x
            number, total = status.get('track_number') or 0, status.get('total_tracks') or 0
            if number and total:
                tex, rect = self._text_tex('track_no', self._font_medium,
                                           f'{number}/{total}', DIM_TEXT)
                tex.draw(dstrect=pygame.Rect(tx, y, rect.w, rect.h))
                tx += rect.w + int(meta_width * 0.035)

            title = fit_text(self._font_medium, track_title,
                             (meta_x + meta_width - pad) - tx)
            tex, rect = self._text_tex('track_title', self._font_medium, title, TEXT_COLOR)
            tex.draw(dstrect=pygame.Rect(tx, y, rect.w, rect.h))
            y += rect.h + int(self.height * 0.02)

        # Spinning record — size to fit remaining space
        remaining_h = self.height - y - int(self.height * 0.06)
        max_by_width = (meta_width - pad * 2) // 2
        record_size = min(remaining_h // 2, max_by_width)
        record_size = max(record_size, 40)

        rec_cx = meta_x + meta_width // 2
        rec_cy = y + record_size + int(self.height * 0.01)
        d = record_size * 2
        rec_dst = pygame.Rect(rec_cx - record_size, rec_cy - record_size, d, d)
        self._record_rect = rec_dst
        if not self.draw_record:
            return

        self._draw_record(status, art_path, rec_dst, record_size)

        if not self.draw_arm:
            return
        if self.settings.arm != 'line':
            self._draw_arm(status, art_path, (rec_cx, rec_cy), record_size, self._panel_color())
            return

        # Needle: drawn on top, not rotating with the record
        frac = self._album_fraction(status)
        (pivot_x, pivot_y), (needle_x, needle_y) = tonearm_points(rec_cx, rec_cy, record_size, frac)

        # Tonearm: two parallel lines to simulate the old width=2
        self.renderer.draw_color = TONEARM_COLOR
        self.renderer.draw_line((pivot_x, pivot_y), (needle_x, needle_y))
        self.renderer.draw_line((pivot_x, pivot_y + 1), (needle_x, needle_y + 1))

        # Needle dot: pre-built tiny texture
        self._needle_tex.draw(dstrect=pygame.Rect(needle_x - 4, needle_y - 4, 9, 9))

    def _draw_record(self, status, art_path, rec_dst, record_size):
        """The spinning disc: body, grooves and the shine that stays put."""
        progress = status.get('progress', {})
        album_dur = progress.get('album_duration', 0)
        boundaries = progress.get('track_boundaries', [])
        with self.player._lock:
            album_path = self.player.album_path

        # Body: supersampled texture, GPU downscales 2:1 during draw.
        body_key = (album_path, packs.revision(), self.settings.style, self.settings.label,
                    self.settings.brightness, record_size, 'body',
                    self.settings.label_ring, self.settings.label_text, self.settings.label_font,
                    self.settings.artist_color, self.settings.album_color,
                    self.settings.decor1, self.settings.decor1_color,
                    self.settings.decor2, self.settings.decor2_color,
                    tuple(self.settings.effects),
                    status.get('artist'), status.get('album'))
        if body_key != self._record_texture_key:
            self._record_texture_key = body_key
            record_surf = self.vinyl.build_record(record_size * RECORD_SUPERSAMPLE,
                                             boundaries, album_dur, art_path, album_path,
                                             status.get('artist'), status.get('album'))
            self._record_texture = sdl2_video.Texture.from_surface(self.renderer, record_surf)

        # Grooves overlay: display-resolution texture, no GPU downscale,
        # rotated with the body. Avoids moiré from sampling dense rings.
        style = self.vinyl.get_vinyl_style(album_path) or {'type': 'black'}
        grooves_key = (style.get('type'), style.get('color'), style.get('variant'),
                       self.settings.brightness, self.settings.grooves, record_size, tuple(boundaries))
        if grooves_key != self._grooves_texture_key:
            self._grooves_texture_key = grooves_key
            grooves_surf, blend_mode = self.vinyl.build_grooves_overlay(record_size, style, boundaries, album_dur)
            self._grooves_texture = sdl2_video.Texture.from_surface(self.renderer, grooves_surf)
            self._grooves_texture.blend_mode = (
                pygame.BLENDMODE_ADD if blend_mode == 'add' else pygame.BLENDMODE_BLEND)

        # Specular shine: built per (style type, brightness, size) — independent
        # of rotation and album, since it's the fixed room-light reflection.
        shine_key = (style.get('type'), (style.get('sub') or {}).get('type'), self.settings.brightness,
                     self.settings.label_ring, record_size)
        if shine_key != self._shine_texture_key:
            self._shine_texture_key = shine_key
            shine_surf = self.vinyl.build_shine_overlay(record_size, style)
            self._shine_texture = sdl2_video.Texture.from_surface(self.renderer, shine_surf)
            self._shine_texture.blend_mode = pygame.BLENDMODE_BLEND

        self._record_texture.draw(dstrect=rec_dst, angle=self._record_angle)
        self._grooves_texture.draw(dstrect=rec_dst, angle=self._record_angle)
        # Drawn WITHOUT angle — the reflection stays fixed as the disc spins.
        self._shine_texture.draw(dstrect=rec_dst)
