"""Single-file scene conversion with the Open Asset Import Library."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess  # nosec B404
import sys
from tempfile import TemporaryDirectory

from core import validate_safe_path

from .converter_interface import ConverterInterface


def _workspace() -> TemporaryDirectory:
    # Landlock can fail on Docker Desktop bind mounts, including TMPDIR.
    # The supervisor supplies a local parent for queued jobs. Synchronous
    # conversions and registration probes own their temporary space directly.
    parent = None
    if sys.platform == "linux":
        parent = os.environ.get("_TRANSMUTE_LOCAL_TMPDIR", "/tmp")  # nosec B108
    return TemporaryDirectory(prefix="transmute-assimp-", dir=parent)


def _assimp_command(work: Path) -> list[str]:
    """Keep references in a model from opening other uploads or host files."""
    binary = shutil.which("assimp")
    if not binary:
        raise FileNotFoundError("Assimp is not installed.")
    if sys.platform == "linux":
        access = "read-file,write-file,make-reg,truncate"
        return [
            "/usr/bin/setpriv", "--no-new-privs",
            "--landlock-access", f"fs:{access}",
            "--landlock-rule", "path-beneath:read-file:/usr/lib",
            "--landlock-rule", f"path-beneath:read-file:{binary}",
            "--landlock-rule", f"path-beneath:{access}:{work}",
            binary,
        ]
    if sys.platform == "darwin":
        executable = Path(binary).resolve()
        # dyld opens the root directory to locate its shared cache. Homebrew
        # installs libassimp alongside the executable under the same prefix.
        profile = """
            (version 1)
            (allow default)
            (deny network* file-read-data file-write*)
            (allow file-read-data (literal "/") (literal (param "ASSIMP"))
                (subpath "/usr/lib") (subpath "/System/Library")
                (subpath "/System/Volumes/Preboot/Cryptexes") (subpath (param "LIB")))
            (allow file-read-data file-write* (subpath (param "WORK")))
        """
        return [
            "/usr/bin/sandbox-exec", "-D", f"ASSIMP={executable}",
            "-D", f"LIB={executable.parent.parent / 'lib'}",
            "-D", f"WORK={work}", "-p", profile, binary,
        ]
    raise RuntimeError("Assimp requires a filesystem sandbox.")


def _embed_gltf_buffer(model: Path) -> None:
    """Inline Assimp's .bin sidecar so renaming the download keeps it usable."""
    document = json.loads(model.read_bytes())
    sidecar = model.with_suffix(".bin")
    for buffer in document.get("buffers", []):
        uri = buffer.get("uri", "")
        if uri.startswith("data:"):
            continue
        # Only read the known exporter output, never a path from the model.
        if (
            uri != sidecar.name or sidecar.is_symlink() or not sidecar.is_file()
            or sidecar.stat().st_size != buffer["byteLength"]
        ):
            raise RuntimeError("Assimp produced an invalid glTF buffer.")
        data = base64.b64encode(sidecar.read_bytes()).decode("ascii")
        buffer["uri"] = f"data:application/octet-stream;base64,{data}"
    with model.open("w", encoding="utf-8") as stream:
        json.dump(document, stream, separators=(",", ":"))


class AssimpConverter(ConverterInterface):
    """Convert 3D scenes and bridge them to Transmute's existing mesh formats."""

    _scene_formats = {"x", "fbx", "dae", "3ds", "gltf"}
    # Assimp's exporter IDs differ from some filename extensions. objnomtl
    # produces a standalone OBJ without a reference to a separate MTL file.
    _exporters = {
        "x": "x", "fbx": "fbx", "dae": "collada", "3ds": "3ds", "gltf": "gltf2",
        "glb": "glb2", "obj": "objnomtl", "stl": "stl", "ply": "ply",
    }
    supported_output_formats = set(_exporters)
    supported_input_formats = supported_output_formats | {"off", "3mf"}

    @classmethod
    def can_register(cls) -> bool:
        try:
            with _workspace() as tmp:
                command = _assimp_command(Path(tmp).resolve())
                for query, required in (
                    ("listexport", set(cls._exporters.values())),
                    ("listext", {f"*.{fmt}" for fmt in cls.supported_input_formats}),
                ):
                    result = subprocess.run(  # nosec B603
                        [*command, query], capture_output=True, text=True, check=True, timeout=5,
                    )
                    if not required.issubset(result.stdout.replace(";", " ").split()):
                        return False
                return True
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return False

    @classmethod
    def get_formats_compatible_with(cls, format_type: str) -> set[str]:
        fmt = format_type.lower()
        if fmt not in cls.supported_input_formats:
            return set()
        if fmt in cls._scene_formats:
            return cls.supported_output_formats - {fmt}
        # Leave existing mesh-to-mesh conversions to TrimeshConverter.
        return cls._scene_formats.copy()

    def can_convert(self) -> bool:
        return self.output_type in self.get_formats_compatible_with(self.input_type)

    def convert(self, overwrite: bool = True, quality: str | None = None) -> list[str]:
        if not self.can_convert():
            raise ValueError(f"Conversion from {self.input_type} to {self.output_type} is not supported.")

        source = Path(self.input_file)
        target = Path(self.output_dir) / f"{source.stem}.{self.output_type}"
        validate_safe_path(source)
        validate_safe_path(target)
        if not source.is_file():
            raise FileNotFoundError(f"Input file not found: {source}")
        if not overwrite and target.is_file():
            return [str(target)]

        with _workspace() as tmp:
            work = Path(tmp).resolve()
            staged = work / f"input.{self.input_type}"
            output = work / f"output.{self.output_type}"
            shutil.copyfile(source, staged)
            command = [
                *_assimp_command(work), "export", str(staged), str(output),
                f"-f{self._exporters[self.output_type]}",
            ]
            try:
                result = subprocess.run(  # nosec B603
                    command, cwd=work, stdin=subprocess.DEVNULL,
                    capture_output=True, text=True, errors="replace", timeout=120,
                )
            except subprocess.TimeoutExpired as exc:
                raise RuntimeError("Assimp conversion timed out after 120 seconds.") from exc
            if result.returncode:
                detail = (result.stderr or result.stdout).strip().splitlines()
                reason = detail[-1].split("ERROR: ")[-1] if detail else f"exit code {result.returncode}"
                if self.input_type in {"gltf", "glb"} and "could not open referenced file" in reason:
                    reason = "Upload a self-contained glTF or GLB with embedded buffers."
                raise RuntimeError(f"Assimp conversion failed: {reason}")
            if output.is_symlink() or not output.is_file() or output.stat().st_size == 0:
                raise RuntimeError("Assimp produced no output.")
            if self.output_type == "gltf":
                _embed_gltf_buffer(output)
            shutil.move(output, target)
        return [str(target)]
