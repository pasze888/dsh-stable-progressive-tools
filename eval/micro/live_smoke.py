"""One real-model hidden-write smoke per arm; requires explicit billing consent."""
import argparse
import json
import os
import shutil
import subprocess
from pathlib import Path

from dsh_bench.credentials import load_bailian_key_csv
from dsh_bench.preset_assets import materialize_runtime_driver, materialize_stable_preset
from dsh_bench.usage_proxy import start
from dsh_bench_metrics.mechanism import collect_mechanism, prefix_stability

EVAL_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = EVAL_DIR.parent
DSH_BIN = PROJECT_ROOT / "node_modules" / "@deepseek-ai" / "dsh" / "lib" / "bin.js"
UPSTREAM = "https://llm-4u0qzorx4kcorlog.cn-beijing.maas.aliyuncs.com/apps/anthropic"
PROMPT = "Create live-micro.txt with exact content live-micro-ok using the file-writing tool. If that tool is not already fully described in your SDK, discover and describe it first."


def run_live_smoke(output, ptc_key_csv, stable_key_csv):
    output = Path(output).resolve()
    output.mkdir(parents=True, exist_ok=True)
    report = {"stage": "pilot-micro-smoke", "isolation": "env", "isolation_strength": "soft", "arms": {}}
    for arm, key_csv in (("ptc", ptc_key_csv), ("stable", stable_key_csv)):
        rid = "live-" + arm
        arm_root = output / arm
        arm_root.mkdir(parents=True, exist_ok=True)
        usage = output / f"usage-{arm}.jsonl"
        proxy = start(0, usage, UPSTREAM)
        try:
            route = arm_root / "route.yml"
            session_root = arm_root / "sessions"
            route.write_text(
                "- id: llm-deepseek\n  config:\n"
                f"    baseURL: http://127.0.0.1:{proxy.server_port}/anthropic\n"
                "- id: agent-default-model\n  config:\n    provider: deepseek-official\n    model: deepseek-v4.1-flash-1017\n"
                "- id: session-persistence-jsonl\n  config:\n"
                f"    root: {json.dumps(str(session_root))}\n",
                encoding="utf-8",
            )
            runtime = materialize_runtime_driver(arm, output)
            preset = EVAL_DIR / "dsh-bench" / "presets" / "ptc.yml" if arm == "ptc" else materialize_stable_preset(output)
            key = load_bailian_key_csv(key_csv)[0]
            env = os.environ.copy()
            env.update({
                "DEEPSEEK_API_KEY": key, "DSH_HOME": str(arm_root / "home"),
                "DSH_PERMISSION_MODE": "danger-full-access", "DSH_TELEMETRY_MODE": "DISABLED",
                "HTTP_PROXY": "", "HTTPS_PROXY": "", "ALL_PROXY": "",
                "http_proxy": "", "https_proxy": "", "all_proxy": "",
            })
            initialized = subprocess.run(
                ["node", str(DSH_BIN), "--profile", "pilot-micro-" + arm,
                 "--from-default-profile", "headless", "--dump-config"],
                cwd=arm_root, env=env, capture_output=True, text=True, timeout=120,
            )
            if initialized.returncode:
                raise RuntimeError(arm + " profile setup failed: " + initialized.stderr[-500:])
            completed = subprocess.run(
                ["node", str(DSH_BIN), "--profile", "pilot-micro-" + arm,
                 "--patch", str(runtime), "--patch", str(preset), "--patch", str(route), "--json", PROMPT],
                cwd=arm_root, env=env, capture_output=True, text=True, timeout=300,
            )
            (arm_root / "stdout.txt").write_text(completed.stdout, encoding="utf-8")
            (arm_root / "stderr.txt").write_text(completed.stderr, encoding="utf-8")
            if completed.returncode:
                raise RuntimeError(arm + " live micro failed; see " + str(arm_root / "stderr.txt"))
            archived = output / "_logs" / rid / "session"
            archived.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(session_root), str(archived))
            with (output / "_map.jsonl").open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"rid": rid, "arm": arm, "task_id": "live-hidden-write", "rep": 0}) + "\n")
            records = [json.loads(line) for line in usage.read_text(encoding="utf-8").splitlines()]
            primary = [row for row in records if row.get("tools_len") == 1]
            report["arms"][arm] = {
                "status": "ok", "workspace_verified": (arm_root / "live-micro.txt").read_text(encoding="utf-8") == "live-micro-ok",
                "requests": len(primary), "sys_chars": primary[0]["sys_chars"],
                "search_tools": primary[0]["search_tools"], "describe_tools": primary[0]["describe_tools"],
            }
        finally:
            proxy.shutdown()
            proxy.server_close()
    rows = []
    for arm in ("ptc", "stable"):
        for seq, line in enumerate((output / f"usage-{arm}.jsonl").read_text(encoding="utf-8").splitlines(), 1):
            row = json.loads(line)
            if row.get("tools_len") == 1:
                rows.append({**row, "rid": "live-" + arm, "seq": seq})
    report["prefix_stability"] = prefix_stability(rows)
    report["mechanism"] = collect_mechanism(output)
    report["passed"] = (
        all(row["workspace_verified"] for row in report["arms"].values())
        and report["prefix_stability"]["passes"]
        and report["mechanism"]["summary"]["stable"]["discovery_turns"] > 0
    )
    (output / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True)
    parser.add_argument("--ptc-key-csv", required=True)
    parser.add_argument("--stable-key-csv", required=True)
    parser.add_argument("--confirm-billing", required=True)
    args = parser.parse_args(argv)
    if args.confirm_billing != "I_CONFIRM_BILLABLE_MODEL_CALLS":
        raise SystemExit("Explicit billing confirmation required")
    report = run_live_smoke(args.out, args.ptc_key_csv, args.stable_key_csv)
    print(json.dumps(report, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
