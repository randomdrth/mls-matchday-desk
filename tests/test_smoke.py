"""Step 0 smoke tests: package imports and config shape."""

from matchday.config import Settings


def test_settings_class_exists() -> None:
    s = Settings()
    assert s.model_small == "qwen3.5:4b"
    assert s.model_large == "qwen3.5:9b"
    assert s.embed_model == "nomic-embed-text"
    assert s.model_think is False
    assert s.num_ctx == 8192


def test_subpackages_importable() -> None:
    import matchday.agent
    import matchday.api
    import matchday.data
    import matchday.facts
    import matchday.index
    import matchday.mcp_server
    import matchday.tracking
    import matchday.verify

    assert matchday.agent is not None
    assert matchday.api is not None
    assert matchday.data is not None
    assert matchday.facts is not None
    assert matchday.index is not None
    assert matchday.mcp_server is not None
    assert matchday.tracking is not None
    assert matchday.verify is not None
