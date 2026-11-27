"""Materialize local preset assets without embedding machine-specific paths."""
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = EVAL_DIR.parent


def materialize_runtime_driver(arm: str, output: str | Path) -> Path:
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    source = EVAL_DIR / "dsh-bench" / "overlays" / f"preset-runtime-{arm}.yml"
    destination = output / f"preset-runtime-{arm}.resolved.yml"
    destination.write_text(
        source.read_text(encoding="utf-8").replace(
            "'../preset-driver.mjs'", repr(str(EVAL_DIR / "dsh-bench" / "preset-driver.mjs")),
        ),
        encoding="utf-8",
    )
    return destination


def materialize_stable_preset(output: str | Path, variant: str = "stable") -> Path:
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    source = EVAL_DIR / "dsh-bench" / "presets" / f"{variant}.yml"
    destination = output / f"{variant}.resolved.yml"
    destination.write_text(
        source.read_text(encoding="utf-8").replace(
            "'../../../lib/index.mjs'", repr(str(PROJECT_ROOT / "lib" / "index.mjs")),
        ),
        encoding="utf-8",
    )
    return destination
