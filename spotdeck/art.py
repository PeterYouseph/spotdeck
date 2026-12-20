"""Terminal album art, animated vinyl, full-panel visualizer, and GIF canvas renderer."""

from __future__ import annotations

import hashlib
import math
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image, ImageSequence
from rich.style import Style
from rich.text import Text

VISUAL_MODES: tuple[str, ...] = ("art", "vinyl", "visualizer", "canvas")
VISUAL_MODE_LABELS: dict[str, str] = {
    "art": "Album Art",
    "vinyl": "Animated Vinyl",
    "visualizer": "Full Visualizer",
    "canvas": "Animated Canvas (GIF)",
}


def render_image_to_text(image: Image.Image, width: int = 24, height_rows: int = 12) -> Text:
    """Render a PIL image into crisp truecolor Unicode half-block ('▀') Rich Text."""
    pixel_height = height_rows * 2
    img = image.convert("RGB").resize((width, pixel_height), Image.Resampling.LANCZOS)
    out = Text()

    for y in range(0, pixel_height, 2):
        for x in range(width):
            top = img.getpixel((x, y))
            bot = img.getpixel((x, min(y + 1, pixel_height - 1)))
            assert isinstance(top, tuple) and isinstance(bot, tuple)
            r1, g1, b1 = top[:3]
            r2, g2, b2 = bot[:3]
            out.append(
                "▀",
                Style(
                    color=f"rgb({r1},{g1},{b1})",
                    bgcolor=f"rgb({r2},{g2},{b2})",
                ),
            )
        if y + 2 < pixel_height:
            out.append("\n")
    return out


def generate_placeholder_image(seed: str, width: int = 24, height_rows: int = 12) -> Image.Image:
    """Generate a vibrant deterministic gradient cover image when offline or in demo mode."""
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    c1 = (40 + digest[0] % 180, 60 + digest[1] % 160, 80 + digest[2] % 170)
    c2 = (20 + digest[3] % 140, 140 + digest[4] % 110, 80 + digest[5] % 160)
    accent = (29, 185, 84)

    px_h = height_rows * 2
    img = Image.new("RGB", (width, px_h))
    cx, cy = width / 2.0, px_h / 2.0
    radius = min(width, px_h) * 0.34

    for y in range(px_h):
        for x in range(width):
            t = (x / max(1, width - 1) + y / max(1, px_h - 1)) / 2.0
            r = int(c1[0] * (1 - t) + c2[0] * t)
            g = int(c1[1] * (1 - t) + c2[1] * t)
            b = int(c1[2] * (1 - t) + c2[2] * t)
            dist = ((x - cx) ** 2 + (y - cy) ** 2) ** 0.5
            if abs(dist - radius) < 1.35:
                r, g, b = accent
            elif dist < radius * 0.28:
                r, g, b = (18, 18, 22)
            img.putpixel((x, y), (r, g, b))
    return img


def generate_placeholder_art(seed: str, width: int = 24, height_rows: int = 12) -> Text:
    img = generate_placeholder_image(seed, width=width, height_rows=height_rows)
    return render_image_to_text(img, width=width, height_rows=height_rows)


def extract_palette(image: Image.Image) -> tuple[tuple[int, int, int], tuple[int, int, int]]:
    """Extract two vivid accent colors from an album cover for animated visuals."""
    small = image.convert("RGB").resize((8, 8), Image.Resampling.BILINEAR)
    samples: list[tuple[int, int, int]] = []
    for y in range(8):
        for x in range(8):
            px = small.getpixel((x, y))
            assert isinstance(px, tuple)
            samples.append((int(px[0]), int(px[1]), int(px[2])))
    # Sort by colorfulness (max - min channel) to avoid dull gray backgrounds
    samples.sort(key=lambda c: (max(c) - min(c)) + sum(c) * 0.15, reverse=True)
    primary = samples[0] if samples else (29, 185, 84)
    secondary = samples[min(12, len(samples) - 1)] if len(samples) > 1 else (56, 139, 253)
    if sum(primary) < 120:
        primary = (29, 185, 84)
    if sum(secondary) < 90:
        secondary = (88, 166, 255)
    return primary, secondary


