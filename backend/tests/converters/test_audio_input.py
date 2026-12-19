from pathlib import Path
import shutil
import struct
import subprocess

import numpy as np
import pytest

from converters import AdditionalAudioInputConverter as AudioInput
from converters import FFmpegConverter, OggAudioOutputConverter
from registry import registry


SAMPLES = Path(__file__).resolve().parents[3] / 'assets' / 'samples'
# Expected input codec, channels and WAV precision for each generated tone.
CASES = {
    'amr': ('amr_nb', 1, 16),
    'ape': ('ape', 2, 16),
    'au': ('pcm_mulaw', 1, 16),
    'caf': ('alac', 2, 24),
    'dsf': ('dsd_lsbf_planar', 1, 24),
    'dts': ('dts', 6, 16),
    'eac3': ('eac3', 6, 16),
    'tta': ('tta', 2, 24),
    'wv': ('wavpack', 2, 32),
}
TARGETS = {'wav', 'flac', 'mp3'}
needs_audio = pytest.mark.skipif(
    not registry.get_converter('AdditionalAudioInputConverter'), reason='requires FFmpeg and ffprobe',
)


def test_audio_input_routes(tmp_path):
    assert AudioInput.supported_input_formats == CASES.keys()
    assert not AudioInput.get_formats_compatible_with('mp3')
    for fmt in CASES:
        assert AudioInput.get_formats_compatible_with(fmt.upper()) == TARGETS
        for target in TARGETS:
            assert AudioInput('placeholder', str(tmp_path), fmt, target).can_convert()
        assert not AudioInput('placeholder', str(tmp_path), fmt, 'aac').can_convert()
        assert registry.get_converter_for_conversion(fmt, 'aac') is None
        assert not registry.get_converters_for_output_format(fmt)
        if registry.get_converter('AdditionalAudioInputConverter'):
            assert registry.get_compatible_formats_and_qualities(fmt) == {
                'wav': set(), 'flac': set(), 'mp3': {'high', 'medium', 'low'},
            }
    if registry.get_converter('FFmpegConverter'):
        assert registry.get_converter_for_conversion('mp3', 'wav') is FFmpegConverter
        assert registry.get_converter_for_conversion('ac3', 'flac') is FFmpegConverter
    if registry.get_converter('OggAudioOutputConverter'):
        assert registry.get_converter_for_conversion('wav', 'ogg') is OggAudioOutputConverter


def test_decoder_detection_and_missing_tools(monkeypatch, tmp_path):
    codecs = (
        ' D.AIL. amr_nb AMR (decoders: amrnb)\n DEAILS dts DTS (decoders: dca)\n'
        ' .EAIL. fake Encoder\n D.V.L. h264 Video'
    )
    monkeypatch.setattr(subprocess, 'run', lambda *a, **kw: subprocess.CompletedProcess([], 0, codecs))
    assert AudioInput._audio_decoders(str(tmp_path / 'ffmpeg')) == {'amr_nb', 'dts'}
    monkeypatch.setattr(AudioInput, 'ffprobe_path', str(tmp_path / 'missing'))
    assert not AudioInput.can_register()


def test_caf_requires_a_decodable_audio_stream(monkeypatch, tmp_path):
    path = tmp_path / 'test.caf'
    path.touch()
    stream = {'codec_type': 'audio', 'codec_name': 'alac', 'sample_rate': '44100', 'channels': 2}
    cover = {'codec_type': 'video', 'disposition': {'attached_pic': 1}}
    data = {'format': {'format_name': 'caf'}, 'streams': [cover, stream]}
    calls = []

    def probe(path):
        calls.append(path)
        return data

    monkeypatch.setattr(AudioInput, '_probe_file_media_data', staticmethod(probe))
    monkeypatch.setattr(AudioInput, '_audio_decoders', staticmethod(lambda path: {'alac'}))
    assert AudioInput.get_formats_compatible_with('caf', path) == TARGETS
    assert AudioInput.get_formats_compatible_with('ape', path) == set()
    assert calls == [path.resolve()]
    stream['codec_name'] = 'unknown'
    path.write_bytes(b'new file')
    assert not AudioInput.get_formats_compatible_with('caf', path)
    assert len(calls) == 2
    stream['codec_name'] = 'alac'
    cover['disposition']['attached_pic'] = 0
    path.write_bytes(b'video')
    assert not AudioInput.get_formats_compatible_with('caf', path)
    data['streams'] = [stream]
    stream['sample_rate'] = 'N/A'
    path.write_bytes(b'bad rate')
    assert not AudioInput.get_formats_compatible_with('caf', path)


