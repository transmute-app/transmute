"""Tests for PillowCompressor."""

from PIL import Image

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
