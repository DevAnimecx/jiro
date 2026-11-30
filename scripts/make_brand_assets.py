"""Generate the Jiro brand assets used by the README and GitHub preview.

Run from the repository root:

    python scripts/make_brand_assets.py

Outputs:
    assets/logo-mark.png       512x512 coin mark
    assets/social-preview.png  1280x640 GitHub social preview
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"

ORANGE = (255, 106, 0, 255)
ORANGE_BRIGHT = (255, 122, 26, 255)
INK = (11, 11, 12, 255)

FONT_CANDIDATES = {
    "black": [
        r"C:\Windows\Fonts\ariblk.ttf",
        r"C:\Windows\Fonts\Arial Black.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
    "bold": [
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
    "regular": [
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
}


def load_font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    for candidate in FONT_CANDIDATES[kind]:
        if Path(candidate).exists():
            return ImageFont.truetype(candidate, size)
    return ImageFont.load_default(size=size)


def draw_petals(size: int) -> Image.Image:
    """Eight rounded petals around an empty centre, like the Jiro mark."""
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    cx = cy = size // 2
    petal_w = int(size * 0.085)
    petal_top = int(size * 0.15)
    petal_bottom = int(size * 0.44)
    box = (cx - petal_w // 2, petal_top, cx + petal_w // 2, petal_bottom)

    base = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(base).ellipse(box, fill=ORANGE_BRIGHT)
    for angle in range(0, 360, 45):
        rotated = base.rotate(angle, center=(cx, cy), resample=Image.BICUBIC)
        layer = Image.alpha_composite(layer, rotated)
    return layer


def build_coin(size: int) -> Image.Image:
    coin = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(coin)
    inset = int(size * 0.03)
    shift = int(size * 0.045)
    d.ellipse(
        (inset + shift, inset + shift, size - inset, size - inset),
        fill=(255, 255, 255, 235),
    )
    d.ellipse((inset, inset, size - inset, size - inset), fill=INK)
    coin = Image.alpha_composite(coin, draw_petals(size))
    return coin


def draw_tracked(
    draw: ImageDraw.ImageDraw,
    xy: tuple[int, int],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int, int],
    tracking: int,
) -> int:
    x, y = xy
    for char in text:
        draw.text((x, y), char, font=font, fill=fill)
        width = draw.textlength(char, font=font)
        x += int(width) + tracking
    return x


def build_social_preview() -> Image.Image:
    width, height = 1280, 640
    img = Image.new("RGBA", (width, height), ORANGE)
    d = ImageDraw.Draw(img)

    mark = build_coin(250)
    img.alpha_composite(mark, (96, 64))

    d.text((96, 336), "JIRO", font=load_font("black", 186), fill=INK)
    draw_tracked(
        d,
        (100, 566),
        "AGENTIC SEARCH AI",
        load_font("bold", 42),
        INK,
        tracking=6,
    )

    d.text(
        (width - 60, 56),
        "OPEN SOURCE  ·  SELF-HOSTED  ·  MIT",
        font=load_font("bold", 22),
        fill=INK,
        anchor="ra",
    )
    d.text(
        (width - 60, 560),
        "github.com/DevAnimecx/jiro",
        font=load_font("bold", 26),
        fill=(255, 255, 255, 235),
        anchor="ra",
    )
    d.text(
        (width - 60, 596),
        "BLACKVAULT TECHNOLOGY",
        font=load_font("regular", 18),
        fill=(255, 255, 255, 200),
        anchor="ra",
    )
    return img.convert("RGB")


def main() -> None:
    ASSETS.mkdir(parents=True, exist_ok=True)
    build_coin(512).save(ASSETS / "logo-mark.png")
    build_social_preview().save(ASSETS / "social-preview.png", quality=95)
    print(f"wrote {ASSETS / 'logo-mark.png'}")
    print(f"wrote {ASSETS / 'social-preview.png'}")


if __name__ == "__main__":
    main()