@needs_audio
@pytest.mark.parametrize('mislabeled', [False, True], ids=['corrupt', 'mislabeled'])
def test_invalid_audio_rejected(safe_path_test_settings, mislabeled):
    dirs = safe_path_test_settings
    source = dirs.upload_dir / ('c' * 32 + '.ape')
    source.write_bytes((SAMPLES / 'amr.amr').read_bytes() if mislabeled else b'invalid')
    assert not registry.get_compatible_formats_and_qualities('ape', file_path=source)
    converter = AudioInput(str(source), str(dirs.output_dir), 'ape', 'wav')
    assert not converter.can_convert()
    with pytest.raises(ValueError, match='Cannot convert'):
        converter.convert()
    assert not list(dirs.output_dir.iterdir())


def decode(path):
    # Count decoded samples so MP3 encoder padding and CAF packet duration
    # estimates do not affect comparisons. All fixture tones are below 1 kHz.
    [stream] = FFmpegConverter._probe_file_media_data(path)['streams']
    raw = subprocess.check_output([
        FFmpegConverter.ffmpeg_path, '-v', 'error', '-xerror', '-i', str(path),
        '-ar', '8000', '-f', 'f32le', '-',
    ])
    return stream, np.frombuffer(raw, dtype='<f4').reshape(-1, stream['channels'])


@needs_audio
def test_dsd128_flac_rate(safe_path_test_settings):
    dirs = safe_path_test_settings
    source = dirs.upload_dir / ('b' * 32 + '.dsf')
    data = bytearray((SAMPLES / 'dsf.dsf').read_bytes())
    # Double the rate in the DSF fmt chunk to play the same bits at DSD128.
    struct.pack_into('<I', data, 56, 5_644_800)
    source.write_bytes(data)
    [output] = AudioInput(str(source), str(dirs.output_dir), 'dsf', 'flac').convert()
    original, samples = decode(source)
    stream, audio = decode(output)
    assert int(original['sample_rate']) == 705_600
    assert int(stream['sample_rate']) == 352_800
    assert abs(len(audio) - len(samples)) <= 1


@needs_audio
def test_float_caf_to_wav(safe_path_test_settings):
    dirs = safe_path_test_settings
    source = dirs.upload_dir / ('d' * 32 + '.caf')
    subprocess.run([
        FFmpegConverter.ffmpeg_path, '-v', 'error', '-i', str(SAMPLES / 'caf.caf'),
        '-c:a', 'pcm_f32le', str(source),
    ], check=True)
    [output] = AudioInput(str(source), str(dirs.output_dir), 'caf', 'wav').convert()
    stream, audio = decode(output)
    assert stream['codec_name'] == 'pcm_f32le'
    np.testing.assert_array_equal(audio, decode(source)[1])


@needs_audio
@pytest.mark.parametrize('fmt', CASES)
def test_decoded_audio_content(safe_path_test_settings, fmt):
    dirs = safe_path_test_settings
    source = dirs.upload_dir / ('a' * 32 + f'.{fmt}')
    shutil.copyfile(SAMPLES / f'{fmt}.{fmt}', source)
    codec, channels, bits = CASES[fmt]
    assert registry.get_compatible_formats_and_qualities(fmt, file_path=source).keys() == TARGETS
    original, samples = decode(source)
    assert original['codec_name'] == codec and original['channels'] == channels

    for target in sorted(TARGETS):
        converter = registry.get_converter_for_conversion(fmt, target)
        assert converter is AudioInput
        [output] = converter(str(source), str(dirs.output_dir), fmt, target).convert(quality='medium')
        assert Path(output) == dirs.output_dir / f'{source.stem}.{target}'
        stream, audio = decode(output)
        assert stream['codec_name'] == (f'pcm_s{bits}le' if target == 'wav' else target)
        assert abs(len(audio) - len(samples)) <= 1
        assert np.all(np.mean(audio ** 2, axis=0) > 1e-5)
        if target == 'mp3' and channels > 2:
            assert stream['channel_layout'] == 'stereo'
        else:
            assert stream['channels'] == channels
            if channels > 2:
                assert stream['channel_layout'] == original['channel_layout'] == '5.1(side)'
            n = min(len(audio), len(samples))
            for before, after in zip(samples[:n].T, audio[:n].T):
                assert np.corrcoef(before, after)[0, 1] > 0.97
