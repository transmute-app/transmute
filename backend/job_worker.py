"""Child entry point for one conversion or compression. No queue or API startup."""
import json
import os
from pathlib import Path
import sys


def prepare(work: Path, staging: Path) -> dict:
    os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")
    from core import get_settings

    # These settings are private to this process, including scratch space used
    # internally by compressors. The parent cleans both directories on exit.
    settings = get_settings()
    settings.tmp_dir = work
    settings.output_dir = staging
    request = json.loads((work / "request.json").read_text())
    if request["kind"] == "conversion":
        import converters
        from services.conversion_service import prepare_conversion

        return prepare_conversion(
            converter_type=getattr(converters, request["handler"]), **request["params"]
        )
    if request["kind"] == "compression":
        import compressors
        from services.compression_service import prepare_compression

        return prepare_compression(
            compressor_type=getattr(compressors, request["handler"]), **request["params"]
        )
    raise ValueError("Unknown job type")


if __name__ == "__main__":
    work, staging = map(Path, sys.argv[1:])
    try:
        result = {"metadata": prepare(work, staging)}
    except Exception as exc:
        result = {"error": str(exc) or type(exc).__name__}
    (work / "result.json").write_text(json.dumps(result))
