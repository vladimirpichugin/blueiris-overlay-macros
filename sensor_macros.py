"""Render local or HTTP sensor snapshots into Blue Iris text file macros."""

import argparse
import json
import math
import os
import re
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.client import HTTPException
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from jsonio import atomic_write_text as atomic_write

MAX_BYTES = 1_048_576
SOURCE_OPTIONS = {"source", "max_age_seconds", "timestamp_field", "bearer_env"}
FIELD = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+)*")
TOKEN = re.compile(r"\{(" + FIELD.pattern + r")\}")
RESERVED = re.compile(r"(?i)(?:con|prn|aux|nul|com\d|lpt\d)\.txt")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_object(stream) -> dict:
    data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("JSON too large")
    result = json.loads(data.decode("utf-8-sig"))
    if not isinstance(result, dict):
        raise ValueError("Expected a JSON object")
    return result


def validate_source(config: dict) -> None:
    source = config.get("source")
    age = config.get("max_age_seconds", 300)
    if not isinstance(source, str) or not source or source != source.strip():
        raise ValueError("Expected a source")
    if type(age) is not int or not 1 <= age <= 31_536_000:
        raise ValueError("Invalid max_age_seconds")
    if "timestamp_field" in config and (
        not isinstance(config["timestamp_field"], str)
        or not FIELD.fullmatch(config["timestamp_field"])
    ):
        raise ValueError("Invalid timestamp_field")
    if "://" in source:
        url = urlsplit(source)
        if url.scheme not in {"https", "http"} or not url.hostname or url.username is not None:
            raise ValueError("Invalid URL")
        if "timestamp_field" not in config:
            raise ValueError("Remote snapshots require a timestamp")
    if "bearer_env" in config:
        if (
            not source.lower().startswith("https://")
            or not isinstance(config["bearer_env"], str)
            or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", config["bearer_env"])
        ):
            raise ValueError("Invalid HTTPS authorization setting")


def dependencies(template: str) -> set[str]:
    names = set()
    for key in TOKEN.findall(template):
        name, dot, _ = key.partition(".")
        if not dot:
            raise ValueError("Expected a source and field")
        names.add(name)
    return names


def validate(config: dict) -> None:
    outputs = config.get("outputs")
    if "sources" in config:
        sources = config["sources"]
        if config.keys() - {"sources", "outputs"} or not isinstance(sources, dict) or not sources:
            raise ValueError("Use one source or a mapping of named sources")
        for alias, spec in sources.items():
            if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", alias):
                raise ValueError("Invalid source name")
            if not isinstance(spec, dict) or spec.keys() - SOURCE_OPTIONS:
                raise ValueError("Invalid source configuration")
            validate_source(spec)
    else:
        if config.keys() - SOURCE_OPTIONS - {"outputs"}:
            raise ValueError("Unknown configuration option")
        validate_source(config)
    if (
        not isinstance(outputs, dict)
        or not outputs
        or len({n.lower() for n in outputs}) != len(outputs)
    ):
        raise ValueError("Use distinct output names")
    for name, template in outputs.items():
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}\.txt", name) or RESERVED.fullmatch(name):
            raise ValueError("Invalid output name")
        if not isinstance(template, str) or not template or len(template) > 1024:
            raise ValueError("Invalid template")
        if re.search(r"[{}]", TOKEN.sub("", template)):
            raise ValueError("Invalid placeholder")
        if "sources" in config and dependencies(template) - config["sources"].keys():
            raise ValueError("Unknown source name")


def lookup(data: dict, key: str):
    value = data
    for field in key.split("."):
        if not isinstance(value, dict):
            raise KeyError(key)
        value = value[field]
    return value


def timestamp(value) -> float:
    if isinstance(value, str):
        # Python 3.10 requires an explicit UTC offset for the ISO 8601 Z suffix.
        if value.endswith("Z"):
            value = value[:-1] + "+00:00"
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            raise ValueError("Timezone required")
        return parsed.timestamp()
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Invalid timestamp")
    return float(value)


def snapshot(config: dict, folder: Path) -> tuple[dict, float]:
    source = config["source"]
    if "://" in source:
        headers = {"Accept": "application/json"}
        if "bearer_env" in config:
            token = os.environ[config["bearer_env"]]
            if not token or not token.isprintable():
                raise ValueError("Invalid token")
            headers["Authorization"] = "Bearer " + token
        request = Request(source, headers=headers)
        with build_opener(NoRedirect()).open(request, timeout=8) as response:
            data = read_object(response)
    else:
        with (folder / source).open("rb") as stream:
            observed = os.fstat(stream.fileno()).st_mtime
            data = read_object(stream)
        if "timestamp_field" not in config:
            return data, observed
    return data, timestamp(lookup(data, config["timestamp_field"]))


