"""Shared pixel normalization for Pillow image converters."""

from PIL import Image


def scale_grayscale_16(img: Image.Image) -> Image.Image:
    """Map 16-bit samples to 8 bits, preserving any exact tRNS key."""
    transparency = img.info.get('transparency')
    img_i = img.convert('I')
    scaled = img_i.point(lambda value: value / 256).convert('L')
    scaled.info.pop('transparency', None)
    if isinstance(transparency, int) and not isinstance(transparency, bool):
        # get_flattened_data creates a Python integer per pixel.
        # Limit that temporary tuple to one strip at a time.
        alpha = Image.new('L', img.size)
        strip_height = 64
        for top in range(0, img.height, strip_height):
            bottom = min(top + strip_height, img.height)
            strip = img_i.crop((0, top, img.width, bottom))
            mask = bytes(0 if v == transparency else 255 for v in strip.get_flattened_data())
            alpha.paste(Image.frombytes('L', strip.size, mask), (0, top))
        return Image.merge('LA', (scaled, alpha)).convert('RGBA')
    return scaled
