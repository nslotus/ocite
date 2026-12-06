"""Third round: modern On File marks (gradients, geometry, glass). Needs Pillow.
Run from on-file: python brand/make_logos_3.py"""

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

from make_logos import INK, OUT, SANS, SCALE, SERIF, SIZE, font, px

W = SIZE * SCALE
WHITE, DARK = "#ffffff", "#0b0d12"


def gradient(start, end, third=None):
    """A diagonal blend, top left to bottom right."""
    stops = [start, third, end] if third else [start, end]
    rgb = [tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in stops]
    small = Image.new("RGB", (64, 64))
    for y in range(64):
        for x in range(64):
            # Stretched so the blend is complete inside the circle Telegram crops to.
            t = min(1.0, max(0.0, ((x + y) / 126 - 0.15) / 0.7)) * (len(rgb) - 1)
            i = min(int(t), len(rgb) - 2)
            small.putpixel((x, y), tuple(round(a + (b - a) * (t - i)) for a, b in zip(rgb[i], rgb[i + 1])))
    return small.resize((W, W), Image.BICUBIC)


def mask(paint):
    layer = Image.new("L", (W, W), 0)
    paint(ImageDraw.Draw(layer))
    return layer


def fill(image, shape, what, alpha=1.0):
    source = Image.new("RGB", (W, W), what) if isinstance(what, str) else what
    image.paste(source, (0, 0), shape.point(lambda v: int(v * alpha)))


def rect(*xy, r):
    return mask(lambda d: d.rounded_rectangle(px(*xy), radius=r * SCALE, fill=255))


def poly(*xy):
    return mask(lambda d: d.polygon(px(*xy), fill=255))


def fold():
    """J: one white page with a folded corner."""
    image = gradient("#7b3ff2", "#14b8f5")
    page = ImageChops.subtract(rect(190, 150, 450, 490, r=44), poly(350, 140, 460, 140, 460, 250))
    fill(image, page, WHITE)
    fill(image, poly(352, 150, 450, 248, 372, 248, 352, 228), WHITE, 0.55)
    for y, width in ((300, 168), (356, 168), (412, 100)):
        fill(image, rect(236, y, 236 + width, y + 28, r=14), gradient("#7b3ff2", "#14b8f5"))
    return image


def bars():
    """K: an F built from three bars, the middle one highlighted like the line that answers."""
    image = Image.new("RGB", (W, W), DARK)
    fill(image, rect(190, 164, 450, 236, r=36), WHITE)
    fill(image, rect(190, 272, 394, 344, r=36), gradient("#c6ff4d", "#2ee6a6"))
    fill(image, rect(190, 380, 262, 476, r=36), WHITE)
    return image


def glass():
    """L: two frosted cards over a warm blend."""
    image = gradient("#ff8a3d", "#6a2cf5", "#f0357f")
    fill(image, rect(236, 130, 468, 424, r=48), WHITE, 0.30)
    front = rect(172, 214, 404, 510, r=48)
    blurred = image.filter(ImageFilter.GaussianBlur(14 * SCALE))
    fill(image, front, blurred)
    fill(image, front, WHITE, 0.72)
    ImageDraw.Draw(image).text(px(288, 362), "§", font=font(SERIF, 150), fill="#5b21b6", anchor="mm")
    return image


def glow():
    """M: a gradient section sign glowing on near-black."""
    image = Image.new("RGB", (W, W), DARK)
    sign = mask(lambda d: d.text(px(320, 306), "§", font=font(SERIF, 370), fill=255, anchor="mm"))
    blend = gradient("#22d3ee", "#e879f9", "#818cf8")
    fill(image, sign.filter(ImageFilter.GaussianBlur(26 * SCALE)), blend, 0.9)
    fill(image, sign, blend)
    return image


def ring():
    """N: an O with a folded file corner."""
    image = Image.new("RGB", (W, W), "#f4f4f1")
    outer = rect(160, 160, 480, 480, r=116)
    shape = ImageChops.subtract(outer, rect(244, 244, 396, 396, r=46))
    shape = ImageChops.subtract(shape, poly(366, 150, 490, 150, 490, 274))
    fill(image, shape, gradient("#2540ff", "#101a66"))
    fill(image, poly(384, 168, 472, 256, 400, 256, 384, 240), "#ff5a36")
    return image


def check():
    """O: stacked layers, the top one marked as found."""
    image = gradient("#052e2b", "#0f766e")
    for index, (y, alpha) in enumerate(((390, 0.28), (318, 0.55), (246, 1.0))):
        fill(image, poly(320, y - 96, 488, y, 320, y + 96, 152, y), "#041f1d")
        fill(image, poly(320, y - 108, 488, y - 12, 320, y + 84, 152, y - 12), "#5eead4" if index == 2 else WHITE, alpha)
    ImageDraw.Draw(image).line(px(268, 234, 304, 258, 376, 208), fill="#052e2b", width=26 * SCALE, joint="curve")
    return image


def main():
    made = {"j-page": fold(), "k-bars": bars(), "l-glass": glass(), "m-glow": glow(), "n-ring": ring(), "o-layers": check()}
    for name, image in made.items():
        made[name] = image.resize((SIZE, SIZE), Image.LANCZOS)
        made[name].save(OUT / f"logo-{name}.png")
    sheet = Image.new("RGB", (1020, 940), WHITE)
    draw = ImageDraw.Draw(sheet)
    label = ImageFont.truetype(SANS, 26)
    for index, (name, image) in enumerate(made.items()):
        left, base = 40 + (index % 3) * 330, (index // 3) * 470
        for size, top in ((280, 30), (56, 382)):
            circle = Image.new("L", (size * SCALE, size * SCALE), 0)
            ImageDraw.Draw(circle).ellipse((0, 0, size * SCALE - 1, size * SCALE - 1), fill=255)
            sheet.paste(image.resize((size, size), Image.LANCZOS), (left, base + top),
                        circle.resize((size, size), Image.LANCZOS))
        draw.text((left + 140, base + 345), name[0].upper(), font=label, fill=INK, anchor="mm")
        draw.text((left + 74, base + 410), "On File", font=label, fill=INK, anchor="lm")
    sheet.save(OUT / "logo-sheet-3.png")


if __name__ == "__main__":
    main()
