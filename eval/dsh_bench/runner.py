"""Project-owned wrapper around an external dsh-bench 1.1.0 checkout."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

from .credentials import load_bailian_key_csv
from .preflight import compare_preset_files, validate_captures
from .preset_assets import PROJECT_ROOT, materialize_runtime_driver, materialize_stable_preset
from .usage_proxy import start

EVAL_DIR = Path(__file__).resolve().parent.parent
DEFAULT_TEMPLATE = EVAL_DIR / "dsh-bench" / "config.template.json"
BILLING_CONFIRMATION = "I_CONFIRM_BILLABLE_MODEL_CALLS"
DSH_BIN = PROJECT_ROOT / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"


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
    stable_variant = getattr(args, "stable_variant", "stable")
    expected_eager = ["read", "grep", "glob", "edit", "write"] if stable_variant == "stable-eager-write" else None
    compare_preset_files(
        EVAL_DIR / "dsh-bench" / "presets" / "ptc.yml",
        EVAL_DIR / "dsh-bench" / "presets" / f"{stable_variant}.yml",
        expected_eager,
    )
    output = Path(args.out).resolve()
    output.mkdir(parents=True, exist_ok=True)
    config["work_root"] = str(output / "work")
    config["state_root"] = str(output / "state")
    config["dsh_home"] = str(output / "dsh-home")
    for index, arm in enumerate(("ptc", "stable"), 1):
        config["arms"][arm]["profile"] = f"p1200{index:02d}"
        runtime_arm = stable_variant if arm == "stable" else arm
        config["arms"][arm]["patches"][0] = str(materialize_runtime_driver(runtime_arm, output))
    stable_source = EVAL_DIR / "dsh-bench" / "presets" / f"{stable_variant}.yml"
    stable_resolved = materialize_stable_preset(output, stable_variant)
    config["arms"]["stable"]["preset"] = "stable-ptc-eager-write" if stable_variant == "stable-eager-write" else "stable-ptc-eval"
    config["arms"]["stable"]["patches"] = [
        str(stable_resolved) if item in {
            str(stable_source), str(EVAL_DIR / "dsh-bench" / "presets" / "stable.yml")
        } else item
        for item in config["arms"]["stable"]["patches"]
    ]
    path = output / "config.resolved.json"
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return config, path


def _arm_key(args, config, arm: str) -> str:
    csv_path = getattr(args, f"{arm}_key_csv")
    key = load_bailian_key_csv(csv_path)[0] if csv_path else os.environ.get(config["arms"][arm]["api_key_env"])
    if not key:
        raise RuntimeError(f"Missing {config['arms'][arm]['api_key_env']} or --{arm}-key-csv for {arm} arm")
    return key


def _initialize_profiles(args, config):
    for arm in ("ptc", "stable"):
        env = os.environ.copy()
        for other in config["arms"].values():
            env.pop(other["api_key_env"], None)
        env["DEEPSEEK_API_KEY"] = _arm_key(args, config, arm)
        env["DSH_HOME"] = config["dsh_home"]
        initialized = subprocess.run(
            ["node", str(DSH_BIN), "--profile", config["arms"][arm]["profile"],
             "--from-default-profile", "headless", "--dump-config"],
            cwd=args.out, env=env, capture_output=True, text=True, timeout=120,
        )
        if initialized.returncode:
            raise RuntimeError(f"Failed to initialize {arm} profile: {initialized.stderr[-500:]}")


def _check_real_capture(out: str, arm: str):
    usage = Path(out) / f"usage-{arm}.jsonl"
    rows = [json.loads(line) for line in usage.read_text(encoding="utf-8").splitlines()] if usage.exists() else []
    primary = next((row for row in rows if row.get("tools_len") == 1), None)
    if primary is None:
        raise RuntimeError(f"{arm}: first real run did not mount PTC run_code; refusing further billable runs")
    if arm == "ptc" and (primary.get("search_tools") or primary.get("describe_tools")):
        raise RuntimeError("ptc: unexpected Discovery tools in real request")
    if arm == "stable" and not (primary.get("search_tools") and primary.get("describe_tools")):
        raise RuntimeError("stable: Discovery tools missing from real request")
    other = "stable" if arm == "ptc" else "ptc"
    other_path = Path(out) / f"usage-{other}.jsonl"
    if other_path.exists():
        other_rows = [json.loads(line) for line in other_path.read_text(encoding="utf-8").splitlines()]
        other_primary = next((row for row in other_rows if row.get("tools_len") == 1), None)
        if other_primary:
            validate_captures({"ptc": primary if arm == "ptc" else other_primary, "stable": primary if arm == "stable" else other_primary})


def _run(args):
    if args.confirm_billing != BILLING_CONFIRMATION:
        raise RuntimeError(f"Real runs are billable; pass --confirm-billing {BILLING_CONFIRMATION}")
    config, config_path = _write_config(args)
    # Always prove real preset mounting and request invariants locally before
    # opening a provider-facing proxy, even after billing was confirmed.
    from .offline_dry_run import run_dry_run
    run_dry_run(Path(args.out).resolve() / "preflight", getattr(args, "stable_variant", "stable"))
    _initialize_profiles(args, config)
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
                csv_path = getattr(args, f"{arm}_key_csv")
                key = _arm_key(args, config, arm)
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
                if row is schedule[0] or not (Path(args.out) / f"capture-verified-{arm}").exists():
                    _check_real_capture(args.out, arm)
                    (Path(args.out) / f"capture-verified-{arm}").write_text("ok\n")
    finally:
        for proxy in proxies.values():
            proxy.shutdown()
            proxy.server_close()
    subprocess.run([
        sys.executable, str(Path(config["dsh_bench_dir"]) / "bench" / "grade_runs.py"),
        "--runs", str(Path(args.out).resolve()), "--tasks", str(Path(config["dsh_bench_dir"]) / "tasks"),
    ], check=True)
    return 0


def main(argv: list[str] | None = None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["resolve", "run", "micro"])
    parser.add_argument("--config", default=str(DEFAULT_TEMPLATE))
    parser.add_argument("--bench-dir")
    parser.add_argument("--out", default="runs")
    parser.add_argument("--tasks", nargs="+", default=[])
    parser.add_argument("--reps", nargs="+", type=int, default=[0])
    parser.add_argument("--confirm-billing")
    parser.add_argument("--ptc-key-csv")
    parser.add_argument("--stable-key-csv")
    parser.add_argument("--stable-variant", choices=["stable", "stable-eager-write"], default="stable")
    args = parser.parse_args(argv)
    try:
        if args.command == "resolve":
            _config, path = _write_config(args)
            print(path)
            return 0
        if args.command == "micro":
            return subprocess.run(
                ["npx", "vitest", "run", "eval/micro/real-micro.test.ts"],
                cwd=PROJECT_ROOT, check=True,
            ).returncode
        if not args.tasks:
            raise RuntimeError("run requires at least one --tasks task id")
        return _run(args)
    except (RuntimeError, OSError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error)) from error


if __name__ == "__main__":
    raise SystemExit(main())
