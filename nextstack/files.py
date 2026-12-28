"""Files of a team on the disk. The name of a file is the SHA-256 of its content."""

import hashlib
import os
from pathlib import Path


def verify_file(path, name, expected_size):
    checksum = hashlib.sha256()
    size = 0
    if not path.is_file() or path.is_symlink():
        raise ValueError(f"Missing or invalid library file: {name}")
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            size += len(block)
            if size > expected_size:
                raise ValueError(f"File size mismatch: {name}")
            checksum.update(block)
    if size != expected_size or checksum.hexdigest() != Path(name).stem:
        raise ValueError(f"File checksum or size mismatch: {name}")


def publish_files(files, stage, destination):
    # Immutable content addresses make retries safe even after interrupted publication.
    destination.mkdir(mode=0o700, exist_ok=True)
    if destination.is_symlink():
        raise ValueError("Workspace file directory must not be a symlink")
    for name, size in files.items():
        try:
            os.link(stage / name, destination / name)
        except FileExistsError:
            verify_file(destination / name, name, size)
    for folder in (destination, destination.parent):
        fd = os.open(folder, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
