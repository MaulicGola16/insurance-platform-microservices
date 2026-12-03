from pathlib import PurePosixPath


def storage_key(stored: str, local_root: str) -> str:
    """Object key for a document row. Rows written before the object store hold an absolute path."""
    path = PurePosixPath(stored)
    if path.is_absolute():
        return str(path.relative_to(PurePosixPath(local_root)))  # ValueError if outside the root
    return stored