def _build_vinyl_frame(
    base_img: Image.Image,
    phase: float,
    palette: tuple[tuple[int, int, int], tuple[int, int, int]],
    width: int,
    height_rows: int,
) -> Text:
    """Composite a spinning vinyl record with rotating specular sheen and cover center label."""
    px_h = height_rows * 2
    cover = base_img.convert("RGB").resize((width, px_h), Image.Resampling.LANCZOS)
    frame = Image.new("RGB", (width, px_h), (14, 17, 22))
    cx, cy = (width - 1) / 2.0, (px_h - 1) / 2.0
    outer_r = min(width, px_h) * 0.47
    label_r = outer_r * 0.48
    hole_r = outer_r * 0.12
    c1, c2 = palette

    for y in range(px_h):
        for x in range(width):
            dx, dy = x - cx, y - cy
            dist = math.hypot(dx, dy)
            angle = math.atan2(dy, dx)
            if dist <= hole_r:
                rgb = (14, 17, 22)
            elif dist <= label_r:
                # Rotate center label sampling smoothly with phase
                rot_x = int(round(cx + dx * math.cos(phase) - dy * math.sin(phase)))
                rot_y = int(round(cy + dx * math.sin(phase) + dy * math.cos(phase)))
                rx = max(0, min(width - 1, rot_x))
                ry = max(0, min(px_h - 1, rot_y))
                px = cover.getpixel((rx, ry))
                assert isinstance(px, tuple)
                rgb = (int(px[0]), int(px[1]), int(px[2]))
            elif dist <= outer_r:
                # Vinyl grooves + animated rotating light sheen
                groove = 12 if int(dist * 1.8) % 2 == 0 else 0
                sheen = max(0.0, math.cos(2.0 * (angle - phase))) ** 4
                r = min(255, int(20 + groove + sheen * (c1[0] * 0.55 + 40)))
                g = min(255, int(22 + groove + sheen * (c1[1] * 0.55 + 40)))
                b = min(255, int(26 + groove + sheen * (c1[2] * 0.55 + 40)))
                rgb = (r, g, b)
            else:
                # Subtle pulsing ambient glow behind vinyl
                falloff = max(0.0, 1.0 - (dist - outer_r) / max(1.0, outer_r * 0.55))
                pulse = 0.22 + 0.12 * math.sin(phase + angle)
                glow = falloff * pulse
                rgb = (
                    int(14 + c2[0] * glow),
                    int(17 + c2[1] * glow),
                    int(22 + c2[2] * glow),
                )
            frame.putpixel((x, y), rgb)
    return render_image_to_text(frame, width=width, height_rows=height_rows)


def _build_plasma_canvas_frame(
    seed: str,
    phase: float,
    palette: tuple[tuple[int, int, int], tuple[int, int, int]],
    width: int,
    height_rows: int,
) -> Text:
    """Procedural animated ambient wave canvas derived from the album's real color palette."""
    px_h = height_rows * 2
    frame = Image.new("RGB", (width, px_h))
    c1, c2 = palette
    seed_offset = (sum(ord(ch) for ch in seed) % 19) * 0.3

    for y in range(px_h):
        ny = y / max(1, px_h - 1)
        for x in range(width):
            nx = x / max(1, width - 1)
            v1 = math.sin(nx * 5.2 + phase + seed_offset)
            v2 = math.cos(ny * 4.6 - phase * 1.2)
            v3 = math.sin((nx + ny) * 4.0 + phase * 0.8)
            mix = max(0.0, min(1.0, (v1 + v2 + v3 + 3.0) / 6.0))
            vignette = 0.55 + 0.45 * math.sin(nx * math.pi) * math.sin(ny * math.pi)
            r = int((c1[0] * mix + c2[0] * (1.0 - mix)) * vignette)
            g = int((c1[1] * mix + c2[1] * (1.0 - mix)) * vignette)
            b = int((c1[2] * mix + c2[2] * (1.0 - mix)) * vignette)
            frame.putpixel((x, y), (r, g, b))
    return render_image_to_text(frame, width=width, height_rows=height_rows)


