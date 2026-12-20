"""Tests for shareable HTML 'Own Your Wrapped' export and XSS escaping."""

from pathlib import Path

from spotdeck.db import HistoryDB, PlayRecord
from spotdeck.wrapped_export import export_wrapped_html


def test_export_wrapped_html_escapes_untrusted_metadata(tmp_path: Path) -> None:
    db = HistoryDB(tmp_path / "history.db")
    db.seed_demo_data_if_empty()
    db.record_play(
        PlayRecord(
            track_id="xss_1",
            track_uri="spotify:track:xss_1",
            track_name='<script>alert("xss")</script>',
            artist_name="Evil <img src=x onerror=alert(1)>",
            album_name="Test",
            duration_ms=180_000,
            played_ms=180_000,
            skipped=False,
            device_name="WSL",
            context_uri="",
            started_at=1_900_000_000.0,
            ended_at=1_900_000_180.0,
        )
    )

    stats = db.get_stats(days=None)
    out = export_wrapped_html(stats, tmp_path / "wrapped.html")
    assert out.exists()
    content = out.read_text(encoding="utf-8")
    assert "SpotDeck · Own Your Wrapped" in content
    assert "24-Hour Listening Activity" in content
    assert '<script>alert("xss")</script>' not in content
    assert "&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;" in content
