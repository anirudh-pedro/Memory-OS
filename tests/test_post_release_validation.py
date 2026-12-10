import io
import os
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


# ── Task 1: LLM Model Configuration & Fallback Caching ────────────────────────

def test_llm_defaults_and_unavailable_model_fallback(monkeypatch):
    import core.llm as llm
    from infrastructure.config import DEFAULTS

    assert llm.DEFAULT_GROQ_MODEL == "openai/gpt-oss-120b"
    assert DEFAULTS["groq"]["model"] == "openai/gpt-oss-120b"
    assert "llama-3.3-70b-versatile" not in llm.VALID_GROQ_FALLBACK_MODELS
    assert "llama-3.1-8b-instant" not in llm.VALID_GROQ_FALLBACK_MODELS

    llm._unavailable_models.clear()
    monkeypatch.setenv("GROQ_API_KEY", "gsk_dummy_key_for_unit_test")
    monkeypatch.setenv("GROQ_MODEL", "llama-3.3-70b-versatile")

    calls = []

    def fake_create(model, messages, temperature=0.0):
        calls.append(model)
        if model == "llama-3.3-70b-versatile":
            raise RuntimeError("Error code: 404 - model_not_found")
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content="Answer from fallback"))]
        )

    mock_client = MagicMock()
    mock_client.chat.completions.create.side_effect = fake_create

    with patch("core.llm.get_groq_client_and_key", return_value=(mock_client, "gsk_dummy")):
        ans1 = llm.query_llm_with_retry([{"role": "user", "content": "hi"}])
        assert ans1 == "Answer from fallback"
        assert calls == ["llama-3.3-70b-versatile", "openai/gpt-oss-120b"]

        # Second call skips the cached unavailable model immediately
        calls.clear()
        ans2 = llm.query_llm_with_retry([{"role": "user", "content": "hi again"}])
        assert ans2 == "Answer from fallback"
        assert calls == ["openai/gpt-oss-120b"]

    llm._unavailable_models.clear()


# ── Task 2: Clean Empty Workspace Initialization ──────────────────────────────

