"""Safe ``tar.gz`` primitives shared by the profile and kanban transfer paths."""

from __future__ import annotations

import os
import posixpath
import shutil
import tarfile
import tempfile
import uuid
from contextlib import suppress
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Optional


# Expanded-data limits. Intentionally generous enough for profile workspaces and kanban
# attachment bundles, while putting a finite ceiling on gzip/tar bombs before any archive
# bytes reach the requested destination.
MAX_ARCHIVE_MEMBERS = 25_000
MAX_ARCHIVE_MEMBER_BYTES = 1024 * 1024 * 1024  # 1 GiB
MAX_ARCHIVE_TOTAL_BYTES = 5 * 1024 * 1024 * 1024  # 5 GiB
_COPY_CHUNK_BYTES = 1024 * 1024


def _fsync_parent(path: str) -> None:
    """Make a just-renamed file's directory entry durable, and that directory's own entry (best effort).

    The grandparent is synced too because an export may have just created the directory.
    Stdlib-only on purpose: this module loads on the ``python -S`` early-recovery path
    (profile override), where ``utils`` and its ruamel import are unavailable.
    """
    if os.name == "nt":
        return
    parent = os.path.dirname(os.path.abspath(path))
    for directory in (parent, os.path.dirname(parent)):
        with suppress(OSError):
            fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
            try:
                os.fsync(fd)
            finally:
                os.close(fd)


def normalize_archive_parts(member_name: str) -> list[str]:
    """Return safe path parts for an archive member, or raise ``ValueError``.

    Rejects absolute paths (POSIX and Windows, including drive letters), empty names, and any ``..``
    component. Backslashes are folded to ``/`` first so a Windows-authored archive can't smuggle a
    separator past the POSIX parse.
    """
    normalized_name = member_name.replace("\\", "/")
    posix_path = PurePosixPath(normalized_name)
    windows_path = PureWindowsPath(member_name)
    parts = [part for part in posix_path.parts if part not in {"", "."}]
    if (not normalized_name or posix_path.is_absolute() or windows_path.is_absolute()
            or windows_path.drive or not parts or ".." in parts):
        raise ValueError(f"Unsafe archive member path: {member_name}")
    return parts


def archive_parts_or_empty(member_name: str) -> tuple[str, ...]:
    """:func:`normalize_archive_parts` as a tuple, or ``()`` for a name it refuses (its caller reports those)."""
    try:
        return tuple(normalize_archive_parts(member_name))
    except ValueError:
        return ()


def _reject_drive_qualified_parts(parts: list[str], member_name: str) -> None:
    """Reject any path component carrying a Windows drive/root prefix (e.g. ``foo/D:evil.txt``),
    which resets a ``WindowsPath`` join outside the staging root."""
    if any(PureWindowsPath(part).drive or PureWindowsPath(part).root for part in parts):
        raise ValueError(f"Unsafe archive member path: {member_name}")


def make_targz(base: str, root_dir: str, base_dir: str, *, link_source: Optional[Path] = None) -> str:
    """Create ``<base>.tar.gz`` of ``root_dir/base_dir`` in GNU tar format.

    Writes to a sibling temp file and renames onto the archive path only after it is fully written
    and fsynced, so a crash after the rename cannot leave a zero-tailed archive in its place.
    ``root_dir/base_dir`` may be a symlink-preserving copy of ``link_source``: an absolute link into
    ``link_source`` (installers link ``lsp/bin/<server>`` that way) is then archived as the matching
    relative link, since :func:`safe_extract_targz` refuses absolute links.
    """
    archive_path = f"{base}.tar.gz"
    dest_dir = os.path.dirname(archive_path) or "."
    source = os.path.realpath(link_source) if link_source is not None else None

    def _relative_links(info: tarfile.TarInfo) -> tarfile.TarInfo:
        if source is not None and info.issym() and os.path.isabs(info.linkname):
            real = os.path.realpath(info.linkname)
            if real == source or real.startswith(source + os.sep):
                inside = posixpath.join(base_dir, *Path(os.path.relpath(real, source)).parts)
                info.linkname = posixpath.relpath(inside, posixpath.dirname(info.name))
        return info

    fd, tmp_path = tempfile.mkstemp(dir=dest_dir, prefix=".archive_", suffix=".tar.gz.tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            with tarfile.open(fileobj=f, mode="w:gz", format=tarfile.GNU_FORMAT) as tf:
                tf.add(str(Path(root_dir) / base_dir), arcname=base_dir, filter=_relative_links)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, archive_path)
        _fsync_parent(archive_path)
    except BaseException:
        with suppress(OSError):
            os.unlink(tmp_path)
        raise
    return archive_path


