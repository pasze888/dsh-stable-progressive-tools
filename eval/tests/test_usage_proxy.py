import hashlib
import json

from dsh_bench.usage_proxy import request_metadata, response_usage, upstream_path


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def test_request_metadata_hashes_system_and_tool_declarations():
    body = {
        "system": [{"type": "text", "text": "stable prefix"}],
        "tools": [{"name": "run_code"}, {"name": "read"}],
    }

    result = request_metadata(body)

    assert result == {
        "sys_chars": len("stable prefix"),
        "sys_sha256": hashlib.sha256(canonical(body["system"])).hexdigest(),
        "tools_sha256": hashlib.sha256(canonical(body["tools"])).hexdigest(),
        "tools_len": 2,
        "search_tools": False,
        "describe_tools": False,
    }


def test_request_metadata_supports_openai_messages_and_empty_tools():
    body = {"messages": [{"role": "system", "content": "abc"}, {"role": "user", "content": "go"}]}
    result = request_metadata(body)
    assert result["sys_chars"] == 3
    assert result["sys_sha256"] == hashlib.sha256("abc".encode()).hexdigest()
    assert result["tools_len"] == 0


def test_upstream_path_does_not_duplicate_protocol_prefixes():
    assert upstream_path("/apps/anthropic", "/anthropic/v1/messages") == "/apps/anthropic/v1/messages"
    assert upstream_path("/compatible-mode/v1", "/v1/chat/completions") == "/compatible-mode/v1/chat/completions"
    assert upstream_path("", "/anthropic/v1/messages") == "/anthropic/v1/messages"


def test_response_usage_preserves_provider_reported_cache_misses():
    result = response_usage({"usage": {
        "prompt_tokens": 100, "completion_tokens": 7,
        "prompt_cache_hit_tokens": 80, "prompt_cache_miss_tokens": 20,
    }})
    assert result["cache_read_input_tokens"] == 80
    assert result["cache_miss_input_tokens"] == 20
    assert "cache_creation_input_tokens" not in result


def test_response_usage_normalizes_provider_cache_fields():
    anthropic = response_usage({"message": {"usage": {
        "input_tokens": 100,
        "output_tokens": 7,
        "cache_read_input_tokens": 80,
        "cache_creation_input_tokens": 20,
    }}})
    openai = response_usage({"usage": {
        "prompt_tokens": 100,
        "completion_tokens": 7,
        "prompt_tokens_details": {"cached_tokens": 80},
    }})
    assert anthropic == {
        "cache_read_input_tokens": 80,
        "cache_creation_input_tokens": 20,
        "input_tokens": 100,
        "output_tokens": 7,
    }
    assert openai == {
        "cache_read_input_tokens": 80,
        "input_tokens": 100,
        "output_tokens": 7,
    }
