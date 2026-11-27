from dsh_bench.offline_dry_run import run_dry_run


def test_real_presets_mount_against_local_mock_endpoint(tmp_path):
    report = run_dry_run(tmp_path / "out")
    assert report["passed"] is True
    assert report["isolation"] == "env"
    assert report["isolation_strength"] == "soft"
    assert report["preflight"]["requests"]["reduction_chars"] > 0
    for arm in ("ptc", "stable"):
        assert report["arms"][arm]["requests"] == 2
        assert report["arms"][arm]["prefix_stable"] is True
