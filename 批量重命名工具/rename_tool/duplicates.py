"""查重：只读取文件内容做比对，绝不删除任何文件。"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .rules import collect_files

Progress = Callable[[int, int, str], None]


@dataclass
class DuplicateGroup:
    size: int
    digest: str
    paths: list[Path] = field(default_factory=list)

    @property
    def wasted(self) -> int:
        return self.size * (len(self.paths) - 1)


@dataclass
class DuplicateReport:
    folder: Path
    groups: list[DuplicateGroup] = field(default_factory=list)
    scanned: int = 0
    hidden_skipped: int = 0
    cancelled: bool = False

    @property
    def extra_files(self) -> int:
        return sum(len(group.paths) - 1 for group in self.groups)

    @property
    def wasted(self) -> int:
        return sum(group.wasted for group in self.groups)


def file_digest(path: Path, chunk: int = 256 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            block = handle.read(chunk)
            if not block:
                break
            digest.update(block)
    return digest.hexdigest()


def find_duplicates(folder: Path, report: Progress | None = None, cancel=None) -> DuplicateReport:
    folder = Path(folder)
    result = DuplicateReport(folder=folder)
    if not folder.is_dir():
        return result

    files, _reserved, hidden = collect_files(folder)
    result.hidden_skipped = hidden
    result.scanned = len(files)

    by_size: dict[int, list] = {}
    for info in files:
        if info.size <= 0:
            continue
        by_size.setdefault(info.size, []).append(info)

    candidates = [group for group in by_size.values() if len(group) > 1]
    total = sum(len(group) for group in candidates)
    checked = 0

    for same_size in candidates:
        buckets: dict[str, DuplicateGroup] = {}
        for info in same_size:
            if cancel is not None and cancel.is_set():
                result.cancelled = True
                return result
            try:
                digest = file_digest(info.path)
            except OSError:
                checked += 1
                continue
            group = buckets.get(digest)
            if group is None:
                group = DuplicateGroup(size=info.size, digest=digest, paths=[info.path])
                buckets[digest] = group
            else:
                group.paths.append(info.path)
            checked += 1
            if report is not None:
                report(checked, max(total, 1), "正在比对文件内容…")

        for group in buckets.values():
            if len(group.paths) > 1:
                try:
                    group.paths.sort(key=lambda p: p.stat().st_mtime)
                except OSError:
                    pass
                result.groups.append(group)

    result.groups.sort(key=lambda group: group.wasted, reverse=True)
    return result
