"""Tests for download filenames built by build_zip_entry_name."""
import pytest

from api.routes.files import build_zip_entry_name


@pytest.mark.parametrize(
    ("original_filename", "expected"),
    [
        ("Photo.jpg", "Photo.png"),
        ("Photo.JPG", "Photo.png"),
        ("Photo.Jpg", "Photo.png"),
        ("archive.TAR.GZ", "archive.png"),
    ],
)
def test_converted_name_replaces_extension_regardless_of_case(original_filename, expected):
    metadata = {"original_filename": original_filename, "extension": "png"}
    assert build_zip_entry_name(metadata, is_converted_file=True) == expected


def test_original_file_keeps_its_name():
    metadata = {"original_filename": "Photo.JPG", "extension": "jpg"}
    assert build_zip_entry_name(metadata, is_converted_file=False) == "Photo.JPG"
