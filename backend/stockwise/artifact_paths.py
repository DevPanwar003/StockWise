"""Validate server-managed workspace artifact paths and file types."""
import os
from pathlib import Path
from stat import S_ISREG
from uuid import UUID


def uuid_path(directory: Path, identifier, suffix: str = "") -> Path:
    value = str(identifier)
    try:
        canonical = str(UUID(value))
    except (ValueError, TypeError):
        raise FileNotFoundError("Workspace artifact identifier is invalid.") from None
    if canonical != value:
        raise FileNotFoundError("Workspace artifact identifier is invalid.")
    return directory / (value + suffix)


def checked_directory(path: Path):
    if path.absolute() != path.resolve() or not path.is_dir():
        raise OSError("Workspace artifact directory is unavailable or linked.")
    return path


def checked_stat(path: Path):
    checked_directory(path.parent)
    info = path.lstat()
    if not S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise FileNotFoundError("Workspace artifact is unavailable.")
    return info


def open_artifact(path: Path, mode="r", **kwargs):
    checked = checked_stat(path)

    def opener(name, flags):
        fd = os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))
        opened = os.fstat(fd)
        if not S_ISREG(opened.st_mode) or opened.st_nlink != 1 or (
            (checked.st_dev, checked.st_ino) != (opened.st_dev, opened.st_ino)
        ):
            os.close(fd)
            raise FileNotFoundError("Workspace artifact is unavailable.")
        return fd

    return open(path, mode, opener=opener, **kwargs)