def render_full_visualizer(
    seed: str,
    frame_idx: int,
    is_playing: bool,
    palette: tuple[tuple[int, int, int], tuple[int, int, int]],
    width: int = 26,
    height_rows: int = 11,
) -> Text:
    """Render a full-panel truecolor animated equalizer using album palette colors."""
    px_h = height_rows * 2
    img = Image.new("RGB", (width, px_h), (14, 17, 22))
    c1, c2 = palette
    seed_off = sum(ord(ch) for ch in seed) % 29
    t = frame_idx * 0.42

    for x in range(width):
        if x % 2 == 1:
            continue
        if not is_playing:
            bar_h = 2
        else:
            wave = (
                math.sin(t + x * 0.45 + seed_off) * 0.42
                + math.cos(t * 1.35 - x * 0.3) * 0.35
                + 0.58
            )
            center_bias = 1.0 - abs((x - width / 2.0) / max(1.0, width / 1.6)) * 0.3
            level = max(0.08, min(0.98, wave * center_bias))
            bar_h = max(2, int(level * px_h))

        top_y = px_h - bar_h
        for y in range(top_y, px_h):
            grad = (px_h - 1 - y) / max(1, px_h - 1)
            r = int(c2[0] * (1.0 - grad) + c1[0] * grad)
            g = int(c2[1] * (1.0 - grad) + c1[1] * grad)
            b = int(c2[2] * (1.0 - grad) + c1[2] * grad)
            if y == top_y and is_playing:
                r, g, b = min(255, r + 55), min(255, g + 55), min(255, b + 55)
            img.putpixel((x, y), (r, g, b))
    return render_image_to_text(img, width=width, height_rows=height_rows)


