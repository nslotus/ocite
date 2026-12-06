"""Second round of On File logo ideas. Needs Pillow. Run from on-file: python brand/make_logos_2.py"""

from PIL import Image, ImageDraw, ImageFont

from make_logos import AMBER, CREAM, INK, NAVY, OUT, SANS, SCALE, SERIF, SIZE, TEAL, box, canvas, centred, font, px

CORAL, PLUM, MINT, BLACK, WHITE = "#e8604c", "#3d1f47", "#7ee0b8", "#101114", "#ffffff"


def dot(draw, x, y, r, fill):
    draw.ellipse(px(x - r, y - r, x + r, y + r), fill=fill)


def ring(draw, x, y, r, width, color):
    draw.ellipse(px(x - r, y - r, x + r, y + r), outline=color, width=width * SCALE)


def owl():
    """D: an owl librarian."""
    image, draw = canvas(PLUM)
    draw.polygon(px(168, 120, 262, 196, 172, 262), fill=AMBER)
    draw.polygon(px(472, 120, 378, 196, 468, 262), fill=AMBER)
    box(draw, (158, 170, 482, 520), 150, AMBER)
    for x in (248, 392):
        dot(draw, x, 292, 74, CREAM)
        ring(draw, x, 292, 80, 14, INK)
        dot(draw, x + (8 if x < 320 else -8), 298, 28, INK)
        dot(draw, x + (18 if x < 320 else 2), 286, 9, WHITE)
    draw.line(px(316, 280, 324, 280), fill=INK, width=14 * SCALE)
    draw.polygon(px(292, 358, 348, 358, 320, 408), fill=CORAL)
    box(draw, (232, 430, 408, 488), 12, CREAM)
    centred(draw, (320, 458), "§", font(SERIF, 46), PLUM)
    return image


def buddy():
    """E: a folder with a face."""
    image, draw = canvas(MINT)
    box(draw, (128, 156, 330, 260), 26, "#d98f24")
    box(draw, (128, 200, 512, 488), 36, "#d98f24")
    box(draw, (166, 176, 474, 380), 16, WHITE)
    for y in (206, 232):
        box(draw, (200, y, 440, y + 10), 5, "#cfd6de")
    box(draw, (128, 270, 512, 500), 36, AMBER)
    for x in (254, 386):
        dot(draw, x, 362, 24, INK)
        dot(draw, x + 8, 354, 8, WHITE)
    draw.arc(px(282, 366, 358, 430), 20, 160, fill=INK, width=12 * SCALE)
    for x in (206, 434):
        dot(draw, x, 408, 18, CORAL)
    return image


def lens():
    """F: a magnifier that finds the one line that answers."""
    image, draw = canvas(NAVY)
    box(draw, (150, 108, 440, 500), 24, CREAM)
    for index, y in enumerate((158, 202, 346, 390, 434)):
        box(draw, (190, y, 400 - (index % 2) * 50, y + 18), 9, "#b9bfcc")
    draw.line(px(414, 384, 506, 482), fill=CORAL, width=46 * SCALE)
    dot(draw, 506, 482, 23, CORAL)
    dot(draw, 322, 286, 126, CORAL)
    dot(draw, 322, 286, 100, WHITE)
    box(draw, (246, 252, 398, 282), 8, AMBER)
    box(draw, (246, 300, 366, 318), 9, NAVY)
    return image


def bookmark():
    """G: a page with a marked corner and a ribbon."""
    image, draw = canvas(CORAL)
    draw.polygon(px(174, 118, 392, 118, 466, 192, 466, 522, 174, 522), fill=CREAM)
    draw.polygon(px(392, 118, 392, 192, 466, 192), fill="#d9d0ba")
    draw.polygon(px(218, 118, 290, 118, 290, 276, 254, 242, 218, 276), fill=NAVY)
    centred(draw, (320, 372), "§", font(SERIF, 190), NAVY)
    return image


def stamp():
    """H: a rubber stamp reading ON FILE."""
    image, _ = canvas(CREAM)
    layer = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(layer)
    red = "#b3342b"
    draw.rounded_rectangle(px(112, 190, 528, 450), radius=34 * SCALE, outline=red, width=20 * SCALE)
    draw.rounded_rectangle(px(144, 222, 496, 418), radius=18 * SCALE, outline=red, width=6 * SCALE)
    centred(draw, (320, 276), "ON", font(SANS, 72), red)
    centred(draw, (320, 358), "FILE", font(SANS, 98), red)
    layer = layer.rotate(10, resample=Image.BICUBIC, center=tuple(px(320, 320)))
    image.paste(layer, (0, 0), layer)
    return image


def terminal():
    """I: a dark, sharp mark: the section sign in a citation bracket."""
    image, draw = canvas(BLACK)
    for x, side in ((150, 1), (490, -1)):
        draw.line(px(x + 62 * side, 160, x, 160, x, 480, x + 62 * side, 480), fill=MINT, width=30 * SCALE, joint="curve")
    centred(draw, (320, 306), "§", font(SERIF, 280), WHITE)
    return image


def main():
    made = {"d-owl": owl(), "e-buddy": buddy(), "f-lens": lens(),
            "g-bookmark": bookmark(), "h-stamp": stamp(), "i-bracket": terminal()}
    for name, image in made.items():
        made[name] = image.resize((SIZE, SIZE), Image.LANCZOS)
        made[name].save(OUT / f"logo-{name}.png")
    sheet = Image.new("RGB", (1020, 940), WHITE)
    draw = ImageDraw.Draw(sheet)
    label = ImageFont.truetype(SANS, 26)
    for index, (name, image) in enumerate(made.items()):
        left, base = 40 + (index % 3) * 330, (index // 3) * 470
        for size, top in ((280, 30), (56, 382)):
            mask = Image.new("L", (size * SCALE, size * SCALE), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, size * SCALE - 1, size * SCALE - 1), fill=255)
            sheet.paste(image.resize((size, size), Image.LANCZOS), (left, base + top),
                        mask.resize((size, size), Image.LANCZOS))
        draw.text((left + 140, base + 345), name[0].upper(), font=label, fill=INK, anchor="mm")
        draw.text((left + 74, base + 410), "On File", font=label, fill=INK, anchor="lm")
    sheet.save(OUT / "logo-sheet-2.png")


if __name__ == "__main__":
    main()