def test_clean_empty_workspace_init_has_zero_preexisting_data(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("MEMORY_OS_DB_PATH", raising=False)
    monkeypatch.delenv("MEMORY_OS_QDRANT_PATH", raising=False)
    monkeypatch.delenv("MEMORY_OS_NEO4J_PATH", raising=False)

    # Mock stdin answers: neo4j_pw, groq_key, composio_key, skip connectors ('n'), skip warm model ('n')
    answers = iter(["neo_pw_test", "gsk_test_dummy", "comp_test_dummy", "n", "n"])
    monkeypatch.setattr("cli.commands.init.get_input", lambda *a, **kw: next(answers))

    with patch("cli.commands.init.check_docker", return_value=(True, "Running")), \
         patch("cli.commands.init.check_neo4j", return_value=(True, "Healthy")), \
         patch("cli.commands.init.check_qdrant", return_value=(True, "Compatible")), \
         patch("cli.commands.init.ComposeManager") as mock_cm, \
         patch("cli.commands.init.run_all_checks", return_value=[("Python", True, "3.12.7")]):
        mock_cm.return_value.up.return_value = True
        from cli.commands.init import execute as init_execute
        init_execute(SimpleNamespace())

    import storage.db as sdb
    assert (tmp_path / "config.toml").exists()
    assert (tmp_path / "workspaces" / "default" / "workspace.db").exists()
    assert sdb.get_repo_count() == 0
    assert sdb.get_repository_document_count() == 0
    assert sdb.get_email_count() == 0
    assert sdb.get_document_chunk_count() == 0


# ── Task 3: OAuth & Connector Status Distinction ──────────────────────────────

def test_init_oauth_distinguishes_connected_timeout_and_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MEMORY_OS_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("COMPOSIO_OAUTH_TIMEOUT", "5")

    answers = iter(["neo_pw", "gsk_dummy", "comp_dummy", "y", "y", "y", "n"])
    monkeypatch.setattr("cli.commands.init.get_input", lambda *a, **kw: next(answers))

    mock_session = MagicMock()
    # GitHub already active; Gmail and Notion inactive
    mock_session.toolkits.return_value = SimpleNamespace(
        items=[
            SimpleNamespace(slug="github", connection=SimpleNamespace(is_active=True)),
            SimpleNamespace(slug="gmail", connection=SimpleNamespace(is_active=False)),
            SimpleNamespace(slug="notion", connection=SimpleNamespace(is_active=False)),
        ]
    )

    gmail_req = MagicMock(redirect_url="https://auth.example/gmail")
    gmail_req.wait_for_connection.side_effect = TimeoutError("timed out waiting")
    notion_req = MagicMock(redirect_url="https://auth.example/notion")
    notion_req.wait_for_connection.side_effect = RuntimeError("oauth rejected")

    mock_session.authorize.side_effect = lambda slug: gmail_req if slug == "gmail" else notion_req
    mock_composio = MagicMock()
    mock_composio.create.return_value = mock_session

    with patch("cli.commands.init.check_docker", return_value=(True, "Running")), \
         patch("cli.commands.init.check_neo4j", return_value=(True, "Healthy")), \
         patch("cli.commands.init.check_qdrant", return_value=(True, "Compatible")), \
         patch("cli.commands.init.ComposeManager"), \
         patch("cli.commands.init.run_all_checks", return_value=[]), \
         patch("composio.Composio", return_value=mock_composio), \
         patch("infrastructure.health.check_connector", side_effect=lambda s: (True, "Connected") if s == "gmail" else (False, "Not connected")):
        from cli.commands.init import execute as init_execute
        init_execute(SimpleNamespace())

    out = capsys.readouterr().out
    assert "GitHub: Already connected" in out
    assert "Gmail: Connected (verified)" in out
    assert "Notion: Verification failed" in out


# ── Task 4: Query Classification for GitHub & Project Variants ────────────────

@pytest.mark.parametrize("query,expected_classes", [
    ("Explain one project in GitHub", {"Repository Question", "Cross Repository Question"}),
    ("Tell me about my repositories", {"Cross Repository Question"}),
    ("What projects have I worked on?", {"Cross Repository Question"}),
    ("Explain my Bug-Tracker repository", {"Repository Question"}),
    ("Summarize one of my GitHub projects", {"Cross Repository Question"}),
])
def test_query_classification_github_project_variants(query, expected_classes):
    from core.context_builder import ContextBuilder
    from core.chat import classify_chat_intent, ChatIntent

    q_class = ContextBuilder.classify_query(query)
    assert q_class in expected_classes
    intent, _ = classify_chat_intent(query)
    assert intent == ChatIntent.PERSONAL_MEMORY


# ── Task 5: Email Source Formatting, Ordering & Citation Validation ───────────

def test_email_source_order_comma_subjects_and_confidence():
    from core.context_builder import ContextBuilder
    from core.llm import parse_rag_response

    builder = ContextBuilder()
    vector_results = [
        {
            "source_type": "email",
            "document_name": "Q4 Budget, Roadmap, & Hiring",
            "chunk_text": "We approved the Q4 budget.",
            "score": 0.92,
        },
        {
            "source_type": "email",
            "document_name": "Alpha Weekly Sync",
            "chunk_text": "Weekly sync notes.",
            "score": 0.45,
        },
    ]
    chunks, sources, repos, *_ = builder.build_context(
        "What was decided about the Q4 budget?",
        vector_results=vector_results,
        keyword_results=[],
        graph_results=[],
        query_class="Email Question",
    )
    assert sources == ["Email: Q4 Budget, Roadmap, & Hiring", "Email: Alpha Weekly Sync"]

    # Commas inside email subject must NOT split the cited source
    llm_output = (
        "Answer: The Q4 budget was approved.\n"
        "Sources: Email: Q4 Budget, Roadmap, & Hiring\n"
        "Repositories Used: None"
    )
    parsed = parse_rag_response(llm_output, fallback_sources=sources, fallback_repos=[])
    assert parsed["sources"] == ["Email: Q4 Budget, Roadmap, & Hiring"]
    assert parsed["confidence"] == 0.9

    # Empty / None citation calibrates confidence lower (<= 0.7)
    none_output = (
        "Answer: Something.\n"
        "Sources: None\n"
        "Repositories Used: None"
    )
    parsed_none = parse_rag_response(none_output, fallback_sources=[], fallback_repos=[])
    assert parsed_none["confidence"] <= 0.7


# ── Task 6: Credential Safety in Init Prompt & Sanitization ───────────────────

def test_init_get_input_masks_secret_default(monkeypatch, capsys):
    from cli.commands.init import get_input

    monkeypatch.setattr("sys.stdin", io.StringIO("\n"))
    result = get_input("Enter Groq API Key", secret=True, default="gsk_super_secret_value_123")
    captured = capsys.readouterr()
    assert result == "gsk_super_secret_value_123"
    assert "gsk_super_secret_value_123" not in captured.out
    assert "[configured]" in captured.out
