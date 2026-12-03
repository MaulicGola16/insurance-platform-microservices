import pytest

from app.api.claims import detect_content_type
from app.services.storage_keys import storage_key


def test_storage_key_passes_object_keys_through() -> None:
    assert storage_key("claims/c1/d1.pdf", "/data/claim-documents") == "claims/c1/d1.pdf"


def test_storage_key_maps_legacy_absolute_paths_under_root() -> None:
    assert storage_key("/data/claim-documents/claims/c1/d1.pdf", "/data/claim-documents") == "claims/c1/d1.pdf"


def test_storage_key_rejects_paths_outside_root() -> None:
    with pytest.raises(ValueError):
        storage_key("/etc/passwd", "/data/claim-documents")


@pytest.mark.parametrize(
    ("data", "expected"),
    [(b"%PDF-1.7", "application/pdf"), (b"\xff\xd8\xff\xe0", "image/jpeg"), (b"\x89PNG\r\n\x1a\n", "image/png"), (b"GIF8", None)],
)
def test_detect_content_type(data: bytes, expected: str | None) -> None:
    assert detect_content_type(data) == expected
