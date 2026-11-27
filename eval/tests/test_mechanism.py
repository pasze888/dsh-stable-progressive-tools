import json
import subprocess
import sys
from pathlib import Path

import zstandard

from dsh_bench_metrics.mechanism import collect_mechanism, prefix_stability


def _write_event(path: Path, event: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a', encoding='utf-8') as stream:
        stream.write(json.dumps(event) + '\n')


def test_collects_discovery_target_hits_and_validity_from_archives(tmp_path):
    logs = tmp_path / 'runs'
    logs.mkdir()
    (logs / '_map.jsonl').write_text(
        '{"rid":"r-stable","arm":"stable","task_id":"task-a","rep":0}\n'
        '{"rid":"r-ptc","arm":"ptc","task_id":"task-a","rep":0}\n',
        encoding='utf-8',
    )
    stable = logs / '_logs' / 'r-stable' / 'session'
    _write_event(stable / 'nested' / 'events.jsonl', {'not': 'an event'})
    (stable / 'broken.jsonl').write_text('not json\n', encoding='utf-8')
    for name, is_error in [
        ('search_tools', False),
        ('describe_tools', False),
        ('write', False),
        ('edit', True),
        ('unexposed_tool', False),
    ]:
        _write_event(
            stable / 'nested' / 'events.jsonl',
            {'type': 'tool/ptc-dispatch', 'data': {'name': name, 'isError': is_error, 'rootCallId': 'discovery-root' if name in {'search_tools', 'describe_tools'} else name}},
        )
    ptc = logs / '_logs' / 'r-ptc' / 'session'
    ptc.mkdir(parents=True)
    (ptc / 'events.json').write_text(
        json.dumps([{'type': 'tool/ptc-dispatch', 'data': {'name': 'write', 'isError': False}}]),
        encoding='utf-8',
    )

    report = collect_mechanism(logs, target_tools={'write', 'edit'}, exposed_tools={'write', 'edit'})

    stable_run = report['runs'][0]
    assert stable_run == {
        'rid': 'r-stable',
        'arm': 'stable',
        'task': 'task-a',
        'rep': 0,
        'discovery_turns': 1,
        'first_target_tool': 'write',
        'first_target_hit': True,
        'parameter_valid': 1,
        'parameter_total': 2,
        'parameter_validity': 0.5,
        'parameter_validity_basis': 'dispatch-isError-proxy',
    }
    assert report['summary']['stable'] == {
        'runs': 1,
        'discovery_turns': 1,
        'first_target_hit_rate': 1.0,
        'parameter_validity': 0.5,
        'parameter_validity_basis': 'dispatch-isError-proxy',
    }
    assert report['summary']['ptc']['discovery_turns'] == 0
    assert report['exposed_subset']['stable']['runs'] == 1
    assert report['exposed_subset']['ptc']['runs'] == 0


def test_reads_multiframe_zstd_archived_sessions(tmp_path):
    logs = tmp_path / 'runs'
    logs.mkdir()
    (logs / '_map.jsonl').write_text('{"rid":"z","arm":"stable","task_id":"t","rep":0}\n', encoding='utf-8')
    session = logs / '_logs' / 'z' / 'session' / 'nested'
    session.mkdir(parents=True)
    compressor = zstandard.ZstdCompressor()
    first = json.dumps({'type':'tool/ptc-dispatch','data':{'rootCallId':'root','name':'search_tools','isError':False}}) + '\n'
    second = json.dumps({'type':'tool/ptc-dispatch','data':{'rootCallId':'root','name':'describe_tools','isError':False}}) + '\n'
    (session / 'session.v4.jsonl.zstd').write_bytes(compressor.compress(first.encode()) + compressor.compress(second.encode()))
    report = collect_mechanism(logs)
    assert report['runs'][0]['discovery_turns'] == 1


def test_prefix_stability_allows_only_explicit_compaction_boundaries():
    records = [
        {'rid': 'a', 'seq': 1, 'sys_sha256': 's1', 'tools_sha256': 't1'},
        {'rid': 'a', 'seq': 2, 'sys_sha256': 's1', 'tools_sha256': 't1'},
        {'rid': 'a', 'seq': 3, 'sys_sha256': 'changed', 'tools_sha256': 't1'},
        {'rid': 'a', 'seq': 4, 'type': 'compaction'},
        {'rid': 'a', 'seq': 5, 'sys_sha256': 's2', 'tools_sha256': 't2'},
        {'rid': 'a', 'seq': 6, 'sys_sha256': 's2', 'tools_sha256': 't2'},
        {'rid': 'b', 'seq': 1, 'sys_sha256': None, 'tools_sha256': 't'},
    ]

    result = prefix_stability(records)

    assert result['comparisons'] == 3
    assert result['stable_comparisons'] == 2
    assert result['violations'] == [{'rid': 'a', 'seq': 3, 'field': 'sys_sha256'}]
    assert result['missing'] == 1
    assert result['rate'] == 2 / 3
    assert result['passes'] is False


def test_prefix_gate_fails_closed_when_hashes_are_missing():
    result = prefix_stability([
        {'rid': 'a', 'seq': 1, 'sys_sha256': 's', 'tools_sha256': 't'},
        {'rid': 'a', 'seq': 2, 'sys_sha256': 's', 'tools_sha256': 't'},
        {'rid': 'a', 'seq': 3, 'sys_sha256': None, 'tools_sha256': 't'},
    ])
    assert result['stable_comparisons'] == 1
    assert result['missing'] == 1
    assert result['passes'] is False


def test_mechanism_cli_emits_json(tmp_path):
    logs = tmp_path / 'runs'
    logs.mkdir()
    (logs / '_map.jsonl').write_text(
        '{"rid":"r","arm":"stable","task":"t","rep":0}\n', encoding='utf-8'
    )
    session = logs / '_logs' / 'r' / 'session'
    session.mkdir(parents=True)
    (session / 'events.jsonl').write_text('', encoding='utf-8')
    script = Path(__file__).parents[1] / 'dsh_bench_metrics' / 'mechanism.py'

    completed = subprocess.run(
        [sys.executable, str(script), str(logs), '--target-tool', 'write'],
        check=True, capture_output=True, text=True,
    )

    assert json.loads(completed.stdout)['runs'][0]['discovery_turns'] == 0
