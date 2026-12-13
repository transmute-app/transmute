from api.routes.files import build_zip_entry_name


def _metadata(
    original_filename: str, extension: str = "png", storage_path: str = ""
) -> dict:
    return {
        "original_filename": original_filename,
        "extension": extension,
        "storage_path": storage_path or f"/data/outputs/abc.{extension}",
    }


def test_converted_file_replaces_uppercase_extension():
    assert build_zip_entry_name(_metadata("Photo.JPG"), True) == "Photo.png"


def test_converted_file_replaces_lowercase_extension():
    assert build_zip_entry_name(_metadata("Photo.jpg"), True) == "Photo.png"


def test_converted_file_replaces_concatenated_extension_case_insensitively():
    assert (
        build_zip_entry_name(_metadata("archive.TAR.GZ", extension="zip"), True)
        == "archive.zip"
    )


def test_converted_file_without_extension_keeps_original_name():
    assert (
        build_zip_entry_name(_metadata("README", extension="pdf"), True) == "README.pdf"
    )


def test_converted_file_falls_back_to_storage_path_extension():
    metadata = _metadata(
        "Photo.JPG", extension="", storage_path="/data/outputs/abc.webp"
    )
    assert build_zip_entry_name(metadata, True) == "Photo.webp"


def test_unconverted_file_keeps_original_extension():
    assert build_zip_entry_name(_metadata("Photo.JPG"), False) == "Photo.JPG"
