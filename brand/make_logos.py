"""Draws the On File logo concepts. Needs Pillow. Run: python brand/make_logos.py"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent
SIZE, SCALE = 640, 4
NAVY, CREAM, AMBER, TEAL, INK = "#14213d", "#f6f1e4", "#f2a93b", "#0f6e6a", "#1b1b1f"
SERIF = "C:/Windows/Fonts/georgiab.ttf"
SANS = "C:/Windows/Fonts/segoeuib.ttf"


def px(*values):
    return [v * SCALE for v in values]


def font(path, size):
    return ImageFont.truetype(path, size * SCALE)


def canvas(color):
    image = Image.new("RGB", (SIZE * SCALE, SIZE * SCALE), color)
    return image, ImageDraw.Draw(image)


def box(draw, xy, radius, fill):
    draw.rounded_rectangle(px(*xy), radius=radius * SCALE, fill=fill)


def centred(draw, xy, text, face, fill):
    draw.text(px(*xy), text, font=face, fill=fill, anchor="mm")


def folder():
    """A: a file folder with an index card showing the section sign."""
    image, draw = canvas(NAVY)
    box(draw, (140, 168, 340, 260), 24, "#d98f24")          # tab
    box(draw, (140, 210, 500, 480), 28, "#d98f24")          # back
    box(draw, (186, 150, 454, 420), 18, CREAM)              # card
    centred(draw, (320, 252), "§", font(SERIF, 170), NAVY)
    box(draw, (140, 340, 500, 490), 28, AMBER)              # front
    box(draw, (258, 392, 382, 430), 10, CREAM)              # label
    return image


def bubble():
    """B: a chat bubble that is also a filing card."""
    image, draw = canvas(TEAL)
    box(draw, (132, 150, 508, 452), 52, CREAM)
    draw.polygon(px(200, 440, 200, 530, 300, 440), fill=CREAM)
    box(draw, (132, 150, 508, 222), 52, AMBER)
    draw.rectangle(px(132, 196, 508, 232), fill=AMBER)
    centred(draw, (320, 338), "§", font(SERIF, 190), TEAL)
    return image


def monogram():
    """C: OF monogram on cards fanned like a card index."""
    image, draw = canvas(CREAM)
    box(draw, (186, 132, 454, 300), 26, TEAL)
    box(draw, (162, 176, 478, 340), 26, AMBER)
    box(draw, (136, 222, 504, 494), 30, NAVY)
    centred(draw, (320, 356), "OF", font(SANS, 168), CREAM)
    return image


def main():
    made = {"a-folder": folder(), "b-bubble": bubble(), "c-index": monogram()}
    for name, image in made.items():
        made[name] = image.resize((SIZE, SIZE), Image.LANCZOS)
        made[name].save(OUT / f"logo-{name}.png")
    # Contact sheet: as Telegram shows them, cropped to a circle, large and at chat-list size.
    sheet = Image.new("RGB", (1020, 470), "#ffffff")
    draw = ImageDraw.Draw(sheet)
    label = ImageFont.truetype(SANS, 26)
    for index, (name, image) in enumerate(made.items()):
        left = 40 + index * 330
        for size, top in ((280, 30), (56, 382)):
            mask = Image.new("L", (size * SCALE, size * SCALE), 0)
            ImageDraw.Draw(mask).ellipse((0, 0, size * SCALE - 1, size * SCALE - 1), fill=255)
            sheet.paste(image.resize((size, size), Image.LANCZOS), (left, top), mask.resize((size, size), Image.LANCZOS))
        draw.text((left + 140, 345), name[0].upper(), font=label, fill=INK, anchor="mm")
        draw.text((left + 74, 410), "On File", font=label, fill=INK, anchor="lm")
    sheet.save(OUT / "logo-sheet.png")


if __name__ == "__main__":
    main()
