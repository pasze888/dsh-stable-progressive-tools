import json
import subprocess

import pytest
import sys
from pathlib import Path

from dsh_bench_metrics.costs import ingest_l1, ingest_l1_proxy, ingest_l2, ingest_l3, reconcile_costs


def test_l1_computes_raw_proxy_tokens_with_protocol_specific_cache_accounting(tmp_path):
    source = tmp_path / 'proxy.jsonl'
    source.write_text(
        '{"path":"/anthropic/v1/messages","input_tokens":1000000,"cache_read_input_tokens":1000000,"cache_creation_input_tokens":1000000,"output_tokens":1000000}\n'
        '{"path":"/v1/chat/completions","input_tokens":2000000,"cache_read_input_tokens":1000000,"output_tokens":1000000}\n',
        encoding='utf-8',
    )
    result = ingest_l1_proxy(source, 'stable', {'cache_hit': 1, 'cache_miss': 2, 'output': 4})
    # Anthropic: 1+2*2+4=9; OpenAI: 1+1*2+4=7.
    assert result['arms']['stable']['total'] == 16


def test_l3_maps_provider_workspace_to_an_arm(tmp_path):
    source = tmp_path / 'billing.csv'
    source.write_text('workspace_id,amount\nworkspace-a,1.25\n', encoding='utf-8')
    result = ingest_l3(source, arm_map={'workspace-a': 'stable'})
    assert result['arms']['stable']['total'] == 1.25


def test_ingests_documented_aliases_and_preserves_missing_costs(tmp_path):
    l1_path = tmp_path / 'proxy.jsonl'
    l1_path.write_text(
        '{"arm":"stable","cost":1.25}\n'
        '{"arm":"stable","cost":null}\n'
        '{"variant":"ptc","estimated_cost":2.5}\n',
        encoding='utf-8',
    )
    l2_path = tmp_path / 'usage.json'
    l2_path.write_text(json.dumps({'usage': [
        {'arm_id': 'stable', 'totalCost': '1.25'},
        {'variant': 'ptc', 'total_cost': 2.5},
    ]}), encoding='utf-8')
    l3_path = tmp_path / 'billing.csv'
    l3_path.write_text(
        'experiment_arm,charged_amount\nstable,1.25\nptc,3.00\n', encoding='utf-8'
    )

    l1 = ingest_l1(l1_path)
    l2 = ingest_l2(l2_path)
    l3 = ingest_l3(l3_path)

    assert l1['arms']['stable'] == {'total': None, 'observed_total': 1.25, 'records': 2, 'missing': 1}
    assert l1['arms']['ptc']['total'] == 2.5
    assert l2['arms']['stable']['total'] == 1.25
    assert l3['arms']['ptc']['total'] == 3.0


def test_malformed_jsonl_fails_instead_of_dropping_billing_evidence(tmp_path):
    source = tmp_path / 'broken.jsonl'
    source.write_text('{"arm":"stable","cost":1}\nnot json\n', encoding='utf-8')
    with pytest.raises(ValueError, match='line 2'):
        ingest_l2(source)


def test_reconciliation_has_per_arm_statuses_and_totals(tmp_path):
    def write_jsonl(name, rows):
        path = tmp_path / name
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        return path

    l1 = ingest_l1(write_jsonl('l1.jsonl', [
        {'arm': 'stable', 'cost': None}, {'arm': 'ptc', 'cost': 2.5},
    ]))
    l2 = ingest_l2(write_jsonl('l2.jsonl', [
        {'arm': 'stable', 'cost': 1.25}, {'arm': 'ptc', 'cost': 2.5},
    ]))
    l3_path = tmp_path / 'l3.csv'
    l3_path.write_text('arm,amount\nstable,1.25\nptc,3\n', encoding='utf-8')
    l3 = ingest_l3(l3_path)

    result = reconcile_costs(l1, l2, l3, relative_tolerance=0.01)

    assert result['arms']['stable'] == {
        'L1': None, 'L2': 1.25, 'L3': 1.25, 'status': 'missing_l1',
    }
    assert result['arms']['ptc']['status'] == 'mismatch'
    assert result['status'] == 'incomplete'


def test_reconciliation_success_and_cli(tmp_path):
    rows = [{'arm': 'stable', 'cost': 1}, {'arm': 'ptc', 'cost': 2}]
    paths = []
    for name in ('l1.jsonl', 'l2.jsonl'):
        path = tmp_path / name
        path.write_text(''.join(json.dumps(row) + '\n' for row in rows), encoding='utf-8')
        paths.append(path)
    billing = tmp_path / 'billing.csv'
    billing.write_text('arm,amount\nstable,1\nptc,2\n', encoding='utf-8')

    assert reconcile_costs(ingest_l1(paths[0]), ingest_l2(paths[1]), ingest_l3(billing))['status'] == 'reconciled'

    script = Path(__file__).parents[1] / 'dsh_bench_metrics' / 'costs.py'
    completed = subprocess.run(
        [sys.executable, str(script), '--l1', str(paths[0]), '--l2', str(paths[1]), '--l3', str(billing)],
        check=True, capture_output=True, text=True,
    )
    assert json.loads(completed.stdout)['arms']['stable']['status'] == 'reconciled'
