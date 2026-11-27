import json
import subprocess
import sys
from pathlib import Path

import pytest

from dsh_bench_metrics.stats import DEFAULT_BOOTSTRAP_RESAMPLES, analyze_ab, mcnemar_exact


def _records():
    return [
        {'arm': 'stable', 'task': 'a', 'rep': 0, 'passed': True, 'cost': 2},
        {'arm': 'stable', 'task': 'a', 'rep': 1, 'passed': False, 'cost': 1},
        {'arm': 'ptc', 'task': 'a', 'rep': 0, 'passed': True, 'cost': 2},
        {'arm': 'ptc', 'task': 'a', 'rep': 1, 'passed': True, 'cost': 2},
        {'arm': 'stable', 'task': 'b', 'rep': 0, 'passed': False, 'cost': 3, 'status': 'timeout'},
        {'arm': 'ptc', 'task': 'b', 'rep': 0, 'passed': False, 'cost': 3, 'status': 'failed'},
        {'arm': 'stable', 'task': 'c', 'rep': 0, 'passed': True, 'cost': 1},
        {'arm': 'ptc', 'task': 'c', 'rep': 0, 'passed': False, 'cost': 2},
    ]


def test_task_replicate_means_and_total_cost_include_failed_runs():
    result = analyze_ab(_records(), resamples=200, seed=7)

    # Worked means: stable=(.5+0+1)/3; ptc=(1+0+0)/3.
    assert result['stable_pass_rate'] == 0.5
    assert result['ptc_pass_rate'] == pytest.approx(1 / 3)
    assert result['pass_delta'] == pytest.approx(1 / 6)
    # Costs are summed over every assigned rep, including timeout/failure.
    assert result['stable_cost_total'] == 7
    assert result['ptc_cost_total'] == 9
    assert result['cost_ratio'] == pytest.approx(7 / 9)
    assert result['mcnemar'] == {'stable_only': 1, 'ptc_only': 1, 'p_value': 1.0}
    assert result['stable_cheaper_task_share'] == pytest.approx(2 / 3)
    assert result['median_task_cost_ratio'] == pytest.approx(0.75)


def test_bootstrap_is_deterministic_and_has_exact_default_count():
    constant = [
        {'arm': arm, 'task': task, 'rep': 0, 'passed': arm == 'stable', 'cost': cost}
        for task in ('a', 'b', 'c')
        for arm, cost in (('stable', 0.75), ('ptc', 1.0))
    ]

    result = analyze_ab(constant, margin=0.05)
    repeat = analyze_ab(constant, margin=0.05)

    assert DEFAULT_BOOTSTRAP_RESAMPLES == 10000
    assert result['bootstrap_resamples'] == 10000
    assert result == repeat
    assert result['pass_delta_lower95'] == 1
    assert result['pass_delta_ci95'] == [1, 1]
    assert result['cost_ratio_upper95'] == 0.75
    assert result['cost_ratio_ci95'] == [0.75, 0.75]
    assert result['noninferior'] is True
    assert result['cost_gate'] is True


def test_missing_cost_never_becomes_zero():
    records = _records()
    records[0]['cost'] = None

    result = analyze_ab(records, resamples=10)

    assert result['stable_cost_total'] is None
    assert result['cost_ratio'] is None
    assert result['cost_ratio_upper95'] is None
    assert result['cost_gate'] is None
    assert result['cost_status'] == 'missing'
    assert result['stable_cheaper_task_share'] is None


def test_mcnemar_uses_exact_two_sided_binomial_tail():
    # n=3, all three discordant in one direction: 2*(1/8)=0.25.
    assert mcnemar_exact(3, 0) == {'stable_only': 3, 'ptc_only': 0, 'p_value': 0.25}
    assert mcnemar_exact(0, 0)['p_value'] == 1.0


def test_pass_outcomes_must_be_real_booleans():
    records = _records()
    records[0]['passed'] = 'false'
    with pytest.raises(ValueError, match='boolean'):
        analyze_ab(records, resamples=10)


def test_margin_is_a_probability():
    with pytest.raises(ValueError, match='probability'):
        analyze_ab(_records(), margin=5, resamples=10)


def test_stats_cli_reads_jsonl_and_emits_json(tmp_path):
    source = tmp_path / 'records.jsonl'
    source.write_text(''.join(json.dumps(row) + '\n' for row in _records()), encoding='utf-8')
    script = Path(__file__).parents[1] / 'dsh_bench_metrics' / 'stats.py'

    completed = subprocess.run(
        [sys.executable, str(script), str(source), '--margin', '0.05', '--resamples', '25', '--seed', '9'],
        check=True, capture_output=True, text=True,
    )

    output = json.loads(completed.stdout)
    assert output['bootstrap_resamples'] == 25
    assert output['cost_ratio'] == pytest.approx(7 / 9)
