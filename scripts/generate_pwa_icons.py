"""Generate all official Lookify PWA and favicon assets from the original logo."""

from pathlib import Path
import numpy as np
from PIL import Image

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ICONS_DIR = PROJECT_ROOT / "Frontend" / "assets" / "icons"
SOURCE_LOGO = ICONS_DIR / "lookify-logo-original.png"

REGULAR_SIZES = [
    ("favicon-16x16.png", 16, 0.88),
    ("favicon-32x32.png", 32, 0.88),
    ("icon-48x48.png", 48, 0.84),
    ("icon-72x72.png", 72, 0.84),
    ("icon-96x96.png", 96, 0.84),
    ("icon-128x128.png", 128, 0.84),
    ("icon-144x144.png", 144, 0.84),
    ("icon-152x152.png", 152, 0.84),
    ("apple-touch-icon-180x180.png", 180, 0.84),
    ("icon-192x192.png", 192, 0.84),
    ("icon-384x384.png", 384, 0.84),
    ("icon-512x512.png", 512, 0.84),
]

MASKABLE_SIZES = [
    ("maskable-icon-192x192.png", 192, 0.72),
    ("maskable-icon-512x512.png", 512, 0.72),
]


def extract_clean_wordmark(source_path: Path) -> Image.Image:
    """Clean background noise while preserving exact LOOKIFY lettering and orange-red stitch."""
    im = Image.open(source_path).convert("RGBA")
    arr = np.array(im)

    # Remove faint bottom capture hairline (row 125) strictly below logo content (ends around y=105).
    if arr.shape[0] > 118:
        arr[118:, :, :3] = 0
        arr[118:, :, 3] = 255

    # Normalize near-black background pixels so compositing on solid #000000 is seamless.
    max_rgb = arr[:, :, :3].max(axis=2)
    bg_mask = max_rgb <= 10
    arr[bg_mask, 0] = 0
    arr[bg_mask, 1] = 0
    arr[bg_mask, 2] = 0
    arr[:, :, 3] = 255

    # Compute tight bounding box of the wordmark + orange-red stitch + finishing stroke.
    content_mask = max_rgb > 25
    ys, xs = np.where(content_mask)
    if len(xs) == 0 or len(ys) == 0:
        raise RuntimeError("Could not detect Lookify logo pixels in source asset.")

    margin = 2
    x0 = max(0, int(xs.min()) - margin)
    y0 = max(0, int(ys.min()) - margin)
    x1 = min(arr.shape[1], int(xs.max()) + 1 + margin)
    y1 = min(arr.shape[0], int(ys.max()) + 1 + margin)

    cleaned = Image.fromarray(arr[y0:y1, x0:x1], mode="RGBA")
    return cleaned


def render_square_icon(wordmark: Image.Image, canvas_size: int, width_ratio: float) -> Image.Image:
    """Center the intact wordmark inside a solid black square canvas without distortion."""
    canvas = Image.new("RGBA", (canvas_size, canvas_size), (0, 0, 0, 255))
    target_w = max(1, int(round(canvas_size * width_ratio)))
    aspect = wordmark.height / wordmark.width
    target_h = max(1, int(round(target_w * aspect)))

    # Ensure height also respects safe padding if ever needed
    max_h = int(round(canvas_size * width_ratio))
    if target_h > max_h:
        target_h = max_h
        target_w = max(1, int(round(target_h / aspect)))

    resized = wordmark.resize((target_w, target_h), Image.Resampling.LANCZOS)
    offset_x = (canvas_size - target_w) // 2
    offset_y = (canvas_size - target_h) // 2
    canvas.paste(resized, (offset_x, offset_y), resized)
    return canvas


def main() -> None:
    if not SOURCE_LOGO.exists():
        raise FileNotFoundError(f"Source logo not found: {SOURCE_LOGO}")

    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    wordmark = extract_clean_wordmark(SOURCE_LOGO)

    for filename, size, ratio in REGULAR_SIZES + MASKABLE_SIZES:
        icon = render_square_icon(wordmark, size, ratio)
        out_path = ICONS_DIR / filename
        icon.save(out_path, format="PNG", optimize=True)
        print(f"Generated {out_path.name}: {icon.size}")

    # Multi-size favicon.ico (16x16, 32x32, 48x48)
    ico_48 = render_square_icon(wordmark, 48, 0.84)
    ico_32 = render_square_icon(wordmark, 32, 0.88)
    ico_16 = render_square_icon(wordmark, 16, 0.88)
    ico_path = ICONS_DIR / "favicon.ico"
    ico_48.save(
        ico_path,
        format="ICO",
        sizes=[(16, 16), (32, 32), (48, 48)],
        append_images=[ico_32, ico_16],
    )
    print(f"Generated {ico_path.name}")


if __name__ == "__main__":
    main()