class AlbumArtRenderer:
    """Downloads, caches, and renders album art, animated vinyl, visualizer, and GIF canvases."""

    def __init__(self, cache_dir: Path, canvases_dir: Path | None = None) -> None:
        self.cache_dir = cache_dir / "art"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.canvases_dir = canvases_dir
        self._mem: dict[tuple[str, int, int], Text] = {}
        self._img_mem: dict[tuple[str, int, int], Image.Image] = {}
        self._palette_mem: dict[str, tuple[tuple[int, int, int], tuple[int, int, int]]] = {}
        self._vinyl_frames: dict[tuple[str, int, int], list[Text]] = {}
        self._canvas_frames: dict[tuple[str, int, int], list[Text]] = {}
        self._http = httpx.Client(timeout=4.0)

    def close(self) -> None:
        self._http.close()

    def has_cached_mode(
        self,
        *,
        mode: str,
        track_id: str,
        image_url: str,
        fallback_seed: str,
        width: int = 26,
        height_rows: int = 11,
    ) -> bool:
        """Return True if rendering this mode will be an instant O(1) memory hit."""
        key = (image_url or fallback_seed, width, height_rows)
        if mode == "art":
            return key in self._mem
        if mode == "visualizer":
            return key in self._img_mem
        if mode == "vinyl":
            return key in self._vinyl_frames
        gif_path = self._find_gif_canvas(track_id)
        ckey = (str(gif_path) if gif_path else f"plasma:{fallback_seed}", width, height_rows)
        return ckey in self._canvas_frames

    def _load_base_image(
        self, image_url: str, fallback_seed: str, width: int, height_rows: int
    ) -> Image.Image:
        key = (image_url or fallback_seed, width, height_rows)
        if key in self._img_mem:
            return self._img_mem[key]

        if not image_url:
            img = generate_placeholder_image(fallback_seed, width=width, height_rows=height_rows)
            self._img_mem[key] = img
            self._palette_mem[fallback_seed] = extract_palette(img)
            return img

        img_hash = hashlib.sha256(image_url.encode("utf-8")).hexdigest()[:20]
        file_path = self.cache_dir / f"{img_hash}.img"
        try:
            if file_path.exists():
                raw_bytes = file_path.read_bytes()
            else:
                resp = self._http.get(image_url)
                resp.raise_for_status()
                raw_bytes = resp.content
                file_path.write_bytes(raw_bytes)
            img = Image.open(BytesIO(raw_bytes)).convert("RGB")
        except Exception:
            img = generate_placeholder_image(fallback_seed, width=width, height_rows=height_rows)

        self._img_mem[key] = img
        self._palette_mem[fallback_seed] = extract_palette(img)
        return img

    def render(
        self, image_url: str, fallback_seed: str, width: int = 24, height_rows: int = 12
    ) -> Text:
        cache_key = (image_url or fallback_seed, width, height_rows)
        if cache_key in self._mem:
            return self._mem[cache_key]
        img = self._load_base_image(image_url, fallback_seed, width, height_rows)
        rendered = render_image_to_text(img, width=width, height_rows=height_rows)
        self._mem[cache_key] = rendered
        return rendered

    def _find_gif_canvas(self, track_id: str) -> Path | None:
        if not self.canvases_dir or not self.canvases_dir.is_dir():
            return None
        if track_id:
            exact = self.canvases_dir / f"{track_id}.gif"
            if exact.is_file():
                return exact
        gifs = sorted(self.canvases_dir.glob("*.gif"))
        return gifs[0] if gifs else None

    def render_mode_frame(
        self,
        *,
        mode: str,
        track_id: str,
        image_url: str,
        fallback_seed: str,
        frame_idx: int,
        is_playing: bool,
        width: int = 26,
        height_rows: int = 11,
    ) -> Text:
        """Render the current visual frame for any visual mode ('art', 'vinyl', 'visualizer', 'canvas')."""
        if mode == "art":
            return self.render(image_url, fallback_seed, width=width, height_rows=height_rows)

        base_img = self._load_base_image(image_url, fallback_seed, width, height_rows)
        palette = self._palette_mem.get(fallback_seed) or extract_palette(base_img)

        if mode == "visualizer":
            return render_full_visualizer(
                fallback_seed,
                frame_idx,
                is_playing,
                palette,
                width=width,
                height_rows=height_rows,
            )

        if mode == "vinyl":
            vkey = (image_url or fallback_seed, width, height_rows)
            if vkey not in self._vinyl_frames:
                self._vinyl_frames[vkey] = [
                    _build_vinyl_frame(
                        base_img,
                        (i / 12.0) * math.tau,
                        palette,
                        width=width,
                        height_rows=height_rows,
                    )
                    for i in range(12)
                ]
            frames = self._vinyl_frames[vkey]
            idx = frame_idx % len(frames) if is_playing else 0
            return frames[idx]

        # mode == "canvas": real .gif loop if available, otherwise animated album-palette plasma
        gif_path = self._find_gif_canvas(track_id)
        ckey = (str(gif_path) if gif_path else f"plasma:{fallback_seed}", width, height_rows)
        if ckey not in self._canvas_frames:
            if gif_path is not None:
                try:
                    gif_img = Image.open(gif_path)
                    decoded = [
                        render_image_to_text(fr.convert("RGB"), width=width, height_rows=height_rows)
                        for _, fr in zip(
                            range(24), ImageSequence.Iterator(gif_img), strict=False
                        )
                    ]
                    if decoded:
                        self._canvas_frames[ckey] = decoded
                except Exception:
                    pass
            if ckey not in self._canvas_frames:
                self._canvas_frames[ckey] = [
                    _build_plasma_canvas_frame(
                        fallback_seed,
                        (i / 12.0) * math.tau,
                        palette,
                        width=width,
                        height_rows=height_rows,
                    )
                    for i in range(12)
                ]
        c_frames = self._canvas_frames[ckey]
        idx = frame_idx % len(c_frames) if is_playing else 0
        return c_frames[idx]
