from __future__ import annotations

import json
import math
import os
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any, Dict, Optional


def _reject_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON number: {value}")


def _finite_float(value: str) -> float:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("JSON number is out of range")
    return number


def _unique_object(pairs: list[tuple[str, Any]]) -> Dict[str, Any]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate field name in a JSON object")
        result[key] = value
    return result


def load_json(path: Path) -> Optional[Dict[str, Any]]:
    """Return None only for a missing file; never hide corrupt configuration."""
    try:
        content = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return None
    except UnicodeError as exc:
        raise ValueError(f"{path.name}: expected UTF-8 text") from exc
    try:
        data = json.loads(content, parse_constant=_reject_constant, parse_float=_finite_float,
                          object_pairs_hook=_unique_object)
    except ValueError as exc:
        raise ValueError(f"{path.name}: invalid JSON ({exc})") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{path.name}: expected a JSON object")
    return data


def _stage_bytes(path: Path, content: bytes) -> Path:
    """Prepare a fully flushed sibling file without changing the destination."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_path = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        try:
            with os.fdopen(fd, "wb", closefd=False) as stream:
                stream.write(content)
                stream.flush()
                os.fsync(stream.fileno())
        finally:
            os.close(fd)
    except BaseException:
        with suppress(OSError):
            os.unlink(temporary_path)
        raise
    return Path(temporary_path)


def _serialize_json(data: Dict[str, Any]) -> bytes:
    if not isinstance(data, dict):
        raise ValueError("Expected a JSON object")
    serialized = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    return serialized.encode("utf-8")


def _atomic_write_bytes(path: Path, content: bytes) -> None:
    temporary_path = _stage_bytes(path, content)
    try:
        os.replace(temporary_path, path)
    finally:
        with suppress(OSError):
            temporary_path.unlink()


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> None:
    """Replace the destination only after its complete new contents are flushed."""
    _atomic_write_bytes(path, text.encode(encoding))


def atomic_write_json(path: Path, data: Dict[str, Any]) -> None:
    _atomic_write_bytes(path, _serialize_json(data))


def atomic_write_json_pair(
    first_path: Path, first_data: Dict[str, Any], second_path: Path, second_data: Dict[str, Any]
) -> None:
    """Save two documents, rolling back the first if replacing the second fails.

    Each replacement is atomic. This is not a transaction across process crashes;
    callers must serialize concurrent saves and publish memory state after return.
    """
    if first_path.resolve() == second_path.resolve():
        raise ValueError("Saving requires two different files")
    first_content, second_content = _serialize_json(first_data), _serialize_json(second_data)
    try:
        previous_first = first_path.read_bytes()
    except FileNotFoundError:
        previous_first = None

    temporary_files: list[Path] = []
    backup: Path | None = None
    try:
        first_temporary = _stage_bytes(first_path, first_content)
        temporary_files.append(first_temporary)
        second_temporary = _stage_bytes(second_path, second_content)
        temporary_files.append(second_temporary)
        if previous_first is not None:
            backup = _stage_bytes(first_path, previous_first)
            temporary_files.append(backup)
        os.replace(first_temporary, first_path)
        try:
            os.replace(second_temporary, second_path)
        except BaseException:
            try:
                if backup is not None:
                    os.replace(backup, first_path)
                else:
                    first_path.unlink()
            except OSError as exc:
                if backup is not None:
                    temporary_files.remove(backup)
                location = f"; backup saved beside it as {backup.name}" if backup is not None else ""
                raise OSError(f"Could not restore {first_path.name}{location}") from exc
            raise
    finally:
        for temporary_path in temporary_files:
            with suppress(OSError):
                temporary_path.unlink()
