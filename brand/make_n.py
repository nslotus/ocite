"""The chosen mark (N): an O with a folded file corner. Colours, wordmark and Telegram intro
banner. Needs Pillow. Run from on-file: python brand/make_n.py"""

from PIL import Image, ImageChops, ImageDraw, ImageFont

from make_logos import OUT, SANS, SCALE, SIZE, px
from make_logos_3 import W, fill, gradient, mask, poly, rect

DIR = OUT / "n"
REGULAR = "C:/Windows/Fonts/segoeui.ttf"
ORANGE, INK, PAPER, WHITE, DARK = "#ff5a36", "#0e1440", "#f4f4f1", "#ffffff", "#0b0d12"
BLUE = ("#2540ff", "#101a66")
# name: (background, ring, folded corner); a tuple is a gradient
WAYS = {
    "1-paper": (PAPER, BLUE, ORANGE),
    "2-blue": (("#2f4bff", "#121d78"), WHITE, ORANGE),
    "3-night": (DARK, ("#6d86ff", "#2540ff"), ORANGE),
    "4-orange": (("#ff7a45", "#f0431f"), WHITE, INK),
}


def paint(value):
    return gradient(*value) if isinstance(value, tuple) else Image.new("RGB", (W, W), value)


def shapes():
    ring = ImageChops.subtract(rect(160, 160, 480, 480, r=116), rect(244, 244, 396, 396, r=46))
    ring = ImageChops.subtract(ring, poly(366, 150, 490, 150, 490, 274))
    return ring, poly(384, 168, 472, 256, 400, 256, 384, 240)


def avatar(way):
    background, body, corner = WAYS[way]
    ring, flap = shapes()
    image = paint(background)
    fill(image, ring, paint(body))
    fill(image, flap, corner)
    return image.resize((SIZE, SIZE), Image.LANCZOS)


def symbol(way, size):
    """The mark alone on transparency, cropped to its edges, at `size` pixels."""
    _background, body, corner = WAYS[way]
    ring, flap = shapes()
    image = paint(body)
    fill(image, flap, corner)
    image.putalpha(ImageChops.lighter(ring, flap))
    return image.crop(px(160, 160, 480, 480)).resize((size, size), Image.LANCZOS)


def joined(way, background, text):
    """The mark standing in for the O, followed by "cite"."""
    image = Image.new("RGB", (1200, 360), background)
    face = ImageFont.truetype(SANS, 230)
    left, top, right, bottom = face.getbbox("Ocite"[0])
    height = bottom - top
    mark = symbol(way, height)
    width = height + 14 + int(face.getlength("cite"))
    x = (1200 - width) // 2
    baseline = 180 + height // 2
    image.paste(mark, (x, baseline - height), mark)
    ImageDraw.Draw(image).text((x + height + 14, baseline), "cite", font=face, fill=text, anchor="ls")
    return image


def lockup(way, background, text):
    image = Image.new("RGB", (1200, 360), background)
    mark = symbol(way, 200)
    image.paste(mark, (150, 80), mark)
    ImageDraw.Draw(image).text((420, 172), "Ocite", font=ImageFont.truetype(SANS, 180), fill=text, anchor="lm")
    return image


def banner(way="2-blue", back=("#2f4bff", "#121d78"), soft="#c3ccff", rule=ORANGE):
    """640x360, BotFather's description picture. Drawn at twice the size, then reduced."""
    image = gradient(*back).resize((1280, 1280)).crop((0, 280, 1280, 1000))
    draw = ImageDraw.Draw(image)
    mark = symbol(way, 190)
    image.paste(mark, (120, 150), mark)
    draw.text((360, 240), "Ocite", font=ImageFont.truetype(SANS, 156), fill=WHITE, anchor="lm")
    draw.text((120, 460), "Ask in plain words.", font=ImageFont.truetype(REGULAR, 64), fill=WHITE, anchor="lm")
    draw.text((120, 548), "Get the article, with its source.", font=ImageFont.truetype(REGULAR, 64), fill=soft, anchor="lm")
    draw.rounded_rectangle((120, 628, 232, 644), radius=8, fill=rule)
    return image.resize((640, 360), Image.LANCZOS)


def main():
    DIR.mkdir(exist_ok=True)
    avatars = {way: avatar(way) for way in WAYS}
    for way, image in avatars.items():
        image.save(DIR / f"avatar-{way}.png")
    light, dark = lockup("1-paper", WHITE, INK), lockup("3-night", DARK, WHITE)
    light.save(DIR / "wordmark-light.png")
    joined("1-paper", WHITE, INK).save(DIR / "wordmark-joined-light.png")
    joined("3-night", DARK, WHITE).save(DIR / "wordmark-joined-dark.png")
    dark.save(DIR / "wordmark-dark.png")
    intro = banner()
    intro.save(DIR / "banner-640x360.png")
    banner("4-orange", ("#ff7a45", "#f0431f"), "#fff1ea", INK).save(DIR / "banner-orange-640x360.png")
    sheet = Image.new("RGB", (1320, 960), "#dfe1e6")
    draw = ImageDraw.Draw(sheet)
    label = ImageFont.truetype(SANS, 28)
    for index, (way, image) in enumerate(avatars.items()):
        left = 40 + index * 320
        for size, top in ((280, 30), (56, 380)):
            circle = Image.new("L", (size * 4, size * 4), 0)
            ImageDraw.Draw(circle).ellipse((0, 0, size * 4 - 1, size * 4 - 1), fill=255)
            sheet.paste(image.resize((size, size), Image.LANCZOS), (left, top), circle.resize((size, size), Image.LANCZOS))
        draw.text((left + 140, 345), way[0], font=label, fill=INK, anchor="mm")
        draw.text((left + 74, 408), "Ocite", font=label, fill=INK, anchor="lm")
    sheet.paste(light.resize((600, 180), Image.LANCZOS), (40, 490))
    sheet.paste(dark.resize((600, 180), Image.LANCZOS), (40, 700))
    sheet.paste(intro, (660, 505))
    sheet.save(DIR / "sheet.png")


if __name__ == "__main__":
    main()
