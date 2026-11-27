"""Fail-closed structural and first-request checks for the two A/B arms."""
from __future__ import annotations

import argparse
import copy
import json
from pathlib import Path

import yaml


class PreflightError(RuntimeError):
    pass


class PresetLoader(yaml.SafeLoader):
    """Safe loader that preserves DSH !!js expressions as inert strings."""


PresetLoader.add_constructor(
    "tag:yaml.org,2002:js",
    lambda loader, node: {"!!js": loader.construct_scalar(node)},
)


def _documents(path: str | Path) -> list:
    return yaml.load(Path(path).read_text(encoding="utf-8"), Loader=PresetLoader)


def _preset(path: str | Path) -> dict:
    documents = _documents(path)
    if not isinstance(documents, list):
        raise PreflightError(f"{path}: preset patch must be a list")
    for document in documents:
        for entry in document.get("insert", []) if isinstance(document, dict) else []:
            config = entry.get("config", {})
            if config.get("id") in {"ptc", "stable-ptc-eval", "stable-ptc-eager-write"} and isinstance(config.get("plugins"), list):
                return entry
    raise PreflightError(f"{path}: no ptc or stable-ptc-eval preset declaration")


def _plugins(entry: dict) -> list[dict]:
    return entry["config"]["plugins"]


def compare_preset_files(ptc_path: str | Path, stable_path: str | Path, expected_eager_tools: list[str] | None = None) -> dict:
    ptc = _preset(ptc_path)
    stable = _preset(stable_path)
    for name, entry in (("ptc", ptc), ("stable", stable)):
        web = [plugin for plugin in _plugins(entry) if plugin.get("id") == "tool-web"]
        if len(web) != 1 or web[0].get("disabled") is not True:
            raise PreflightError(f"{name}: tool-web must be present and disabled")
    stable_rows = [plugin for plugin in _plugins(stable) if plugin.get("id") == "stable-progressive-tools"]
    if any(plugin.get("id") == "stable-progressive-tools" for plugin in _plugins(ptc)):
        raise PreflightError("ptc: stable-progressive-tools must be absent")
    if len(stable_rows) != 1:
        raise PreflightError("stable: exactly one stable-progressive-tools row is required")
    expected_eager = expected_eager_tools or ["read", "grep", "glob"]
    if stable_rows[0].get("config", {}).get("eagerTools") != expected_eager:
        raise PreflightError(f"stable: eagerTools must be {expected_eager}")
    stable_without_plugin = [plugin for plugin in _plugins(stable) if plugin.get("id") != "stable-progressive-tools"]
    if _plugins(ptc) != stable_without_plugin:
        raise PreflightError("preset Tool Catalogs differ beyond stable-progressive-tools")
    ptc_documents = copy.deepcopy(_documents(ptc_path))
    stable_documents = copy.deepcopy(_documents(stable_path))
    for documents, is_stable in ((ptc_documents, False), (stable_documents, True)):
        for document in documents:
            for entry in document.get("insert", []):
                config = entry.get("config", {})
                if config.get("id") not in {"ptc", "stable-ptc-eval", "stable-ptc-eager-write"}:
                    continue
                entry["id"] = "preset"
                config["id"] = "preset"
                config.pop("order", None)
                if is_stable:
                    config["plugins"] = [p for p in config["plugins"] if p.get("id") != "stable-progressive-tools"]
    if ptc_documents != stable_documents:
        raise PreflightError("arm overlays differ beyond preset identity and stable-progressive-tools")
    return {"aligned": True, "difference": ["stable-progressive-tools"]}


def validate_captures(captures: dict[str, dict]) -> dict:
    missing = {"ptc", "stable"} - captures.keys()
    if missing:
        raise PreflightError(f"missing first-request capture: {', '.join(sorted(missing))}")
    ptc = captures["ptc"]
    stable = captures["stable"]
    if not isinstance(stable.get("sys_chars"), int) or not isinstance(ptc.get("sys_chars"), int):
        raise PreflightError("captures must contain integer sys_chars")
    if stable["sys_chars"] >= ptc["sys_chars"]:
        raise PreflightError("stable system prompt is not strictly shorter than ptc")
    if not stable.get("search_tools") or not stable.get("describe_tools"):
        raise PreflightError("stable must expose search_tools and describe_tools")
    if ptc.get("search_tools") or ptc.get("describe_tools"):
        raise PreflightError("stock ptc must not expose Discovery tools")
    return {
        "passed": True,
        "ptc_sys_chars": ptc["sys_chars"],
        "stable_sys_chars": stable["sys_chars"],
        "reduction_chars": ptc["sys_chars"] - stable["sys_chars"],
    }


def preflight(ptc_path: str | Path, stable_path: str | Path, captures: dict[str, dict], expected_eager_tools: list[str] | None = None) -> dict:
    return {"presets": compare_preset_files(ptc_path, stable_path, expected_eager_tools), "requests": validate_captures(captures)}


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ptc", required=True)
    parser.add_argument("--stable", required=True)
    parser.add_argument("--captures", required=True, help="JSON object with ptc/stable first-request metadata")
    args = parser.parse_args(argv)
    try:
        report = preflight(args.ptc, args.stable, json.loads(Path(args.captures).read_text(encoding="utf-8")))
    except (PreflightError, ValueError, OSError) as error:
        raise SystemExit(f"PREFLIGHT FAILED: {error}") from error
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