def _create_archive_symlinks(links: list[tuple[tarfile.TarInfo, Path, Path]]) -> None:
    """Create the archive's symlinks after every file is written, then refuse any that escapes.

    Each entry is ``(member, path, root)``, ``root`` being the member's top-level directory. Links
    come last so no file or directory is ever written through one. Containment is judged on the
    real resolved path once all links exist, because a target such as ``y/../..`` only escapes
    through another link (``y``), and that link may come later in the archive. That final check
    runs with ``root`` moved to a random name: the caller publishes it under another name, so a
    link that leaves ``root`` and walks back in by its archive name (``../<root>/x``) would then
    point at another profile.
    """
    def _inside(root: Path, path: Path) -> bool:
        real_root, resolved = os.path.realpath(root), os.path.realpath(path)
        return resolved == real_root or resolved.startswith(real_root + os.sep)

    made: dict[Path, bool] = {}
    for member, target, root in links:
        # Every parent must be a real directory, so no link is created through another link
        # (in either archive order: a later link over an implied parent collides below).
        parents = target.relative_to(root).parents
        if PurePosixPath(member.linkname.replace("\\", "/")).is_absolute() \
                or PureWindowsPath(member.linkname).drive \
                or any((root / parent).is_symlink() for parent in parents):
            raise ValueError(f"Archive symlink escapes the destination: {member.name}")
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() or target.is_symlink():  # must not replace a member already extracted
            raise ValueError(f"Archive symlink collides with another member: {member.name}")
        made[target] = _symlink(member, target)
    # Windows fixes a link's file/dir type at creation, and a link through another link created
    # later saw no directory yet: recreate mismatched ones until every type matches its target.
    for _ in links:
        wrong = [(m, t) for m, t, _r in links if made[t] != os.path.isdir(t)]
        if not wrong:
            break
        for member, target in wrong:
            target.unlink()
            made[target] = _symlink(member, target)
    for root in {root for _m, _t, root in links}:
        moved = root.with_name(f".{uuid.uuid4().hex}")
        root.rename(moved)
        try:
            for member, target, _r in [entry for entry in links if entry[2] == root]:
                if not _inside(moved, moved / target.relative_to(root)):
                    raise ValueError(f"Archive symlink escapes the destination: {member.name}")
        finally:
            moved.rename(root)


def _symlink(member: tarfile.TarInfo, target: Path) -> bool:
    """Create ``target`` -> ``member.linkname`` (either separator style); return the dir flag used."""
    link_text = member.linkname.replace("\\", "/").replace("/", os.sep)
    is_dir = os.path.isdir(target.parent / link_text)
    try:
        os.symlink(link_text, target, target_is_directory=is_dir)
    except OSError as exc:  # Windows without the symlink privilege (Developer Mode off)
        raise ValueError(f"Cannot create the archive symlink {member.name} on this system: {exc}") from exc
    return is_dir


def _validated_members(tf: tarfile.TarFile) -> list[tuple[tarfile.TarInfo, list[str]]]:
    """Read and validate every header without writing archive contents."""
    validated: list[tuple[tarfile.TarInfo, list[str]]] = []
    total_bytes = 0

    for count, member in enumerate(tf, start=1):
        if count > MAX_ARCHIVE_MEMBERS:
            raise ValueError(f"Archive has too many members (limit: {MAX_ARCHIVE_MEMBERS})")

        parts = normalize_archive_parts(member.name)
        if not (member.isdir() or member.isfile() or member.issym()):
            raise ValueError(f"Unsupported archive member type: {member.name}")

        if member.isfile():
            size = int(member.size)
            if size < 0:
                raise ValueError(f"Invalid archive member size: {member.name}")
            if size > MAX_ARCHIVE_MEMBER_BYTES:
                raise ValueError(
                    "Archive member exceeds expanded size limit "
                    f"({MAX_ARCHIVE_MEMBER_BYTES} bytes): {member.name}"
                )
            total_bytes += size
            if total_bytes > MAX_ARCHIVE_TOTAL_BYTES:
                raise ValueError(
                    f"Archive exceeds total expanded size limit ({MAX_ARCHIVE_TOTAL_BYTES} bytes)"
                )

        validated.append((member, parts))

    return validated


def _copy_bounded_member(extracted, target: Path, member: tarfile.TarInfo, total_written: list[int]) -> None:
    """Copy one regular member while re-enforcing expanded byte limits."""
    member_written = 0
    with extracted, open(target, "wb") as dst:
        while True:
            chunk = extracted.read(_COPY_CHUNK_BYTES)
            if not chunk:
                break
            member_written += len(chunk)
            total_written[0] += len(chunk)
            if member_written > MAX_ARCHIVE_MEMBER_BYTES:
                raise ValueError(
                    f"Archive member exceeds expanded size limit during extraction: {member.name}"
                )
            if total_written[0] > MAX_ARCHIVE_TOTAL_BYTES:
                raise ValueError("Archive exceeds total expanded size limit during extraction")
            dst.write(chunk)
    if member_written != member.size:
        raise ValueError(f"Archive member size changed during extraction: {member.name}")


