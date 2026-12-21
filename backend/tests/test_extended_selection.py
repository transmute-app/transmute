import json

import pytest

from tests.extended_selection import relevant, select_cases, targets
from tests.sharding import plan_shards


def test_relevance_before_docker_setup():
    for path in ("frontend/src/app.ts", "docs/index.md", "backend/tests/README.md",
                 "backend/tests/converters/test_ffmpeg_convert.py", "backend/tests/flows/client.py"):
        assert not relevant(path)
    for path in ("assets/samples/md.md", "backend/tests/converters/test_all_conversions.py",
                 "backend/converters/ffmpeg_convert.py", "backend/future.py", "docker/Dockerfile"):
        assert relevant(path)


def test_ffmpeg_change_reaches_subclasses_and_transitive_consumers():
    implementations = {
        "FFmpegConverter": "converters.ffmpeg_convert",
        "OggAudioInputConverter": "converters.ffmpeg_convert",
        "AdditionalAudioInputConverter": "converters.audio_input_convert",
        "TGSExportConverter": "converters.tgs_export_convert",
        "PillowConverter": "converters.pillow_convert",
        "FFmpegCompressor": "compressors.ffmpeg_compress",
    }
    full, affected, samples = targets(["backend/converters/ffmpeg_convert.py"], implementations)
    assert not full and not samples
    assert affected == {
        "FFmpegConverter", "OggAudioInputConverter", "AdditionalAudioInputConverter", "TGSExportConverter",
    }


def test_shared_helper_and_subprocess_worker():
    implementations = {
        "PillowConverter": "converters.pillow_convert",
        "RasterToSVGConverter": "converters.raster_to_svg_convert",
        "MeshRenderConverter": "converters.mesh_render_convert",
    }
    paths = ["backend/converters/_image.py", "backend/converters/_mesh_render_worker.py"]
    assert targets(paths, implementations) == (set(), set(implementations), set())


def test_interfaces_and_fallbacks():
    both = {"conversions", "compressions"}
    assert targets(["backend/compressors/compressor_interface.py"], {})[0] == {"compressions"}
    assert targets(["backend/converters/converter_interface.py"], {})[0] == {"conversions"}
    assert targets(["backend/converters/deleted.py"], {})[0] == {"conversions"}
    for path in ["backend/new.py", "backend/registry/registry.py", "docker/Dockerfile",
                 "requirements.txt", "assets/samples/deleted.png"]:
        assert targets([path], {})[0] == both


def test_union_of_samples_and_implementations_includes_checks_once():
    cases = {
        "conversions": [
            ("jpeg", "PillowConverter", "png.png"),
            ("high", "PillowConverter", "png.png"),
            ("pdf", "PyMuPDFConverter", "png.png"),
            ("gif", "PillowConverter", "bmp.bmp"),
            ("mp3", "FFmpegConverter", "wav.wav"),
            ("check", None, None),
        ],
        "compressions": [("png", "PillowCompressor", "png.png"), ("check", None, None)],
    }
    selection = targets(["assets/samples/png.png", "backend/converters/pillow_convert.py"],
                        {"PillowConverter": "converters.pillow_convert"})
    assert select_cases(cases, *selection) == {
        "conversions": ["jpeg", "high", "pdf", "gif", "check"],
        "compressions": ["png", "check"],
    }
    assert select_cases(cases, set(), {"FFmpegConverter"}, set()) == {"conversions": ["mp3", "check"]}
    with pytest.raises(ValueError, match="MissingConverter"):
        select_cases(cases, set(), {"MissingConverter"}, {"png.png"})
    with pytest.raises(ValueError, match="unknown.xyz"):
        select_cases(cases, set(), {"FFmpegConverter"}, {"unknown.xyz"})


def test_adaptive_matrix_uses_duration_limits_and_fallback(tmp_path):
    names = [f"test_{i}" for i in range(80)]
    history = tmp_path / "timings.json"
    history.write_text(json.dumps({names[0]: 15}))
    assert set(plan_shards(names, 14, history).values()) == {1, 2, 3, 4, 5}
    assert set(plan_shards(names, 2, history).values()) == {1, 2}
    assert plan_shards(names[:1], 14, history) == {names[0]: 1}
    assert list(plan_shards(names, 14, None).values()) == [1, 2] * 40
    history.write_text(json.dumps({names[0]: 500}))
    assert max(plan_shards(names, 14, history).values()) == 14
    assert max(plan_shards(names[:3], 14, history).values()) == 3
