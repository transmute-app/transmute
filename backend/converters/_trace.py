"""Trace RGBA pixels without imposing a canvas or animation policy."""

import importlib.util

from PIL import Image


def tracing_available() -> bool:
    return importlib.util.find_spec("vtracer") is not None


def trace_rgba(image: Image.Image, **options) -> str:
    import vtracer

    return vtracer.Config(**options).convert_pixels(image.tobytes(), *image.size)
