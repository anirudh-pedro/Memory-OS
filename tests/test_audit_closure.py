import logging
import os
import sqlite3
import zipfile
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


# ── MEM-027: Independent SQLite Connection Cleanup Tests (All 3 Functions) ────

def test_mem027_detect_tech_for_repo_closes_conn_on_error():
    from storage.tech_detector import detect_tech_for_repo

    fake_conn = MagicMock()
    fake_conn.cursor.return_value.execute.side_effect = sqlite3.OperationalError("simulated error")
    with patch("storage.tech_detector.get_repository_details", return_value={"description": "x"}), \
         patch("storage.tech_detector.get_connection", return_value=fake_conn):
        with pytest.raises(sqlite3.OperationalError):
            detect_tech_for_repo("demo")
    fake_conn.close.assert_called_once()


def test_mem027_detect_repo_in_query_closes_conn_on_error():
    from core.vector_store import detect_repo_in_query

    fake_conn = MagicMock()
    fake_conn.cursor.return_value.execute.side_effect = sqlite3.OperationalError("simulated error")
    with patch("storage.db.get_connection", return_value=fake_conn):
        with pytest.raises(sqlite3.OperationalError):
            detect_repo_in_query("tell me about demo")
    fake_conn.close.assert_called_once()


def test_mem027_inject_repository_summary_chunk_closes_conn_on_error(caplog):
    from core.llm import inject_repository_summary_chunk

    fake_conn = MagicMock()
    fake_conn.cursor.return_value.execute.side_effect = sqlite3.OperationalError("simulated error")
    chunks = [{"text": "existing", "score": 0.5, "type": "document"}]
    with patch("storage.db.get_connection", return_value=fake_conn), \
         caplog.at_level(logging.ERROR, logger="llm"):
        res = inject_repository_summary_chunk(chunks, "Cross Repository Question")
    fake_conn.close.assert_called_once()
    assert len(res) == 1


# ── MEM-005: Export Secret Sanitization & Deduplicated Archive Layout ─────────

def test_mem005_export_sanitizes_secrets_and_no_duplicates(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("MEMORY_OS_DB_PATH", raising=False)
    monkeypatch.delenv("MEMORY_OS_QDRANT_PATH", raising=False)
    monkeypatch.delenv("MEMORY_OS_NEO4J_PATH", raising=False)

    from infrastructure.workspace import ensure_workspace, get_profile_path
    from infrastructure.config import save_config, DEFAULTS
    from cli.commands.export import execute as export_execute

    ensure_workspace("default")
    cfg = dict(DEFAULTS)
    cfg["groq"] = {"api_key": "gsk_export_secret_abc", "model": "openai/gpt-oss-120b"}
    cfg["composio"] = {"api_key": "comp_export_secret_xyz", "user_id": "u-export"}
    cfg["neo4j"] = {**DEFAULTS["neo4j"], "password": "neo_export_secret_pw"}
    save_config(cfg)

    profile_dir = get_profile_path("default")
    (profile_dir / "workspace.db").write_bytes(b"SQLite format 3\x00")
    (profile_dir / "qdrant" / "meta.json").write_text("{}", encoding="utf-8")
    (profile_dir / "neo4j" / "store.db").write_text("neo", encoding="utf-8")

    out_zip = tmp_path / "exported.zip"
    export_execute(SimpleNamespace(file=str(out_zip), include_secrets=False))
    assert out_zip.exists()

    with zipfile.ZipFile(out_zip, "r") as zf:
        names = zf.namelist()
        assert len(names) == len(set(names))
        toml_text = zf.read("config.toml").decode("utf-8")
        assert "gsk_export_secret_abc" not in toml_text
        assert "comp_export_secret_xyz" not in toml_text
        assert "neo_export_secret_pw" not in toml_text
        assert "qdrant/meta.json" in names
        assert "neo4j/store.db" in names
        assert "workspace/qdrant/meta.json" not in names


# ── MEM-025: Empty Rebuild Custom Dimension & Connection Cleanup ──────────────

def test_mem025_empty_rebuild_custom_dim_and_conn_close(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_DB_PATH", str(tmp_path / "mem025.db"))
    monkeypatch.setenv("EMBEDDING_MODEL", "all-mpnet-base-v2")
    import storage.db as sdb
    sdb.init_db()

    from qdrant_client import QdrantClient
    from qdrant_client.http import models as qmodels
    import core.vector_store as vs

    mem_client = QdrantClient(":memory:")
    vs.init_qdrant_collection(mem_client, vector_size=384)
    mem_client.upsert(
        collection_name=vs.COLLECTION_NAME,
        points=[qmodels.PointStruct(id=1, vector=[0.1] * 384, payload={"chunk_text": "old"})],
    )

    with patch("core.vector_store.get_qdrant_client", return_value=mem_client):
        res = vs.run_reindexing(repo_names=None)
    assert res["chunks"] == 0
    assert res["dimension"] == 768
    info = mem_client.get_collection(vs.COLLECTION_NAME)
    assert info.config.params.vectors.size == 768
    assert info.points_count == 0

    # Verify incremental chunk query closes SQLite connection on error
    fake_conn = MagicMock()
    fake_conn.cursor.return_value.execute.side_effect = sqlite3.OperationalError("chunk query boom")
    with patch("core.vector_store.generate_and_save_chunks"), \
         patch("core.vector_store.get_qdrant_client", return_value=None), \
         patch("storage.db.get_connection", return_value=fake_conn):
        with pytest.raises(sqlite3.OperationalError):
            vs.run_reindexing(repo_names=["demo"])
    fake_conn.close.assert_called_once()


# ── MEM-026: Explicit Profile Isolation Over Env Vars ─────────────────────────

def test_mem026_explicit_profile_ignores_env_override(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_WORKSPACE", str(tmp_path))
    monkeypatch.setenv("MEMORY_OS_DB_PATH", str(tmp_path / "override.db"))
    monkeypatch.setenv("MEMORY_OS_QDRANT_PATH", str(tmp_path / "override_qdrant"))
    monkeypatch.setenv("MEMORY_OS_NEO4J_PATH", str(tmp_path / "override_neo4j"))

    from infrastructure.workspace import get_db_path, get_qdrant_path, get_neo4j_path

    # profile=None uses env overrides
    assert str(get_db_path()) == str(tmp_path / "override.db")
    assert str(get_qdrant_path()) == str(tmp_path / "override_qdrant")
    assert str(get_neo4j_path()) == str(tmp_path / "override_neo4j")

    # Explicit profile ignores env overrides and resolves to profile's own directory
    assert get_db_path("profile_b") == tmp_path / "workspaces" / "profile_b" / "workspace.db"
    assert get_qdrant_path("profile_b") == tmp_path / "workspaces" / "profile_b" / "qdrant"
    assert get_neo4j_path("profile_b") == tmp_path / "workspaces" / "profile_b" / "neo4j"
