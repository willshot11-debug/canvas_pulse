"""App icons, generated at startup.

Why generated instead of committed: the GitHub file-upload path
only accepts text, so binary PNGs can't be pushed to the repo
(the first icon upload landed as base64 text and had to be deleted).
The app therefore draws its own icons on first run with Pillow
(already a dependency via python-pptx) and re-draws any file that
is missing or corrupt. Deterministic design, no trademarks:

  near-black rounded tile, red sunrise disc, white horizon line
  with a pulse zigzag — the morning-report mark.
"""
from pathlib import Path

SIZES = {
    "icon-512.png": 512,
    "icon-192.png": 192,
    "apple-touch-icon.png": 180,
}

BG = (17, 17, 17, 255)        # #111111, matches the manifest
SUN = (214, 48, 49, 255)      # warm red disc
LINE = (255, 255, 255, 255)   # horizon + pulse, white


def _draw(size):
    from PIL import Image, ImageDraw

    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # Rounded tile (radius ~22% of the side; 180px icon gets square
    # corners instead — Apple masks it itself).
    r = int(size * 0.22) if size >= 192 else 0
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=r, fill=BG)
    # Sunrise disc, centred slightly above middle.
    cx, cy = size // 2, int(size * 0.40)
    rad = int(size * 0.16)
    d.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=SUN)
    # Horizon line with a pulse zigzag across the lower third.
    y = int(size * 0.66)
    w = int(size * 0.06)  # stroke width
    x0, x1 = int(size * 0.18), int(size * 0.82)
    mid = (x0 + x1) // 2
    pts = [(x0, y), (int(size * 0.40), y),
           (int(size * 0.46), y - int(size * 0.10)),
           (int(size * 0.52), y + int(size * 0.06)),
           (int(size * 0.58), y), (x1, y)]
    d.line(pts, fill=LINE, width=w, joint="curve")
    return img


def _valid(path):
    """True when path is a readable PNG of the expected size."""
    try:
        from PIL import Image
        with Image.open(path) as im:
            im.verify()
            return im.size == (SIZES[path.name], SIZES[path.name])
    except Exception:
        return False


def ensure_icons(static_dir):
    """Generate any missing or corrupt icon. Never raises — a failed
    icon must not stop the app from starting."""
    try:
        static_dir = Path(static_dir)
        static_dir.mkdir(parents=True, exist_ok=True)
        base = _draw(512)
        for name, size in SIZES.items():
            path = static_dir / name
            if _valid(path):
                continue
            img = base if size == 512 else base.resize(
                (size, size), resample=2)  # LANCZOS
            img.save(path, format="PNG")
    except Exception as exc:  # noqa: BLE001 — icons are cosmetic
        print(f"canvas-pulse: icon generation failed ({exc})")
