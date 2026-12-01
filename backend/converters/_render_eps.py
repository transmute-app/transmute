"""Rasterize one EPS without importing the application's WeasyPrint settings."""

import sys

from PIL import Image


if __name__ == "__main__":
    try:
        with Image.open(sys.argv[1], formats=["EPS"]) as image:
            image.load()
            image.save(sys.argv[2], format="PPM")
    except (OSError, ValueError) as exc:
        sys.exit(str(exc))
