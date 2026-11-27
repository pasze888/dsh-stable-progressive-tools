import json
from pathlib import Path

import pytest
import yaml

from dsh_bench.preflight import PreflightError, compare_preset_files, validate_captures


def write_preset(path: Path, preset_id: str, stable: bool = False):
    plugins = [
        {"id": "tool-web", "name": "web", "disabled": True},
        {"id": "tool-executor-ptc", "name": "ptc"},
    ]
    if stable:
        plugins.append({"id": "stable-progressive-tools", "name": "plugin", "config": {
            "eagerTools": ["read", "grep", "glob"]
        }})
    path.write_text(yaml.safe_dump([{"insert": [{
        "id": f"preset-{preset_id}", "name": "preset", "config": {
            "id": preset_id, "plugins": plugins
        }
    }]}]))


def test_aligned_presets_accept_only_the_stable_plugin_difference(tmp_path):
    ptc = tmp_path / "ptc.yml"
    stable = tmp_path / "stable.yml"
    write_preset(ptc, "ptc")
    write_preset(stable, "stable-ptc-eval", True)
    report = compare_preset_files(ptc, stable)
    assert report["aligned"] is True
    assert report["difference"] == ["stable-progressive-tools"]

    data = yaml.safe_load(stable.read_text())
    data[0]["insert"][0]["config"]["plugins"][0]["disabled"] = False
    stable.write_text(yaml.safe_dump(data))
    with pytest.raises(PreflightError, match="tool-web"):
        compare_preset_files(ptc, stable)


def test_eager_write_variant_changes_only_eager_tools_and_identity():
    from pathlib import Path
    root = Path(__file__).parents[1] / "dsh-bench" / "presets"
    report = compare_preset_files(
        root / "ptc.yml", root / "stable-eager-write.yml",
        expected_eager_tools=["read", "grep", "glob", "edit", "write"],
    )
    assert report["aligned"] is True


def test_overlay_differences_outside_plugin_rows_are_rejected(tmp_path):
    ptc = tmp_path / "ptc.yml"
    stable = tmp_path / "stable.yml"
    write_preset(ptc, "ptc")
    write_preset(stable, "stable-ptc-eval", True)
    data = yaml.safe_load(stable.read_text())
    data.append({"insert": [{"id": "unexpected", "name": "other"}]})
    stable.write_text(yaml.safe_dump(data))
    with pytest.raises(PreflightError, match="overlays differ"):
        compare_preset_files(ptc, stable)


def test_first_request_capture_is_fail_closed():
    good = {
        "ptc": {"sys_chars": 1000, "search_tools": False, "describe_tools": False},
        "stable": {"sys_chars": 400, "search_tools": True, "describe_tools": True},
    }
    assert validate_captures(good)["passed"] is True
    for arm, changes in [
        ("stable", {"sys_chars": 1000}),
        ("stable", {"search_tools": False}),
        ("ptc", {"search_tools": True}),
    ]:
        bad = {key: dict(value) for key, value in good.items()}
        bad[arm].update(changes)
        with pytest.raises(PreflightError):
            validate_captures(bad)
    with pytest.raises(PreflightError, match="missing"):
        validate_captures({"ptc": good["ptc"]})
