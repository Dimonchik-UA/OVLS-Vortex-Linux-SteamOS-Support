"""Heroic artwork installation for OVLS.

Extracted from heroic_shortcuts.py for single responsibility.
Copies OVLS art into the Heroic config dir so Flatpak/sandboxed Heroic can
read it, and builds the managed file:// URLs written into sideload entries.
"""

import os
import shutil
from pathlib import Path

# Managed artwork fields. Only fields confirmed by current Heroic GameInfo/types
# (src/common/types.ts: art_cover, art_square, art_icon, art_logo, art_background)
# and suitable for available OVLS assets are written.
ARTWORK_FIELDS = {
    "art_cover": "library_grid_600x900.png",
    "art_square": "shortcut_icon_original_256x256.png",
    "art_background": "library_hero_3840x1240.png",
    "art_icon": "ovls.png",
}


def _artwork_source_dir():
    # Prefer installed layout: <...>/linux-support/assets
    here = Path(__file__).resolve().parent
    return here / "assets"


def _artwork_sources():
    src_dir = _artwork_source_dir()
    sources = {}
    for field, filename in ARTWORK_FIELDS.items():
        p = src_dir / filename
        if not p.is_file():
            steam_p = src_dir / "steam-artwork" / filename
            if steam_p.is_file():
                p = steam_p
        if p.is_file():
            sources[field] = p
    return sources


def _file_url(path):
    # Heroic accepts file:// URLs for local art; keep absolute path.
    p = Path(path).expanduser().resolve()
    return "file://" + p.as_posix()


def _heroic_art_dir(config_dir):
    return Path(config_dir).expanduser() / "ovls-assets"


def _install_artwork(config_dir):
    """Copy OVLS art into Heroic config dir so Flatpak/sandboxed Heroic can read it."""
    sources = _artwork_sources()
    if not sources:
        return {}
    target_dir = _heroic_art_dir(config_dir)
    target_dir.mkdir(parents=True, exist_ok=True)
    urls = {}
    for field, src in sources.items():
        filename = ARTWORK_FIELDS.get(field) or src.name
        target = target_dir / filename
        try:
            same = target.is_file() and target.read_bytes() == src.read_bytes()
        except OSError:
            same = False
        if not same:
            tmp = target.with_name(".ovls-art-" + target.name + ".tmp")
            try:
                shutil.copy2(src, tmp)
                os.replace(tmp, target)
            finally:
                try:
                    if tmp.exists():
                        tmp.unlink()
                except OSError:
                    pass
        urls[field] = _file_url(target)
    return urls


def _desired_art_urls(config_dir=None, install=False):
    if config_dir:
        target_dir = _heroic_art_dir(config_dir)
        urls = {}
        for field, filename in ARTWORK_FIELDS.items():
            src_dir = _artwork_source_dir()
            src = src_dir / filename
            if not src.is_file():
                src = src_dir / "steam-artwork" / filename
            if src.is_file():
                urls[field] = _file_url(target_dir / filename)
        if install:
            _install_artwork(config_dir)
        return urls
    urls = {}
    for field, src in _artwork_sources().items():
        urls[field] = _file_url(src)
    return urls
