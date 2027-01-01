"""Tests for the streaming JSON array reader."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from mosdata_health.jsonstream import iter_json_array


def write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


class TestValidArrays:
    def test_reads_rows(self, tmp_path: Path) -> None:
        path = write(tmp_path / "a.json", json.dumps([{"a": 1}, {"b": "Митино"}]))
        assert list(iter_json_array(path)) == [{"a": 1}, {"b": "Митино"}]

    def test_empty_array(self, tmp_path: Path) -> None:
        path = write(tmp_path / "a.json", "[]")
        assert list(iter_json_array(path)) == []

    def test_nested_values_and_whitespace(self, tmp_path: Path) -> None:
        text = ' [ {"Cells": {"a": [1, 2], "b": {"c": "]"}}}, 42 ]\n'
        path = write(tmp_path / "a.json", text)
        assert list(iter_json_array(path)) == [{"Cells": {"a": [1, 2], "b": {"c": "]"}}}, 42]

    def test_bom_is_skipped(self, tmp_path: Path) -> None:
        path = write(tmp_path / "a.json", "\ufeff[1, 2]")
        assert list(iter_json_array(path)) == [1, 2]

    def test_small_chunks_give_same_result(self, tmp_path: Path) -> None:
        rows = [{"i": i, "name": f"станция {i}"} for i in range(20)]
        path = write(tmp_path / "a.json", json.dumps(rows, ensure_ascii=False))
        assert list(iter_json_array(path, chunk_size=7)) == rows

    def test_one_byte_chunks_give_same_result(self, tmp_path: Path) -> None:
        rows = [{"i": i} for i in range(5)]
        path = write(tmp_path / "a.json", json.dumps(rows))
        assert list(iter_json_array(path, chunk_size=1)) == rows


class TestErrors:
    def test_not_an_array(self, tmp_path: Path) -> None:
        path = write(tmp_path / "a.json", '{"a": 1}')
        with pytest.raises(json.JSONDecodeError):
            list(iter_json_array(path))

    def test_truncated_array(self, tmp_path: Path) -> None:
        path = write(tmp_path / "a.json", '[{"a": 1},')
        with pytest.raises(json.JSONDecodeError):
            list(iter_json_array(path))

    def test_missing_comma(self, tmp_path: Path) -> None:
        path = write(tmp_path / "a.json", "[1 2]")
        with pytest.raises(json.JSONDecodeError):
            list(iter_json_array(path))

    def test_invalid_element(self, tmp_path: Path) -> None:
        path = write(tmp_path / "a.json", "[{oops}]")
        with pytest.raises(json.JSONDecodeError):
            list(iter_json_array(path))

    def test_empty_file(self, tmp_path: Path) -> None:
        path = write(tmp_path / "a.json", "")
        with pytest.raises(json.JSONDecodeError):
            list(iter_json_array(path))

    def test_open_array_without_elements(self, tmp_path: Path) -> None:
        path = write(tmp_path / "a.json", "[")
        with pytest.raises(json.JSONDecodeError):
            list(iter_json_array(path))

    def test_truncated_after_element_with_tiny_chunks(self, tmp_path: Path) -> None:
        # The array ends right after an element: the reader must notice the
        # end of file after compacting the buffer.
        path = write(tmp_path / "a.json", "[1,2,3")
        with pytest.raises(json.JSONDecodeError):
            list(iter_json_array(path, chunk_size=1))
