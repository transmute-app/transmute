from pathlib import Path
import shutil
import subprocess

import pytest

from converters import FFmpegConverter, OggAudioInputConverter, OggAudioOutputConverter
from registry import registry


SAMPLES = Path(__file__).resolve().parents[3] / 'assets' / 'samples'
CODECS = {'mp3': 'mp3', 'wav': 'pcm_s16le', 'flac': 'flac', 'm4a': 'aac', 'opus': 'opus'}
SOURCES = {'mp3', 'wav', 'flac'}
needs_probe = pytest.mark.skipif(
    not registry.get_converter('OggAudioInputConverter'), reason='requires FFmpeg and ffprobe',
)


def test_ogg_routes(tmp_path):
    assert OggAudioInputConverter.get_formats_compatible_with('OGG') == CODECS.keys()
    assert not OggAudioInputConverter('sample.ogg', str(tmp_path), 'ogg', 'aac').can_convert()
    assert not OggAudioOutputConverter('sample.m4a', str(tmp_path), 'm4a', 'ogg').can_convert()
    assert registry.get_converter_for_conversion('ogg', 'mp4') is None
    assert registry.get_converter_for_conversion('ogg', 'aac') is None
    assert registry.get_converter_for_conversion('m4a', 'ogg') is None

    if registry.get_converter('OggAudioInputConverter'):
        assert registry.get_compatible_formats_and_qualities('ogg').keys() == CODECS.keys()
    if registry.get_converter('OggAudioOutputConverter'):
        matrix = registry.get_format_compatibility_matrix()
        assert {fmt for fmt, targets in matrix.items() if 'ogg' in targets} == SOURCES
    if registry.get_converter('FFmpegConverter'):
        for pair in [('oga', 'mp3'), ('ogv', 'mp4'), ('wav', 'oga'), ('mp4', 'ogv'), ('mp3', 'wav')]:
            assert registry.get_converter_for_conversion(*pair) is FFmpegConverter


def test_ogg_optional_dependencies(monkeypatch, tmp_path):
    monkeypatch.setattr(OggAudioInputConverter, 'ffprobe_path', str(tmp_path / 'missing'))
    assert not OggAudioInputConverter.can_register()
    monkeypatch.setattr(subprocess, 'run', lambda *a, **kw: subprocess.CompletedProcess([], 0, ' A..X.D vorbis'))
    assert not OggAudioOutputConverter.can_register()


@pytest.mark.parametrize('streams,accepted', [
    ([], False),
    ([{'codec_type': 'video'}], False),
    ([{'codec_type': 'audio'}, {'codec_type': 'video'}], False),
    ([{'codec_type': 'audio'}, {'codec_type': 'video', 'disposition': {'attached_pic': 1}}], True),
])
def test_ogg_stream_selection(monkeypatch, tmp_path, streams, accepted):
    source = tmp_path / 'sample.ogg'
    source.touch()
    data = {'format': {'format_name': 'ogg'}, 'streams': streams}
    monkeypatch.setattr(FFmpegConverter, '_probe_file_media_data', classmethod(lambda cls, path: data))
    targets = OggAudioInputConverter.get_formats_compatible_with('ogg', source)
    assert targets == (CODECS.keys() if accepted else set())


@needs_probe
@pytest.mark.parametrize('sample', ['ogv.ogv', 'mp3.mp3', None], ids=['mixed', 'wrong-container', 'corrupt'])
def test_reject_unsupported_ogg(safe_path_test_settings, sample):
    dirs = safe_path_test_settings
    source = dirs.upload_dir / ('a' * 32 + '.ogg')
    if sample:
        shutil.copyfile(SAMPLES / sample, source)
    else:
        source.write_bytes(b'OggS')
    assert not registry.get_compatible_formats_and_qualities('ogg', file_path=source)
    converter = OggAudioInputConverter(str(source), str(dirs.output_dir), 'ogg', 'mp3')
    assert not converter.can_convert()
    with pytest.raises(ValueError, match='Cannot convert'):
        converter.convert()
    assert not list(dirs.output_dir.iterdir())


def check_audio(path, codec):
    data = FFmpegConverter._probe_file_media_data(path)
    [stream] = data['streams']
    assert stream['codec_type'] == 'audio'
    assert stream['codec_name'] == codec
    assert stream['channels'] == 1
    assert float(data['format']['duration']) == pytest.approx(1, abs=0.05)
    if codec == 'vorbis':
        assert data['format']['format_name'] == 'ogg'


@needs_probe
@pytest.mark.parametrize('target,codec', CODECS.items())
def test_ogg_audio_round_trip(safe_path_test_settings, target, codec):
    dirs = safe_path_test_settings
    source = dirs.upload_dir / ('b' * 32 + '.ogg')
    shutil.copyfile(SAMPLES / 'ogg.ogg', source)
    assert registry.get_compatible_formats_and_qualities('ogg', file_path=source).keys() == CODECS.keys()
    reader = registry.get_converter_for_conversion('ogg', target)
    assert reader is OggAudioInputConverter
    [output] = reader(str(source), str(dirs.output_dir), 'ogg', target).convert()
    assert Path(output) == dirs.output_dir / source.with_suffix(f'.{target}').name
    check_audio(output, codec)

    if target in SOURCES and registry.get_converter('OggAudioOutputConverter'):
        writer = registry.get_converter_for_conversion(target, 'ogg')
        assert writer is OggAudioOutputConverter
        [encoded] = writer(output, str(dirs.tmp_dir), target, 'ogg').convert(quality='high')
        assert Path(encoded) == dirs.tmp_dir / source.name
        check_audio(encoded, 'vorbis')
