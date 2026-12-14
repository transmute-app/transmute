import base64
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import pytest

from converters import AssimpConverter, TrimeshConverter
from converters.assimp_convert import _embed_gltf_buffer, _workspace
from registry import registry


SAMPLES = Path(__file__).resolve().parents[3] / "assets" / "samples"
requires_assimp = pytest.mark.skipif(
    not AssimpConverter.can_register(), reason="Sandboxed Assimp is unavailable."
)


def _sample(settings, fmt):
    source = settings.upload_dir / f"{'a' * 32}.{fmt}"
    shutil.copyfile(SAMPLES / f"{fmt}.{fmt}", source)
    return source


def test_conversion_matrix():
    scenes = {"x", "fbx", "dae", "3ds", "gltf"}
    meshes = {"glb", "obj", "stl", "ply"}
    for fmt in scenes:
        assert AssimpConverter.get_formats_compatible_with(fmt.upper()) == (scenes | meshes) - {fmt}
    for fmt in meshes | {"3mf", "off"}:
        assert AssimpConverter.get_formats_compatible_with(fmt) == scenes
    assert AssimpConverter.get_formats_compatible_with("pdf") == set()


def test_missing_dependency_disables_converter(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda _: None)
    assert not AssimpConverter.can_register()


@pytest.mark.skipif(sys.platform != "linux", reason="Linux Landlock requires local scratch")
def test_synchronous_workspace_ignores_bind_mounted_tmpdir(tmp_path, monkeypatch):
    monkeypatch.delenv("_TRANSMUTE_LOCAL_TMPDIR", raising=False)
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    with _workspace() as work:
        assert Path(work).parent == Path("/tmp")
    assert not Path(work).exists()


def test_gltf_only_embeds_the_expected_sidecar(tmp_path):
    model = tmp_path / "output.gltf"
    model.write_text('{"buffers":[{"byteLength":3,"uri":"output.bin"}]}')
    model.with_suffix(".bin").write_bytes(b"abc")
    _embed_gltf_buffer(model)
    buffer, = json.loads(model.read_text())["buffers"]
    assert buffer["uri"] == "data:application/octet-stream;base64,YWJj"

    model.write_text('{"buffers":[{"byteLength":3,"uri":"other.bin"}]}')
    (tmp_path / "other.bin").write_bytes(b"xyz")
    with pytest.raises(RuntimeError, match="invalid glTF buffer"):
        _embed_gltf_buffer(model)


def test_existing_file_is_preserved_on_skip_or_failure(safe_path_test_settings, monkeypatch):
    settings = safe_path_test_settings
    source = _sample(settings, "x")
    target = settings.output_dir / f"{source.stem}.fbx"
    target.write_bytes(b"previous")
    converter = AssimpConverter(str(source), str(settings.output_dir), "x", "fbx")
    assert converter.convert(overwrite=False) == [str(target)]

    def fail(command, **kwargs):
        (kwargs["cwd"] / "output.fbx").write_bytes(b"partial")
        return subprocess.CompletedProcess(command, 1, "ERROR: invalid scene", "")

    monkeypatch.setattr("converters.assimp_convert._assimp_command", lambda _: ["assimp"])
    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(RuntimeError, match="invalid scene"):
        converter.convert()
    assert target.read_bytes() == b"previous"


@requires_assimp
def test_registry_preserves_existing_mesh_routes():
    get = registry.get_converter_for_conversion
    assert get("X", "FBX") is AssimpConverter
    assert get("glb", "dae") is AssimpConverter
    assert get("3ds", "obj") is AssimpConverter
    assert get("glb", "obj") is TrimeshConverter


@requires_assimp
def test_directx_to_binary_fbx_to_standalone_gltf(safe_path_test_settings):
    import trimesh

    settings = safe_path_test_settings
    source = _sample(settings, "x")
    output = str(settings.output_dir)
    fbx, = AssimpConverter(str(source), output, "x", "fbx").convert()
    assert Path(fbx).read_bytes().startswith(b"Kaydara FBX Binary")

    gltf, = AssimpConverter(fbx, output, "fbx", "gltf").convert()
    download = Path(gltf).rename(settings.tmp_dir / "pyramid.gltf")
    document = json.loads(download.read_bytes())
    assert document["asset"]["version"] == "2.0"
    assert document["buffers"][0]["uri"].startswith("data:")
    mesh = trimesh.load_mesh(download)
    assert len(mesh.faces) == 6
    assert mesh.extents == pytest.approx([2, 1.5, 2])


@requires_assimp
def test_external_gltf_buffer_cannot_read_another_upload(safe_path_test_settings):
    settings = safe_path_test_settings
    source = _sample(settings, "gltf")
    document = json.loads(source.read_bytes())
    buffer = document["buffers"][0]
    other = settings.upload_dir / f"{'b' * 32}.bin"
    other.write_bytes(base64.b64decode(buffer["uri"].split(",", 1)[1]))
    buffer["uri"] = str(other.resolve())
    source.write_text(json.dumps(document))

    with pytest.raises(RuntimeError, match="Assimp conversion failed"):
        AssimpConverter(str(source), str(settings.output_dir), "gltf", "glb").convert()
    assert not list(settings.output_dir.iterdir())
