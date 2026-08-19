"""Per-story link-preview card (1200x630 PNG).

Reuses `find_chrome()` from scripts/build_og_images.py rather than duplicating
the browser-discovery logic — including its preference for chrome-headless-shell,
which maps --window-size to the capture exactly where full Chromium's
--headless=new crops the bottom of the frame.

Devanagari needs a font with the glyphs. CI installs fonts-noto-core — it asked
for fonts-noto-devanagari for months, which is not a real package in any Ubuntu
release, so the runner skipped every card; the card template also links the
webfont as a second chance. If neither is present
the render is skipped rather than committing a card full of tofu boxes: no card
is better than a broken one, and nothing else on the page depends on it.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

from . import config
from .hindi import hindi_date

sys.path.insert(0, str(config.ROOT / "scripts"))


def _find_chrome():
    from build_og_images import find_chrome     # noqa: E402  (path set above)
    return find_chrome()


def have_devanagari_font() -> bool:
    """True when fontconfig can resolve a Devanagari face.

    `fc-list` missing is treated as 'unknown, try anyway' — the check exists to
    catch the specific, silent failure of rendering tofu, not to be a gate on
    every machine that lacks fontconfig.
    """
    try:
        out = subprocess.run(["fc-list", ":lang=hi", "family"],
                             capture_output=True, text=True, timeout=20)
    except (FileNotFoundError, subprocess.SubprocessError):
        return True
    return bool(out.stdout.strip())


def render_card(headline: str, when: datetime, out_path: Path, *,
                log=print) -> bool:
    """Render one card. Returns False when it could not be produced."""
    if not headline:
        return False
    if not have_devanagari_font():
        log("  og: no Devanagari font available — skipping the card")
        return False

    try:
        chrome = _find_chrome()
    except SystemExit as exc:
        log(f"  og: {exc}")
        return False

    template = (config.TEMPLATES / "og_card.html").read_text(encoding="utf-8")
    html = (template
            .replace("__HEADLINE__", _escape(headline))
            .replace("__DATE__", _escape(hindi_date(when))))

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        page = Path(tmp) / "card.html"
        page.write_text(html, encoding="utf-8")
        cmd = [chrome]
        name = Path(chrome).name
        if "headless_shell" not in name and "headless-shell" not in name:
            cmd.append("--headless=new")
        cmd += [
            "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
            "--force-device-scale-factor=1", "--window-size=1200,630",
            # Generous, because the webfont may still be in flight.
            "--virtual-time-budget=4000",
            f"--screenshot={out_path}", page.as_uri(),
        ]
        try:
            subprocess.run(cmd, check=True, cwd=tmp, timeout=90,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (subprocess.SubprocessError, OSError) as exc:
            log(f"  og: render failed ({type(exc).__name__}) — leaving the old card")
            return False

    if not out_path.exists() or out_path.stat().st_size < 4096:
        log("  og: output looks empty — discarding")
        out_path.unlink(missing_ok=True)
        return False
    try:
        shown = out_path.relative_to(config.ROOT)
    except ValueError:          # --out pointed outside the repo (dry run)
        shown = out_path
    log(f"  og: wrote {shown}")
    return True


def _escape(text: str) -> str:
    return re.sub(r"[<>&]", lambda m: {"<": "&lt;", ">": "&gt;",
                                       "&": "&amp;"}[m.group()], text)
