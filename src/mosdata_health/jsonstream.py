"""Streaming reader for a top-level JSON array of rows.

Large releases are never loaded into memory as a whole: rules iterate rows one
by one with ``json.JSONDecoder.raw_decode`` over a sliding buffer that grows
only as far as the next element requires.
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import TextIO

DEFAULT_CHUNK_SIZE = 1 << 20  # 1 MiB


class _Buffer:
    """Sliding text buffer over a file handle."""

    def __init__(self, handle: TextIO, chunk_size: int) -> None:
        self._handle = handle
        self._chunk_size = chunk_size
        self.text = ""
        self.pos = 0
        self.eof = False

    def fill(self) -> None:
        """Append the next chunk, marking EOF when the file is exhausted."""
        more = self._handle.read(self._chunk_size)
        if more:
            self.text += more
        else:
            self.eof = True

    def compact(self) -> None:
        """Drop the consumed prefix so memory stays bounded by one chunk."""
        if self.pos >= self._chunk_size:
            self.text = self.text[self.pos :]
            self.pos = 0

    def skip_whitespace(self) -> None:
        """Advance to the next non-whitespace character, reading more if needed."""
        while True:
            while self.pos < len(self.text) and self.text[self.pos].isspace():
                self.pos += 1
            if self.pos < len(self.text) or self.eof:
                return
            self.fill()


def iter_json_array(path: Path, *, chunk_size: int = DEFAULT_CHUNK_SIZE) -> Iterator[object]:
    """Yield elements of the top-level JSON array stored in ``path``.

    Raises:
        json.JSONDecodeError: If the file is not a valid JSON array.
    """
    decoder = json.JSONDecoder()
    with path.open("r", encoding="utf-8-sig") as handle:
        buffer = _Buffer(handle, chunk_size)
        buffer.fill()
        buffer.skip_whitespace()
        if buffer.pos >= len(buffer.text) or buffer.text[buffer.pos] != "[":
            raise json.JSONDecodeError("Expected '['", buffer.text, buffer.pos)
        buffer.pos += 1
        buffer.skip_whitespace()
        if buffer.pos >= len(buffer.text):
            raise json.JSONDecodeError("Unexpected end of JSON array", buffer.text, buffer.pos)
        if buffer.text[buffer.pos] == "]":
            return

        while True:
            buffer.skip_whitespace()
            while True:
                try:
                    value, end = decoder.raw_decode(buffer.text, buffer.pos)
                except json.JSONDecodeError:
                    if buffer.eof:
                        raise
                    buffer.fill()
                    continue
                break
            yield value
            buffer.pos = end
            buffer.compact()
            buffer.skip_whitespace()
            if buffer.pos >= len(buffer.text):
                raise json.JSONDecodeError("Unexpected end of JSON array", buffer.text, buffer.pos)
            separator = buffer.text[buffer.pos]
            if separator == "]":
                return
            if separator != ",":
                raise json.JSONDecodeError("Expected ',' or ']'", buffer.text, buffer.pos)
            buffer.pos += 1
