"""Compare two paired run directories without exposing session content."""
import argparse
import json
import re
from pathlib import Path

import zstandard

from .report import build_report

UNCERTAINTY = re.compile(
    r"no write tool declared|write tool (?:is )?not declared|"
    r"ToolArgsMap doesn.t declare write|there is no write tool|doesn.t have write",
    re.IGNORECASE,
)


def session_metrics(runs: Path) -> dict:
    links = [json.loads(line) for line in (runs / "_map.jsonl").read_text().splitlines()]
    result = {}
    for link in links:
        arm = link["arm"]
        bucket = result.setdefault(arm, {
            "runs": 0, "reasoning_chars": 0, "tool_argument_chars": 0,
            "visible_text_chars": 0, "output_tokens": 0,
            "interface_uncertainty_runs": 0, "uncertainty_task_ids": set(),
        })
        bucket["runs"] += 1
        uncertainty = False
        session_paths = list((runs / "_logs" / link["rid"] / "session").rglob("*.jsonl.zstd"))
        if not session_paths:
            raise ValueError(f"missing compressed session evidence for {link['rid']}")
        for path in session_paths:
            with path.open("rb") as raw, zstandard.ZstdDecompressor().stream_reader(raw) as reader:
                text = reader.read().decode("utf-8")
            for line in text.splitlines():
                event = json.loads(line)
                if event.get("type") != "assistant/message":
                    continue
                message = event["data"]["message"]
                bucket["output_tokens"] += event["data"].get("usage", {}).get("outputTokens", 0)
                for content in message.get("content", []):
                    if content.get("type") == "reasoning":
                        reasoning = content.get("text", "")
                        bucket["reasoning_chars"] += len(reasoning)
                        uncertainty = uncertainty or bool(UNCERTAINTY.search(reasoning))
                    elif content.get("type") == "tool-call":
                        bucket["tool_argument_chars"] += len(content.get("arguments", ""))
                    elif content.get("type") == "text":
                        bucket["visible_text_chars"] += len(content.get("text", ""))
        bucket["interface_uncertainty_runs"] += int(uncertainty)
        if uncertainty:
            bucket["uncertainty_task_ids"].add(link["task_id"])
    for bucket in result.values():
        bucket["interface_uncertainty_task_count"] = len(bucket.pop("uncertainty_task_ids"))
    return result


def compare(baseline: Path, variant: Path) -> dict:
    result = {}
    for label, runs in (("baseline", baseline), ("variant", variant)):
        report = build_report(runs)
        result[label] = {
            "statistics": report["statistics"],
            "prefix_stability": report["prefix_stability"],
            "session_metrics": session_metrics(runs),
        }
    baseline_stats = result["baseline"]["statistics"]
    variant_stats = result["variant"]["statistics"]
    result["stable_comparison"] = {
        "baseline_output_tokens": result["baseline"]["session_metrics"]["stable"]["output_tokens"],
        "variant_output_tokens": result["variant"]["session_metrics"]["stable"]["output_tokens"],
        "baseline_cost": baseline_stats["stable_cost_total"],
        "variant_cost": variant_stats["stable_cost_total"],
    }
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("variant", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args(argv)
    result = compare(args.baseline, args.variant)
    text = json.dumps(result, indent=2) + "\n"
    if args.out:
        args.out.write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
