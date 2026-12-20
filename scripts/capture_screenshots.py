"""Regenerate README TUI screenshots and animated GIF using Textual Pilot."""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from rich.color import Color
from textual.widgets import Input

from spotdeck.config import AppConfig
from spotdeck.db import HistoryDB
from spotdeck.spotify import DemoSpotifyClient
from spotdeck.tui import SpotDeckApp

REPO_ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = REPO_ROOT / "docs" / "screenshots"
FONT_REG_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"
FONT_BOLD_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf"

DEFAULT_FG = (230, 237, 243)
DEFAULT_BG = (14, 17, 22)


def _color_to_rgb(color: Color | None, fallback: tuple[int, int, int]) -> tuple[int, int, int]:
    if color is None or color.is_default:
        return fallback
    try:
        triplet = color.get_truecolor()
        return (triplet.red, triplet.green, triplet.blue)
    except Exception:
        return fallback


def render_app_to_pil(app: SpotDeckApp, title: str = "SpotDeck — WSL2 Terminal") -> Image.Image:
    width = app.size.width
    height = app.size.height

    font_reg = ImageFont.truetype(FONT_REG_PATH, 15)
    font_bold = ImageFont.truetype(FONT_BOLD_PATH, 15)
    font_title = ImageFont.truetype(FONT_BOLD_PATH, 13)

    cell_w, cell_h = 9, 19
    pad_x, pad_y, titlebar_h = 14, 12, 34
    img_w = width * cell_w + pad_x * 2
    img_h = height * cell_h + pad_y * 2 + titlebar_h

    img = Image.new("RGB", (img_w, img_h), (22, 27, 34))
    draw = ImageDraw.Draw(img)

    draw.rectangle([0, 0, img_w, titlebar_h], fill=(22, 27, 34))
    draw.line([0, titlebar_h - 1, img_w, titlebar_h - 1], fill=(43, 50, 59), width=1)
    for idx, col in enumerate([(255, 95, 86), (255, 189, 46), (39, 201, 63)]):
        cx, cy = 18 + idx * 18, titlebar_h // 2
        draw.ellipse([cx - 5, cy - 5, cx + 5, cy + 5], fill=col)
    draw.text((img_w // 2 - len(title) * 4, 9), title, font=font_title, fill=(139, 148, 158))
    draw.rectangle([0, titlebar_h, img_w, img_h], fill=DEFAULT_BG)

    strips = app.screen._compositor.render_strips(app.size)
    for row_idx, strip in enumerate(strips):
        if row_idx >= height:
            break
        y0 = titlebar_h + pad_y + row_idx * cell_h
        col_idx = 0
        for seg in strip:
            style = seg.style
            fg = _color_to_rgb(style.color if style else None, DEFAULT_FG)
            bg = _color_to_rgb(style.bgcolor if style else None, DEFAULT_BG)
            if style and style.reverse:
                fg, bg = bg, fg
            if style and style.dim:
                fg = ((fg[0] + bg[0]) // 2, (fg[1] + bg[1]) // 2, (fg[2] + bg[2]) // 2)
            font = font_bold if (style and style.bold) else font_reg

            for ch in seg.text:
                if col_idx >= width:
                    break
                x0 = pad_x + col_idx * cell_w
                if bg != DEFAULT_BG:
                    draw.rectangle([x0, y0, x0 + cell_w, y0 + cell_h], fill=bg)
                if ch == "▀":
                    draw.rectangle([x0, y0, x0 + cell_w, y0 + cell_h // 2], fill=fg)
                    draw.rectangle([x0, y0 + cell_h // 2, x0 + cell_w, y0 + cell_h], fill=bg)
                elif ch == "▄":
                    draw.rectangle([x0, y0, x0 + cell_w, y0 + cell_h // 2], fill=bg)
                    draw.rectangle([x0, y0 + cell_h // 2, x0 + cell_w, y0 + cell_h], fill=fg)
                elif ch == "█":
                    draw.rectangle([x0, y0, x0 + cell_w, y0 + cell_h], fill=fg)
                elif ch in ("\u2b58", "\u2630"):
                    draw.text((x0, y0 + 1), "≡", font=font, fill=fg)
                elif ch != " ":
                    draw.text((x0, y0 + 1), ch, font=font, fill=fg)
                col_idx += 1

    return img


async def capture_all() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        cfg = AppConfig(poll_interval_seconds=60.0)
        db = HistoryDB(tmp_path / "demo.db")
        client = DemoSpotifyClient()
        app = SpotDeckApp(
            client=client,
            config=cfg,
            db=db,
            demo_mode=True,
            open_web_speaker_browser=False,
        )

        frames: list[Image.Image] = []
        durations: list[int] = []

        async with app.run_test(size=(124, 42)) as pilot:
            await pilot.pause(0.3)

            f1 = render_app_to_pil(app, "SpotDeck — 1 · Cockpit (Album Art, Visualizer & Synced Lyrics)")
            f1.save(OUT_DIR / "01-cockpit.png", optimize=True)
            frames.append(f1)
            durations.append(2400)

            await pilot.press("n")
            await pilot.pause(0.3)
            await pilot.press("v")
            await pilot.pause(0.2)
            client.seek(19_000)
            await app._poll_spotify()
            app._tick_ui_clock()
            await pilot.pause(0.2)
            f2 = render_app_to_pil(app, "SpotDeck — 1 · Cockpit (Animated Vinyl & Synced Karaoke)")
            frames.append(f2)
            durations.append(2200)

            await pilot.press("/")
            await pilot.pause(0.2)
            app.query_one("#search-input", Input).value = "e"
            await pilot.press("enter")
            await pilot.pause(0.3)
            await pilot.press("escape")
            await pilot.pause(0.2)
            f3 = render_app_to_pil(app, "SpotDeck — 2 · Search, Vibe DJ & Playlists")
            f3.save(OUT_DIR / "02-search.png", optimize=True)
            frames.append(f3)
            durations.append(2200)

            await pilot.press("3")
            await pilot.pause(0.3)
            f4 = render_app_to_pil(app, "SpotDeck — 3 · Own Your Wrapped (SQLite & HTML Export)")
            f4.save(OUT_DIR / "03-wrapped.png", optimize=True)
            frames.append(f4)
            durations.append(2500)

            await pilot.press("4")
            await pilot.pause(0.2)
            await pilot.press("f")
            await pilot.pause(0.2)
            await pilot.press("w")
            await pilot.pause(0.3)
            f5 = render_app_to_pil(app, "SpotDeck — 4 · Flow State, Power-Tools & Official Web Speaker")
            f5.save(OUT_DIR / "04-flow-and-tools.png", optimize=True)
            frames.append(f5)
            durations.append(2600)

        gif_frames = [
            f.quantize(colors=256, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE)
            for f in frames
        ]
        gif_frames[0].save(
            OUT_DIR / "spotdeck-demo.gif",
            save_all=True,
            append_images=gif_frames[1:],
            duration=durations,
            loop=0,
            optimize=True,
        )
        print("Saved refreshed screenshots to", OUT_DIR)


if __name__ == "__main__":
    asyncio.run(capture_all())