def safe_extract_targz(archive: Path, destination: Path, *, allow_symlinks: bool = False) -> None:
    """Extract ``archive`` into ``destination`` without path escapes or a partial tree.

    Everything lands in a private staging directory first: a malformed archive leaves the
    destination exactly as it was (the fork's guarantee) while the caller may still pass a
    fresh empty directory, which is replaced atomically.
    """
    parent = destination.parent if destination.parent.exists() else destination
    staging = Path(tempfile.mkdtemp(prefix=".archive-extract-", dir=parent))
    try:
        _extract_into(archive, staging, allow_symlinks=allow_symlinks)
        if not destination.exists():
            staging.replace(destination)
        elif destination.is_dir() and not any(destination.iterdir()):
            destination.rmdir()
            staging.replace(destination)
        else:
            shutil.copytree(staging, destination, dirs_exist_ok=True)
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def _extract_into(archive: Path, destination: Path, *, allow_symlinks: bool = False) -> None:
    """Extract ``archive`` into ``destination`` without path escapes.

    Directories and regular files are extracted as-is. With ``allow_symlinks`` a symlink is
    recreated when it resolves inside its top-level archive directory (see
    :func:`_create_archive_symlinks`); otherwise it raises, as hardlinks and device nodes always
    do, so a tampered archive fails the import instead of landing a partial tree. ``destination``
    must be a fresh staging directory the caller discards on error.
    """
    links: list[tuple[tarfile.TarInfo, Path, Path]] = []
    with tarfile.open(archive, "r:gz") as tf:
        validated = _validated_members(tf)
        total_written = [0]
        for member, parts in validated:
            if os.name == "nt":
                _reject_drive_qualified_parts(parts, member.name)
            target = destination.joinpath(*parts)
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            if member.issym() and allow_symlinks:
                links.append((member, target, destination / parts[0]))
                continue
            if not member.isfile():
                raise ValueError(f"Unsupported archive member type: {member.name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            extracted = tf.extractfile(member)
            if extracted is None:
                raise ValueError(f"Cannot read archive member: {member.name}")
            _copy_bounded_member(extracted, target, member, total_written)
            with suppress(OSError):
                os.chmod(target, member.mode & 0o777)
    _create_archive_symlinks(links)


def archive_root_dirs(archive: Path) -> set[str]:
    """Return the archive's top-level directory names.

    Transfer archives carry exactly one root directory, which names the thing being imported.
    Inspecting before extraction lets the caller resolve the target name (and refuse a malformed
    archive) without first mutating a live tree.
    """
    roots: set[str] = set()
    with tarfile.open(archive, "r:gz") as tf:
        for count, member in enumerate(tf, start=1):
            if count > MAX_ARCHIVE_MEMBERS:
                raise ValueError(f"Archive has too many members (limit: {MAX_ARCHIVE_MEMBERS})")
            parts = normalize_archive_parts(member.name)
            if len(parts) > 1 or member.isdir():
                roots.add(parts[0])
    return roots


def copy_regular_files(src: Path, dst: Path) -> int:
    """Copy the regular files under ``src`` into ``dst``, skipping symlinks; return the count.

    Used on the *export* side so a symlink planted in an attachments or logs tree can't pull an
    arbitrary file into the archive. A missing ``src`` copies nothing.
    """
    if not src.is_dir():
        return 0
    copied = 0
    for entry in sorted(src.rglob("*")):
        if entry.is_symlink() or not entry.is_file():
            continue
        target = dst / entry.relative_to(src)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(entry, target)
        copied += 1
    return copied


def write_staged_archive_file(staged: Path, rel: str, content: str) -> Path:
    """Write ``rel`` as a regular file inside a staged export tree without following symlinks.

    ``shutil.copytree(..., symlinks=True)`` preserves links from the live profile, so writing an
    overlay directly through ``target.write_text`` would follow a symlink at ``rel`` into the live
    filesystem and archive a link instead of the overlay. Unlink a symlink leaf and refuse any
    symlinked parent component instead.
    """
    parts = normalize_archive_parts(rel)
    _reject_drive_qualified_parts(parts, rel)
    cur = staged
    for part in parts[:-1]:
        cur = cur / part
        if cur.is_symlink():
            raise ValueError(f"Refusing to write through symlinked parent directory: {rel!r}")
        if cur.exists() and not cur.is_dir():
            raise ValueError(f"Parent path is not a directory: {rel!r}")
        cur.mkdir(exist_ok=True)
    target = cur / parts[-1]
    if target.is_symlink():
        target.unlink()
    elif target.is_dir():
        raise ValueError(f"Target path is a directory: {rel!r}")
    target.write_text(content, encoding="utf-8")
    return target
