"""Tests for PillowCompressor."""

from PIL import Image, PngImagePlugin

from compressors.pillow_compress import PillowCompressor


def _frames(color_count: int = 3, size: tuple[int, int] = (64, 48)) -> list[Image.Image]:
    colors = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0)]
    return [Image.new('RGB', size, colors[i % len(colors)]) for i in range(color_count)]


def _compress(tmp_path, monkeypatch, src, media_type):
    tmp_dir = tmp_path / 'tmp'
    tmp_dir.mkdir()
    out_dir = tmp_path / 'out'
    out_dir.mkdir()
    monkeypatch.setattr(
        'compressors.pillow_compress.get_settings',
        lambda: type('Settings', (), {'tmp_dir': tmp_dir})(),
    )
    compressor = PillowCompressor(str(src), str(out_dir), media_type)
    [output] = compressor.compress(compression_level='balanced')
    return output


def test_multipage_tiff_keeps_every_page(tmp_path, monkeypatch):
    src = tmp_path / 'multipage.tiff'
    first, *rest = _frames()
    first.save(src, save_all=True, append_images=rest)

    output = _compress(tmp_path, monkeypatch, src, 'tiff')

    with Image.open(output) as img:
        assert img.n_frames == 3


def test_animated_webp_keeps_every_frame(tmp_path, monkeypatch):
    src = tmp_path / 'animated.webp'
    first, *rest = _frames()
    first.save(src, save_all=True, append_images=rest, duration=[100, 200, 300], loop=0, lossless=True)

    output = _compress(tmp_path, monkeypatch, src, 'webp')

    with Image.open(output) as img:
        assert img.n_frames == 3
        durations = []
        for i in range(img.n_frames):
            img.seek(i)
            img.load()
            durations.append(img.info['duration'])
        assert durations == [100, 200, 300]


def test_animated_png_keeps_every_frame(tmp_path, monkeypatch):
    src = tmp_path / 'animated.png'
    first, *rest = _frames()
    first.save(src, save_all=True, append_images=rest, duration=[100, 200, 300], loop=0)

    output = _compress(tmp_path, monkeypatch, src, 'png')

    with Image.open(output) as img:
        assert img.n_frames == 3
        durations = []
        for i in range(img.n_frames):
            img.seek(i)
            durations.append(img.info['duration'])
        assert durations == [100, 200, 300]


def test_single_frame_png_is_still_compressed(tmp_path, monkeypatch):
    src = tmp_path / 'single.png'
    Image.new('RGB', (64, 48), (10, 20, 30)).save(src, compress_level=0)

    output = _compress(tmp_path, monkeypatch, src, 'png')

    with Image.open(output) as img:
        assert getattr(img, 'n_frames', 1) == 1
        assert img.getpixel((0, 0)) == (10, 20, 30)


def test_apng_with_poster_image_keeps_its_animation(tmp_path, monkeypatch):
    src = tmp_path / 'poster.png'
    poster, *animation = _frames(color_count=3)
    poster.save(
        src, save_all=True, append_images=animation, default_image=True,
        duration=[100, 200], loop=0,
    )

    output = _compress(tmp_path, monkeypatch, src, 'png')

    with Image.open(output) as img:
        assert img.info.get('default_image') is True
        assert img.n_frames == 3
        assert img.getpixel((0, 0)) == (255, 0, 0)
        durations = []
        for i in range(1, img.n_frames):
            img.seek(i)
            img.load()
            durations.append(img.info['duration'])
            assert img.getpixel((0, 0)) == [(0, 255, 0), (0, 0, 255)][i - 1]
        assert durations == [100, 200]


def test_translucent_apng_frames_are_not_blended_twice(tmp_path, monkeypatch):
    src = tmp_path / 'translucent.png'
    colors = [(255, 0, 0, 255), (0, 255, 0, 128), (0, 0, 255, 128)]
    first, *rest = [Image.new('RGBA', (64, 48), c) for c in colors]
    first.save(
        src, save_all=True, append_images=rest, duration=[100, 200, 300], loop=0,
        blend=PngImagePlugin.Blend.OP_OVER,
    )
    with Image.open(src) as img:
        expected = []
        for i in range(img.n_frames):
            img.seek(i)
            img.load()
            expected.append(img.convert('RGBA').getpixel((0, 0)))

    output = _compress(tmp_path, monkeypatch, src, 'png')

    with Image.open(output) as img:
        actual = []
        for i in range(img.n_frames):
            img.seek(i)
            img.load()
            actual.append(img.convert('RGBA').getpixel((0, 0)))
    assert actual == expected
