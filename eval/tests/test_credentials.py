from pathlib import Path

import pytest

from dsh_bench.credentials import load_bailian_key_csv


def test_loads_arm_key_and_workspace_without_embedding_either_in_config(tmp_path):
    source = tmp_path / "key.csv"
    source.write_text("id,1\napiKey,secret-test\nworkspaceId,ws-test\n", encoding="utf-8")
    key, workspace = load_bailian_key_csv(source)
    assert key == "secret-test"
    assert workspace == "ws-test"


def test_rejects_missing_or_ambiguous_credentials(tmp_path):
    source = tmp_path / "bad.csv"
    source.write_text("id,1\n", encoding="utf-8")
    with pytest.raises(ValueError, match="apiKey"):
        load_bailian_key_csv(source)
    source.write_text("apiKey,one\napiKey,two\n", encoding="utf-8")
    with pytest.raises(ValueError, match="exactly one"):
        load_bailian_key_csv(source)
