"""Project-owned wrapper around an external dsh-bench 1.1.0 checkout."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from .preflight import compare_preset_files
from .preset_assets import materialize_stable_preset
from .usage_proxy import start

EVAL_DIR = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATE = EVAL_DIR / "dsh-bench" / "config.template.json"
BILLING_CONFIRMATION = "I_CONFIRM_BILLABLE_MODEL_CALLS"


def interleaved_schedule(task_ids: list[str], reps: list[int]) -> list[dict]:
    schedule = []
    for task_index, task_id in enumerate(task_ids):
        for rep in reps:
            order = ["ptc", "stable"]
            if (task_index + rep) % 2:
                order.reverse()
            schedule.append({"task_id": task_id, "rep": rep, "order": order})
    return schedule


def _expand(value):
    if isinstance(value, str):
        return value.replace("${EVAL_DIR}", str(EVAL_DIR))
    if isinstance(value, list):
        return [_expand(item) for item in value]
    if isinstance(value, dict):
        return {key: _expand(item) for key, item in value.items()}
    return value


def materialize_config(template: str | Path, bench_dir: str | Path) -> dict:
    path = Path(bench_dir).resolve()
    if not (path / "bench" / "run_bench.py").is_file() or not (path / "tasks").is_dir():
        raise RuntimeError(f"DSH_BENCH_DIR is not a dsh-bench checkout: {path}")
    config = _expand(json.loads(Path(template).read_text(encoding="utf-8")))
    config["dsh_bench_dir"] = str(path)
    if config.get("isolation") == "env":
        config["isolation_strength"] = "soft"
    return config


def _bench_dir(value: str | None) -> Path:
    selected = value or os.environ.get("DSH_BENCH_DIR")
    if not selected:
        raise RuntimeError("Set DSH_BENCH_DIR to the external dsh-bench 1.1.0 checkout")
    return Path(selected)


def _write_config(args) -> tuple[dict, Path]:
    config = materialize_config(args.config, _bench_dir(args.bench_dir))
    compare_preset_files(
        EVAL_DIR / "dsh-bench" / "presets" / "ptc.yml",
        EVAL_DIR / "dsh-bench" / "presets" / "stable.yml",
    )
    output = Path(args.out).resolve()
    output.mkdir(parents=True, exist_ok=True)
    stable_source = EVAL_DIR / "dsh-bench" / "presets" / "stable.yml"
    stable_resolved = materialize_stable_preset(output)
    config["arms"]["stable"]["patches"] = [
        str(stable_resolved) if item == str(stable_source) else item
        for item in config["arms"]["stable"]["patches"]
    ]
    path = output / "config.resolved.json"
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return config, path


def _run(args):
    if args.confirm_billing != BILLING_CONFIRMATION:
        raise RuntimeError(f"Real runs are billable; pass --confirm-billing {BILLING_CONFIRMATION}")
    config, config_path = _write_config(args)
    # Always prove real preset mounting and request invariants locally before
    # opening a provider-facing proxy, even after billing was confirmed.
    from .offline_dry_run import run_dry_run
    run_dry_run(Path(args.out).resolve() / "preflight")
    schedule = interleaved_schedule(args.tasks, args.reps)
    (Path(args.out) / "schedule.json").write_text(json.dumps(schedule, indent=2) + "\n", encoding="utf-8")
    proxies = {
        arm: start(config["arms"][arm]["proxy_port"], Path(args.out) / f"usage-{arm}.jsonl", config["upstream"])
        for arm in ("ptc", "stable")
    }
    try:
        for row in schedule:
            for arm in row["order"]:
                arm_config = config["arms"][arm]
                key = os.environ.get(arm_config["api_key_env"])
                if not key:
                    raise RuntimeError(f"Missing {arm_config['api_key_env']} for {arm} arm")
                env = os.environ.copy()
                for other in config["arms"].values():
                    env.pop(other["api_key_env"], None)
                env["DEEPSEEK_API_KEY" if config.get("llm_provider", "deepseek") == "deepseek" else "WB_PROXY_API_KEY"] = key
                command = [
                    sys.executable, str(Path(config["dsh_bench_dir"]) / "bench" / "run_bench.py"),
                    "--config", str(config_path), "--arm", arm, "--only", row["task_id"],
                    "--reps", str(row["rep"]), "--out", str(Path(args.out).resolve()),
                    "--proxy-port", str(arm_config["proxy_port"]),
                ]
                subprocess.run(command, env=env, check=True)
    finally:
        for proxy in proxies.values():
            proxy.shutdown()
            proxy.server_close()
    return 0


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["resolve", "run"])
    parser.add_argument("--config", default=str(DEFAULT_TEMPLATE))
    parser.add_argument("--bench-dir")
    parser.add_argument("--out", default="runs")
    parser.add_argument("--tasks", nargs="+", default=[])
    parser.add_argument("--reps", nargs="+", type=int, default=[0])
    parser.add_argument("--confirm-billing")
    args = parser.parse_args(argv)
    try:
        if args.command == "resolve":
            _config, path = _write_config(args)
            print(path)
            return 0
        if not args.tasks:
            raise RuntimeError("run requires at least one --tasks task id")
        return _run(args)
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    raise SystemExit(main())
