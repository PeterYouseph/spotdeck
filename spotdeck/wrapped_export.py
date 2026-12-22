"""Shareable self-contained HTML 'Own Your Wrapped' report generator."""

from __future__ import annotations

import html
from datetime import datetime
from pathlib import Path

from spotdeck.db import StatsSummary


def _skip_badge(skip_rate: float) -> str:
    if skip_rate <= 10.0:
        return "Pure Album Listener"
    if skip_rate <= 25.0:
        return "Selective Curator"
    return "Fast-Trigger DJ"


def render_wrapped_html(stats: StatsSummary) -> str:
    """Render a zero-dependency, XSS-safe dark-mode Wrapped HTML report."""
    window = f"Last {stats.days} Days" if stats.days else "All Time"
    if stats.provider_filter:
        window = f"{window} · {stats.provider_filter.capitalize()}"
    generated = datetime.now().strftime("%Y-%m-%d %H:%M")
    hours = stats.total_minutes / 60.0
    badge = _skip_badge(stats.skip_rate_pct)

    peak = max(stats.hourly_counts) if stats.hourly_counts else 1
    peak = max(peak, 1)
    hour_bars = []
    for hour, count in enumerate(stats.hourly_counts):
        pct = round((count / peak) * 100) if count else 4
        active_cls = "bar active" if count > 0 else "bar"
        hour_bars.append(
            f'<div class="bar-col" title="{hour:02d}:00 — {count} plays">'
            f'<div class="{active_cls}" style="height:{pct}%"></div>'
            f'<span>{hour:02d}</span></div>'
        )

    track_rows = []
    for idx, (name, artist, plays, mins) in enumerate(stats.top_tracks, start=1):
        track_rows.append(
            "<tr>"
            f"<td class='rank'>{idx}</td>"
            f"<td><strong>{html.escape(name)}</strong><div class='sub'>{html.escape(artist)}</div></td>"
            f"<td class='num'>{plays}</td>"
            f"<td class='num'>{mins:.1f}m</td>"
            "</tr>"
        )
    if not track_rows:
        track_rows.append("<tr><td colspan='4' class='sub'>No plays logged yet.</td></tr>")

    artist_rows = []
    for idx, (artist, plays, mins) in enumerate(stats.top_artists, start=1):
        artist_rows.append(
            "<tr>"
            f"<td class='rank'>{idx}</td>"
            f"<td><strong>{html.escape(artist)}</strong></td>"
            f"<td class='num'>{plays}</td>"
            f"<td class='num'>{mins:.1f}m</td>"
            "</tr>"
        )
    if not artist_rows:
        artist_rows.append("<tr><td colspan='4' class='sub'>No artists logged yet.</td></tr>")

    provider_section = ""
    if stats.provider_breakdown:
        prov_rows = []
        for idx, (prov, plays, mins) in enumerate(stats.provider_breakdown, start=1):
            prov_rows.append(
                "<tr>"
                f"<td class='rank'>{idx}</td>"
                f"<td><strong>{html.escape(prov.capitalize())}</strong></td>"
                f"<td class='num'>{plays} plays</td>"
                f"<td class='num'>{mins:.1f}m</td>"
                "</tr>"
            )
        provider_section = (
            "<section class='card'><h2>Music Services Breakdown</h2>"
            f"<table>{''.join(prov_rows)}</table></section>"
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>SpotDeck Wrapped — {html.escape(window)}</title>
  <style>
    :root {{ --bg:#0e1116; --card:#161b22; --border:#2b323b; --green:#1DB954; --text:#e6edf3; --muted:#8b949e; }}
    * {{ box-sizing:border-box; }}
    body {{ margin:0; padding:32px 18px; background:var(--bg); color:var(--text); font-family:system-ui,-apple-system,sans-serif; }}
    .wrap {{ max-width:960px; margin:0 auto; }}
    header {{ display:flex; justify-content:space-between; align-items:flex-end; flex-wrap:wrap; gap:12px; margin-bottom:24px; }}
    h1 {{ margin:0; font-size:2rem; color:var(--green); }}
    .pill {{ display:inline-block; padding:6px 14px; border-radius:999px; background:#122b1b; color:var(--green); border:1px solid #1f5c35; font-weight:600; font-size:0.88rem; }}
    .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:14px; margin-bottom:22px; }}
    .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:14px; padding:18px; }}
    .kpi .label {{ color:var(--muted); font-size:0.82rem; text-transform:uppercase; letter-spacing:0.05em; }}
    .kpi .val {{ font-size:1.65rem; font-weight:800; margin-top:6px; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:14px; padding:20px; margin-bottom:20px; }}
    .card h2 {{ margin:0 0 14px; font-size:1.05rem; color:var(--green); text-transform:uppercase; letter-spacing:0.05em; }}
    .two-col {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(320px,1fr)); gap:18px; }}
    .chart {{ display:grid; grid-template-columns:repeat(24,1fr); gap:4px; align-items:end; height:120px; padding-top:10px; }}
    .bar-col {{ display:flex; flex-direction:column; align-items:center; height:100%; justify-content:flex-end; gap:6px; }}
    .bar {{ width:100%; border-radius:4px 4px 0 0; background:#232a33; min-height:4px; }}
    .bar.active {{ background:linear-gradient(180deg,#1ed760,#15883e); }}
    .bar-col span {{ font-size:0.65rem; color:var(--muted); }}
    table {{ width:100%; border-collapse:collapse; }}
    td {{ padding:9px 6px; border-bottom:1px solid #21262d; vertical-align:middle; }}
    .rank {{ color:var(--green); font-weight:700; width:28px; }}
    .num {{ text-align:right; color:var(--muted); white-space:nowrap; }}
    .sub {{ color:var(--muted); font-size:0.85rem; }}
    footer {{ text-align:center; color:var(--muted); font-size:0.82rem; margin-top:20px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div>
        <h1>SpotDeck · Own Your Wrapped</h1>
        <div class="sub">{html.escape(window)} · Local SQLite Report · Generated {html.escape(generated)}</div>
      </div>
      <span class="pill">{html.escape(badge)}</span>
    </header>

    <section class="grid">
      <div class="kpi"><div class="label">Total Plays</div><div class="val">{stats.total_plays}</div><div class="sub">{stats.completed_plays} full · {stats.skipped_plays} skipped</div></div>
      <div class="kpi"><div class="label">Listening Time</div><div class="val">{stats.total_minutes:.1f}m</div><div class="sub">{hours:.1f} hours</div></div>
      <div class="kpi"><div class="label">Skip Rate</div><div class="val">{stats.skip_rate_pct:.1f}%</div><div class="sub">{stats.unique_tracks} unique tracks</div></div>
      <div class="kpi"><div class="label">Daily Streak</div><div class="val">{stats.current_streak_days}d</div><div class="sub">Best: {stats.longest_streak_days}d</div></div>
      <div class="kpi"><div class="label">Flow Focus</div><div class="val">{stats.flow_focus_sessions}</div><div class="sub">{stats.flow_focus_minutes} focus mins</div></div>
    </section>

    <section class="card">
      <h2>24-Hour Listening Activity</h2>
      <div class="chart">{"".join(hour_bars)}</div>
    </section>

    {provider_section}

    <section class="two-col">
      <div class="card">
        <h2>Top Tracks</h2>
        <table>{"".join(track_rows)}</table>
      </div>
      <div class="card">
        <h2>Top Artists</h2>
        <table>{"".join(artist_rows)}</table>
      </div>
    </section>

    <footer>Generated 100% locally by SpotDeck — zero cloud tracking, zero paid infrastructure.</footer>
  </div>
</body>
</html>
"""


def export_wrapped_html(stats: StatsSummary, output_path: Path) -> Path:
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(render_wrapped_html(stats), encoding="utf-8")
    return output_path
