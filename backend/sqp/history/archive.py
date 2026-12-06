"""Safe ZIP expansion for historical uploads (05 threat model: archives are hostile until proven not).

Nothing is ever written to the filesystem: entries are read into memory, bounded, and become documents
in the content-addressed store. Entry names are kept only as labels, so path traversal has nothing to
traverse, but such names are still reported. Every entry is accounted for: expanded, skipped (with a
reason) or the whole archive is rejected.
"""

from __future__ import annotations

import io
import zipfile
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ArchiveLimits:
    max_entries: int = 1000
    max_entry_bytes: int = 20 * 1024 * 1024
    max_total_bytes: int = 200 * 1024 * 1024
    max_ratio: int = 200  # uncompressed / compressed, per entry


@dataclass
class Entry:
    name: str
    data: bytes


@dataclass
class Expansion:
    entries: list[Entry] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)  # {"name", "reason"}
    rejected: str | None = None  # the whole archive was refused


def _unsafe_name(name: str) -> bool:
    n = name.replace("\\", "/")
    return n.startswith("/") or ".." in n.split("/") or (len(n) > 1 and n[1] == ":")


def expand(data: bytes, limits: ArchiveLimits | None = None) -> Expansion:
    lim = limits or ArchiveLimits()
    out = Expansion()
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
        infos = zf.infolist()
    except (zipfile.BadZipFile, ValueError, OSError) as exc:
        out.rejected = f"not_a_readable_archive: {type(exc).__name__}"
        return out
    if len(infos) > lim.max_entries:
        out.rejected = f"too_many_entries: {len(infos)} > {lim.max_entries}"
        return out
    declared = sum(i.file_size for i in infos if not i.is_dir())
    if declared > lim.max_total_bytes:
        out.rejected = f"too_large_uncompressed: {declared} bytes declared"
        return out
    total = 0
    for info in infos:
        name = info.filename
        if info.is_dir():
            continue  # a directory record carries no content; not a file to account for
        base = name.replace("\\", "/").rsplit("/", 1)[-1]
        if name.startswith("__MACOSX/") or base.startswith("._") or base in (".DS_Store", "Thumbs.db"):
            out.skipped.append({"name": name, "reason": "system_metadata_file"})
            continue
        if _unsafe_name(name):
            out.skipped.append({"name": name, "reason": "unsafe_path"})
            continue
        if info.flag_bits & 0x1:
            out.skipped.append({"name": name, "reason": "encrypted_entry"})
            continue
        if info.file_size > lim.max_entry_bytes:
            out.skipped.append({"name": name, "reason": "entry_too_large"})
            continue
        if info.compress_size and info.file_size / info.compress_size > lim.max_ratio:
            out.skipped.append({"name": name, "reason": "suspicious_compression_ratio"})
            continue
        try:
            # Read at most one byte past the limit: a lying header can't make us inflate more.
            with zf.open(info) as fh:
                content = fh.read(lim.max_entry_bytes + 1)
        except (zipfile.BadZipFile, NotImplementedError, RuntimeError, OSError, EOFError) as exc:
            out.skipped.append({"name": name, "reason": f"unreadable_entry: {type(exc).__name__}"})
            continue
        if len(content) > lim.max_entry_bytes:
            out.skipped.append({"name": name, "reason": "entry_too_large"})
            continue
        total += len(content)
        if total > lim.max_total_bytes:
            out.entries.clear()
            out.rejected = "too_large_uncompressed: actual content exceeds the limit"
            return out
        out.entries.append(Entry(name, content))
    return out