def render(template: str, data: dict) -> str:
    def expand(match: re.Match) -> str:
        value = lookup(data, match[1])
        if not isinstance(value, (str, bool, int, float)):
            raise ValueError("Expected a scalar")
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("Invalid number")
        text = str(value)
        if not text.strip() or not text.isprintable() or len(text) > 256:
            raise ValueError("Invalid sensor value")
        return text

    result = TOKEN.sub(expand, template)
    if len(result.encode("utf-8")) > 4096:
        raise ValueError("Macro too long")
    return result


def collect(spec: dict, folder: Path) -> tuple[dict, float] | None:
    try:
        return snapshot(spec, folder)
    except (OSError, ValueError, KeyError, TypeError, HTTPException, OverflowError, RecursionError):
        return None


def load_config(path: Path) -> dict:
    """Check configuration syntax without reading sensors or writing files."""
    try:
        with Path(path).open("rb") as stream:
            config = read_object(stream)
        validate(config)
        return config
    except (OSError, ValueError, TypeError, RuntimeError, OverflowError):
        raise ValueError("Check the sensor configuration file.") from None


def run_once(path: Path) -> dict:
    """Reload the selected configuration and publish a single sensor update."""
    config = load_config(path)
    try:
        return publish(config, Path(path).parent)
    except (OSError, ValueError, TypeError, RuntimeError, OverflowError, HTTPException, KeyError):
        raise ValueError("Check the sensor configuration and output directory.") from None


def publish(config: dict, folder: Path) -> dict:
    """Publish a snapshot under folder/macros and report status without sensor values."""
    validate(config)
    named = "sources" in config
    sources = config["sources"] if named else {"": config}
    requirements = {
        name: dependencies(template) if named else {""}
        for name, template in config["outputs"].items()
    }
    used = set().union(*requirements.values())
    destination = folder / "macros"
    if destination.resolve() != folder.resolve() / "macros" or destination.is_symlink():
        raise ValueError("Output directory cannot be a link")
    paths = [destination / name for name in config["outputs"]]
    targets = {path.resolve() for path in paths}
    for spec in sources.values():
        if "://" not in spec["source"] and (folder / spec["source"]).resolve() in targets:
            raise ValueError("Output overlaps a source")
    destination.mkdir(exist_ok=True)
    # Fetch each input once, including when several templates refer to the same fields.
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending = {
            alias: pool.submit(collect, spec, folder)
            for alias, spec in sources.items()
            if alias in used
        }
    now = time.time()
    readings = {}
    health = {}
    for alias, task in pending.items():
        reading = task.result()
        if reading is None:
            health[alias] = "unavailable"
            continue
        data, observed = reading
        if not -30 <= now - observed <= sources[alias].get("max_age_seconds", 300):
            health[alias] = "stale"
            continue
        health[alias] = "ok"
        readings[alias] = data
    states = {}
    for path in paths:
        statuses = {health[alias] for alias in requirements[path.name]}
        if "unavailable" in statuses:
            state, text = "unavailable", "NO DATA"
        elif "stale" in statuses:
            state, text = "stale", "STALE"
        else:
            try:
                text = render(config["outputs"][path.name], readings if named else readings[""])
                state = "ok"
            except (KeyError, ValueError):
                state, text = "missing", "NO DATA"
        try:
            atomic_write(path, text)
        except OSError:
            state = "write_error"
        states[path.name] = state
    result = {"ok": all(s == "ok" for s in states.values()), "outputs": states}
    if named:
        result["sources"] = health
    return result


def demo() -> dict:
    with tempfile.TemporaryDirectory() as directory:
        folder = Path(directory)
        (folder / "entry.json").write_text('{"gate":"Closed"}', encoding="utf-8")
        (folder / "power.json").write_text('{"charge":98}', encoding="utf-8")
        config = {
            "sources": {"entry": {"source": "entry.json"}, "ups": {"source": "power.json"}},
            "outputs": {
                "gate.txt": "Gate {entry.gate}",
                "power.txt": "Battery {ups.charge}%",
                "overview.txt": "Gate {entry.gate} | UPS {ups.charge}%",
            },
        }
        report = publish(config, folder)
        report["preview"] = {
            name: (folder / "macros" / name).read_text(encoding="utf-8")
            for name in report["outputs"]
        }
        return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--config", type=Path, help="Local configuration JSON file")
    mode.add_argument("--demo", action="store_true", help="Render disposable examples")
    parser.add_argument("--interval", type=int, help="Seconds between refreshes")
    args = parser.parse_args(argv)
    if args.interval is not None and (args.demo or not 1 <= args.interval <= 86400):
        parser.error("--interval requires --config and a value between 1 and 86400")
    if args.demo:
        print(json.dumps(demo()))
        return 0
    try:
        config = load_config(args.config)
        while True:
            result = publish(config, args.config.parent)
            print(json.dumps(result), flush=True)
            if args.interval is None:
                return 0 if result["ok"] else 1
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0
    except (OSError, ValueError, TypeError, RuntimeError, OverflowError):
        print(json.dumps({"ok": False, "error": "Check configuration and output directory"}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
