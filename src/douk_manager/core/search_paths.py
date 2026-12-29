"""Read-only identities for cached search targets; never create or open them."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import stat


class UnsafeSearchPath(ValueError):
    """A target escaped its configured source or changed identity."""


@dataclass(frozen=True, slots=True)
class DirectoryIdentity:
    configured: Path
    boundary: Path
    resolved: Path
    resolved_boundary: Path
    device: int
    inode: int

    @classmethod
    def capture(cls, directory: Path, boundary: Path) -> DirectoryIdentity:
        # Only the exact same Path object denotes a self-boundary. Do not
        # infer this from case-insensitive path equality or reuse across reads.
        self_bound = directory is boundary
        configured = directory.absolute()
        boundary = configured if self_bound else boundary.absolute()
        resolved = configured.resolve(strict=True)
        resolved_boundary = resolved if self_bound else boundary.resolve(strict=True)
        if not resolved.is_relative_to(resolved_boundary):
            raise UnsafeSearchPath("来源目录越出受控根目录")
        metadata = resolved.stat()
        if not stat.S_ISDIR(metadata.st_mode):
            raise UnsafeSearchPath("来源不是目录")
        return cls(configured, boundary, resolved, resolved_boundary,
                   metadata.st_dev, metadata.st_ino)

    def is_current(self, directory: Path, boundary: Path) -> bool:
        """Revalidate at activation, not while filtering each keystroke."""
        if directory.absolute() != self.configured or boundary.absolute() != self.boundary:
            return False
        try:
            return self == type(self).capture(directory, boundary)
        except (OSError, ValueError, RuntimeError):
            return False


@dataclass(frozen=True, slots=True)
class FileIdentity:
    directory: DirectoryIdentity
    name: str
    resolved: Path
    device: int
    inode: int

    @classmethod
    def capture(cls, directory: DirectoryIdentity, path: Path) -> FileIdentity:
        if path.absolute().parent != directory.configured:
            raise UnsafeSearchPath("文件必须直接位于对应来源目录")
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(directory.resolved):
            raise UnsafeSearchPath("文件越出对应来源目录")
        metadata = resolved.stat()
        if not stat.S_ISREG(metadata.st_mode):
            raise UnsafeSearchPath("目标不是普通文件")
        return cls(directory, path.name, resolved, metadata.st_dev, metadata.st_ino)

    @property
    def path(self) -> Path:
        return self.directory.configured / self.name

    @property
    def key(self) -> str:
        return str(self.resolved).casefold()

    def is_current(self, directory: Path, boundary: Path) -> bool:
        if not self.directory.is_current(directory, boundary):
            return False
        try:
            return self == type(self).capture(self.directory, self.path)
        except (OSError, ValueError, RuntimeError):
            return False


__all__ = ["DirectoryIdentity", "FileIdentity", "UnsafeSearchPath"]
