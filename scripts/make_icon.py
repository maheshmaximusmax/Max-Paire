"""Generate multi-size Windows app_icon.ico and assets/app_icon.png from root app_icon.png."""

from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "app_icon.png"
ASSETS = ROOT / "assets"
OUT_PNG = ASSETS / "app_icon.png"
OUT_ICO = ASSETS / "app_icon.ico"

SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]


def main() -> None:
    if not SRC.exists():
        raise FileNotFoundError(f"Source icon not found: {SRC}")
    ASSETS.mkdir(parents=True, exist_ok=True)
    img = Image.open(SRC).convert("RGBA")
    img.save(OUT_PNG, format="PNG")
    img.save(OUT_ICO, format="ICO", sizes=SIZES)
    print(f"Generated {OUT_PNG} and {OUT_ICO} ({len(SIZES)} sizes)")


if __name__ == "__main__":
    main()
