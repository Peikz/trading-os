"""Results kept in memory until the files they were made from change (29 Dec 2026). The dashboard
asked for the same lists several times per page and rebuilt them each time. A key holds the file
versions (`version`), so a new or rewritten file is read at once; the oldest results are dropped.
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from collections.abc import Callable, Hashable, Iterable
from pathlib import Path
from typing import Any


def version(path: Path | str | None) -> tuple[int, int]:
    """A file's (write time, size); (0, 0) when it is not there. Not for a folder: Windows can be
    late with a folder's write time, so compare the names in it."""
    try:
        s = Path(path).stat() if path is not None else None
    except OSError:
        s = None
    return (s.st_mtime_ns, s.st_size) if s else (0, 0)


def versions(paths: Iterable[Path | str]) -> tuple:
    return tuple((str(p), *version(p)) for p in paths)


class Memo:
    """The last `keep` results by key. Two requests for the same thing at once: one makes it, the
    other waits for it. The result is shared, so callers must not change it."""

    def __init__(self, keep: int = 8) -> None:
        self.keep = keep
        self.lock = threading.Lock()
        self.found: OrderedDict[Hashable, Any] = OrderedDict()
        self.making: dict[Hashable, threading.Lock] = {}

    def get(self, key: Hashable, make: Callable[[], Any]) -> Any:
        with self.lock:
            if key in self.found:
                self.found.move_to_end(key)
                return self.found[key]
            one = self.making.setdefault(key, threading.Lock())
        with one:
            with self.lock:
                if key in self.found:
                    return self.found[key]
            try:
                out = make()
                with self.lock:
                    self.found[key] = out
                    while len(self.found) > self.keep:
                        self.found.popitem(last=False)
                return out
            finally:
                with self.lock:
                    self.making.pop(key, None)
