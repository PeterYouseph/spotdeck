"""Terminal album art renderer using Pillow + Unicode half-block truecolor pixels."""

from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path

import httpx
from PIL import Image
from rich.style import Style
from rich.text import Text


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


def generate_placeholder_art(seed: str, width: int = 24, height_rows: int = 12) -> Text:
    """Generate a vibrant deterministic gradient cover art when offline or in demo mode."""
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    c1 = (40 + digest[0] % 180, 60 + digest[1] % 160, 80 + digest[2] % 170)
    c2 = (20 + digest[3] % 140, 140 + digest[4] % 110, 80 + digest[5] % 160)
    accent = (29, 185, 84)  # Spotify green accent ring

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
    return render_image_to_text(img, width=width, height_rows=height_rows)


class AlbumArtRenderer:
    """Downloads, caches, and renders album art for the terminal."""

    def __init__(self, cache_dir: Path) -> None:
        self.cache_dir = cache_dir / "art"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._mem: dict[tuple[str, int, int], Text] = {}

    def render(
        self, image_url: str, fallback_seed: str, width: int = 24, height_rows: int = 12
    ) -> Text:
        cache_key = (image_url or fallback_seed, width, height_rows)
        if cache_key in self._mem:
            return self._mem[cache_key]

        if not image_url:
            rendered = generate_placeholder_art(
                fallback_seed, width=width, height_rows=height_rows
            )
            self._mem[cache_key] = rendered
            return rendered

        img_hash = hashlib.sha256(image_url.encode("utf-8")).hexdigest()[:20]
        file_path = self.cache_dir / f"{img_hash}.img"

        try:
            if file_path.exists():
                raw_bytes = file_path.read_bytes()
            else:
                resp = httpx.get(image_url, timeout=5.0)
                resp.raise_for_status()
                raw_bytes = resp.content
                file_path.write_bytes(raw_bytes)
            img = Image.open(BytesIO(raw_bytes))
            rendered = render_image_to_text(img, width=width, height_rows=height_rows)
        except Exception:
            rendered = generate_placeholder_art(
                fallback_seed, width=width, height_rows=height_rows
            )

        self._mem[cache_key] = rendered
        return rendered
