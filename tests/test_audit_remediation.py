import io
import os
import stat
import sqlite3
import zipfile
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest


# ── MEM-007 (FLAW-01): SQLite Incremental Chunking Deadlock ───────────────────

def test_incremental_chunking_no_deadlock(tmp_path, monkeypatch):
    db_file = tmp_path / "chunker.db"
    monkeypatch.setenv("MEMORY_OS_DB_PATH", str(db_file))

    import storage.db as sdb
    orig_raw = sdb._raw_connect

    def fast_raw(p):
        c = orig_raw(p)
        c.execute("PRAGMA busy_timeout=100;")
        return c

    monkeypatch.setattr(sdb, "_raw_connect", fast_raw)
    sdb.init_db()

    from models.memory import Repository, RepositoryDocument, Email
    sdb.insert_repository(Repository("demo", "desc", "Python", "public", 1, 0, 0, "main", "2026-01-01", "http://x"))
    sdb.insert_repository_document(RepositoryDocument("demo", "README.md", "hello world " * 20, "github", "2026-01-01"))
    sdb.insert_email(Email("msg-1", "Test Subject", "a@b.com", "Email snippet body", "2026-01-01T00:00:00Z"))

    from core.chunker import generate_and_save_chunks
    generate_and_save_chunks(["demo"])
    generate_and_save_chunks(["__emails__"])

    chunks = sdb.get_all_document_chunks()
    assert any(c["repository_name"] == "demo" for c in chunks)
    assert any(c["source_type"] == "email" for c in chunks)


# ── MEM-008 & MEM-011 (FLAW-02 & FLAW-08): Workspace Isolation & Qdrant Path ──

def test_workspace_switch_updates_env_and_qdrant_path(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_WORKSPACE", str(tmp_path))
    monkeypatch.delenv("QDRANT_URL", raising=False)
    monkeypatch.delenv("MEMORY_OS_DB_PATH", raising=False)
    monkeypatch.delenv("MEMORY_OS_QDRANT_PATH", raising=False)
    monkeypatch.delenv("MEMORY_OS_NEO4J_PATH", raising=False)

    from infrastructure.workspace import ensure_workspace, create_profile
    from infrastructure.config import load_config, save_config, DEFAULTS
    from cli.commands.workspace import execute as ws_execute

    ensure_workspace("default")
    save_config(dict(DEFAULTS))
    create_profile("work")

    load_config()
    assert os.environ["MEMORY_OS_DB_PATH"].endswith(os.path.join("default", "workspace.db"))
    assert os.environ["MEMORY_OS_QDRANT_PATH"].endswith(os.path.join("default", "qdrant"))

    ws_execute(SimpleNamespace(workspace_action="switch", name="work"))
    load_config()
    assert os.environ["MEMORY_OS_DB_PATH"].endswith(os.path.join("work", "workspace.db"))
    assert os.environ["MEMORY_OS_QDRANT_PATH"].endswith(os.path.join("work", "qdrant"))

    import core.vector_store as vs
    monkeypatch.delenv("QDRANT_URL", raising=False)
    vs.close_qdrant_client()
    with patch("core.vector_store.QdrantClient") as mock_qc:
        vs.get_qdrant_client()
        mock_qc.assert_called_once()
        assert mock_qc.call_args.kwargs["path"].endswith(os.path.join("work", "qdrant"))
    vs.close_qdrant_client()


# ── MEM-004 (FLAW-03): GraphStore Cypher Validation & Connection Cleanup ──────

def test_graph_cypher_identifier_validation_and_cleanup(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_DB_PATH", str(tmp_path / "graph.db"))
    from storage.graph import GraphStore
    GraphStore.reset()
    with patch("storage.graph.GraphDatabase.driver", side_effect=RuntimeError("offline")):
        g = GraphStore(force_reconnect=True)
    assert g.is_fallback is True

    with pytest.raises(ValueError, match="Invalid Cypher"):
        g.insert_node("1", "Repo {id:'x'}) DETACH DELETE (n) //", "bad")
    with pytest.raises(ValueError, match="Invalid Cypher"):
        g.insert_relationship("r1", "1", "Repository", "2", "Technology", "USES; MATCH (n)")
    with pytest.raises(ValueError, match="Invalid Cypher"):
        g.get_node_relationships("Repository:Evil", "demo")

    # Verify SQLite connection is closed even if cursor.execute raises
    fake_conn = MagicMock()
    fake_conn.cursor.return_value.execute.side_effect = sqlite3.OperationalError("boom")
    with patch("storage.graph.get_connection", return_value=fake_conn):
        with pytest.raises(sqlite3.OperationalError):
            g.lookup_relationships("demo")
    fake_conn.close.assert_called_once()


# ── MEM-009 (FLAW-04): Notion Identity, UTC Timestamps & Pagination ───────────

def test_notion_duplicate_titles_pagination_utc_and_archived(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_DB_PATH", str(tmp_path / "notion.db"))
    import storage.db as sdb
    sdb.init_db()

    page1 = {
        "id": "11111111-aaaa-bbbb-cccc-111111111111",
        "properties": {"title": {"title": [{"plain_text": "Meeting Notes"}]}},
        "last_edited_time": "2026-11-25T05:00:00Z",
    }
    page2 = {
        "id": "22222222-aaaa-bbbb-cccc-222222222222",
        "properties": {"title": {"title": [{"plain_text": "Meeting Notes"}]}},
        "last_edited_time": "2026-11-25T05:00:00Z",
    }
    archived_page = {
        "id": "33333333-aaaa-bbbb-cccc-333333333333",
        "properties": {"title": {"title": [{"plain_text": "Old Page"}]}},
        "last_edited_time": "2026-11-25T05:00:00Z",
        "archived": True,
    }

    mock_session = MagicMock()
    mock_session.toolkits.return_value = SimpleNamespace(
        items=[SimpleNamespace(slug="notion", connection=SimpleNamespace(is_active=True))]
    )

    def fake_execute(tool_slug, arguments):
        if tool_slug == "notion_search_notion_page":
            if not arguments.get("start_cursor"):
                return SimpleNamespace(error=None, data={"results": [page1, archived_page], "has_more": True, "next_cursor": "cur-2"})
            return SimpleNamespace(error=None, data={"results": [page2], "has_more": False, "next_cursor": None})
        if tool_slug == "notion_get_page_markdown":
            pid = arguments["page_id"]
            return SimpleNamespace(error=None, data={"markdown": f"Content for {pid}"})
        return SimpleNamespace(error="unknown", data=None)

    mock_session.execute.side_effect = fake_execute
    mock_composio = MagicMock()
    mock_composio.create.return_value = mock_session

    with patch("connectors.notion.Composio", return_value=mock_composio):
        from connectors.notion import sync_notion
        sync_notion()

    docs = sdb.get_all_documents()
    assert len(docs) == 2
    contents = {d["content"] for d in docs}
    assert f"Content for {page1['id']}" in contents
    assert f"Content for {page2['id']}" in contents


# ── MEM-010 & MEM-016 (FLAW-05 & FLAW-13): TUI Rebuild & check_python ─────────

def test_tui_rebuild_and_no_duplicate_check_python():
    import asyncio
    import cli.tui.app as tui_app
    from infrastructure.health import check_python as health_check_python

    assert tui_app.check_python is health_check_python

    panel = tui_app.SyncPanel()
    btn_all = MagicMock()
    btn_rebuild = MagicMock()
    log_widget = MagicMock()

    with patch("storage.db.clear_all") as mock_clear_db, \
         patch("core.vector_store.close_qdrant_client") as mock_close_q, \
         patch("core.vector_store.run_reindexing") as mock_reindex, \
         patch("storage.graph.GraphStore") as mock_graph_cls, \
         patch("connectors.registry.get_connector", return_value=None):
        asyncio.run(panel.execute_sync(True, btn_all, btn_rebuild, log_widget))
        mock_clear_db.assert_called_once()
        mock_close_q.assert_called_once()
        mock_graph_cls.return_value.clear_graph.assert_called_once()
        assert mock_reindex.call_count >= 1


# ── MEM-005 (FLAW-06): Backup Secret Sanitization & Safe Import ───────────────

def test_backup_sanitizes_secrets_and_import_restores_workspace_safely(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_WORKSPACE", str(tmp_path))
    from infrastructure.workspace import ensure_workspace, get_profile_path, get_backups_path
    from infrastructure.config import save_config, DEFAULTS

    ensure_workspace("default")
    cfg = dict(DEFAULTS)
    cfg["groq"] = {"api_key": "gsk_dummy_secret_12345", "model": "llama-3.3-70b-versatile"}
    cfg["composio"] = {"api_key": "comp_dummy_secret_67890", "user_id": "u1"}
    cfg["neo4j"] = {**DEFAULTS["neo4j"], "password": "super_secret_password"}
    save_config(cfg)

    profile_dir = get_profile_path("default")
    (profile_dir / "custom_note.txt").write_text("keep me", encoding="utf-8")
    (profile_dir / "workspace.db").write_bytes(b"SQLite format 3\x00")

    from cli.commands.backup import execute as backup_execute
    backup_execute(SimpleNamespace(include_logs=False, include_secrets=False))

    zips = list(get_backups_path().glob("backup_default_*.zip"))
    assert len(zips) == 1
    with zipfile.ZipFile(zips[0], "r") as zf:
        toml_text = zf.read("config.toml").decode("utf-8")
        assert "gsk_dummy_secret_12345" not in toml_text
        assert "comp_dummy_secret_67890" not in toml_text
        assert "super_secret_password" not in toml_text
        assert "workspace/custom_note.txt" in zf.namelist()
        assert "workspace/workspace.db" not in zf.namelist()

        # Inject malicious traversal and symlink entries into a copy for import test
        evil_zip = tmp_path / "evil.zip"
        with zipfile.ZipFile(evil_zip, "w") as ez:
            for item in zf.infolist():
                ez.writestr(item, zf.read(item.filename))
            ez.writestr("workspace/../../escape.txt", "pwned")
            sym = zipfile.ZipInfo("workspace/link.txt")
            sym.external_attr = (stat.S_IFLNK | 0o777) << 16
            ez.writestr(sym, "/etc/passwd")

    (profile_dir / "custom_note.txt").unlink()
    from cli.commands.import_cmd import execute as import_execute
    with patch("cli.commands.import_cmd.compose_stop"), \
         patch("cli.commands.import_cmd.compose_up", return_value=True), \
         patch("cli.commands.import_cmd.wait_for_services", return_value=True):
        import_execute(SimpleNamespace(file=str(evil_zip), yes=True))

    assert (profile_dir / "custom_note.txt").read_text(encoding="utf-8") == "keep me"
    assert not (tmp_path / "escape.txt").exists()
    assert not (profile_dir / "link.txt").exists()


# ── MEM-002, MEM-003, MEM-006 (FLAW-07): Embedder Multi-Model & Qdrant Dim ────

def test_embedder_multi_model_cache_and_qdrant_dimension(monkeypatch):
    from core.embedder import Embedder
    Embedder._models.clear()
    Embedder._model = None

    def fake_st(name, **kwargs):
        m = MagicMock()
        if "mpnet" in name:
            m.get_embedding_dimension.return_value = 768
        else:
            del m.get_embedding_dimension
            m.get_sentence_embedding_dimension.return_value = 384
        return m

    with patch("sentence_transformers.SentenceTransformer", side_effect=fake_st):
        e1 = Embedder("all-MiniLM-L6-v2")
        e2 = Embedder("all-mpnet-base-v2")
        assert e1.model is not e2.model
        assert e1.dimension() == 384
        assert e2.dimension() == 768
        assert e2.version() == "all-mpnet-base-v2-768"

    from qdrant_client import QdrantClient
    from core.vector_store import init_qdrant_collection
    client = QdrantClient(":memory:")
    init_qdrant_collection(client, vector_size=768)
    info = client.get_collection("memory_os")
    assert info.config.params.vectors.size == 768

    with pytest.raises(ValueError, match="dimension 768"):
        init_qdrant_collection(client, vector_size=384, force_recreate=False)


# ── MEM-012, MEM-013, MEM-014, MEM-015, MEM-017 ───────────────────────────────

def test_llm_default_model_matches_config():
    from core.llm import DEFAULT_GROQ_MODEL
    from infrastructure.config import DEFAULTS
    assert DEFAULT_GROQ_MODEL == DEFAULTS["groq"]["model"]


def test_github_file_filtering():
    from connectors.github import is_indexable_repo_file
    assert is_indexable_repo_file("src/app.py", size=1024) is True
    assert is_indexable_repo_file(".env", size=100) is False
    assert is_indexable_repo_file("certs/server.key", size=100) is False
    assert is_indexable_repo_file("node_modules/pkg/index.js", size=100) is False
    assert is_indexable_repo_file("assets/logo.png", size=100) is False
    assert is_indexable_repo_file("src/huge.py", size=500_000) is False


def test_gmail_nested_pagination(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_DB_PATH", str(tmp_path / "gmail.db"))
    import storage.db as sdb
    sdb.init_db()

    mock_session = MagicMock()
    mock_session.toolkits.return_value = SimpleNamespace(
        items=[SimpleNamespace(slug="gmail", connection=SimpleNamespace(is_active=True))]
    )

    def fake_execute(tool_slug, arguments):
        if not arguments.get("page_token"):
            return SimpleNamespace(
                error=None,
                data={"response_data": {"messages": [{"id": "m1", "subject": "S1", "sender": "a@b", "messageText": "hi", "messageTimestamp": "2026-01-01"}], "nextPageToken": "tok2"}}
            )
        return SimpleNamespace(
            error=None,
            data={"response_data": {"messages": [{"id": "m2", "subject": "S2", "sender": "c@d", "messageText": "yo", "messageTimestamp": "2026-01-02"}]}}
        )

    mock_session.execute.side_effect = fake_execute
    mock_composio = MagicMock()
    mock_composio.create.return_value = mock_session

    with patch("connectors.gmail.Composio", return_value=mock_composio):
        from connectors.gmail import sync_gmail
        sync_gmail()

    assert sdb.get_email_count() == 2


def test_source_specific_sync_scopes_reindex(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_DB_PATH", str(tmp_path / "sync.db"))
    from cli.commands.sync import execute as sync_execute

    with patch("cli.commands.sync.sync_gmail") as mock_gmail, \
         patch("cli.commands.sync.run_reindexing") as mock_reindex, \
         patch("cli.commands.sync.GraphStore") as mock_graph:
        sync_execute(SimpleNamespace(rebuild=False, source="gmail"))
        mock_gmail.assert_called_once()
        mock_reindex.assert_called_once_with(repo_names=["__emails__"])
        mock_graph.return_value.extract_and_sync_graph.assert_called_once_with(repo_names=["__emails__"])


def test_semantic_search_logs_warning_on_failure(caplog):
    import logging
    from core.vector_store import run_semantic_search
    with patch("core.vector_store.Embedder") as mock_emb, \
         patch("core.vector_store.get_qdrant_client", side_effect=RuntimeError("qdrant down")), \
         caplog.at_level(logging.WARNING, logger="vector_store"):
        mock_emb.return_value.embed_query.return_value = [0.1] * 384
        res = run_semantic_search("hello")
        assert res == []
        assert "Semantic search failed" in caplog.text


def test_malformed_import_preserves_existing_data(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_WORKSPACE", str(tmp_path))
    from infrastructure.workspace import ensure_workspace, get_profile_path
    ensure_workspace("default")
    profile_dir = get_profile_path("default")
    db_file = profile_dir / "workspace.db"
    db_file.write_bytes(b"existing-db-bytes")

    bad_zip = tmp_path / "corrupt.zip"
    bad_zip.write_bytes(b"not-a-valid-zip-archive")

    from cli.commands.import_cmd import execute as import_execute
    with pytest.raises(SystemExit) as exc:
        import_execute(SimpleNamespace(file=str(bad_zip), yes=True))
    assert exc.value.code == 1
    assert db_file.read_bytes() == b"existing-db-bytes"


def test_interrupted_backup_leaves_no_partial_archive(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_WORKSPACE", str(tmp_path))
    from infrastructure.workspace import ensure_workspace, get_backups_path
    ensure_workspace("default")

    from cli.commands.backup import execute as backup_execute
    with patch("cli.commands.backup.zipfile.ZipFile", side_effect=KeyboardInterrupt()), \
         pytest.raises(SystemExit) as exc:
        backup_execute(SimpleNamespace(include_logs=False, include_secrets=False))
    assert exc.value.code == 1
    backups_dir = get_backups_path()
    assert list(backups_dir.glob("*.zip")) == []
    assert list(backups_dir.glob("*.tmp")) == []


def test_run_reindexing_empty_rebuild_clears_qdrant(tmp_path, monkeypatch):
    monkeypatch.setenv("MEMORY_OS_DB_PATH", str(tmp_path / "empty_rebuild.db"))
    import storage.db as sdb
    sdb.init_db()

    from qdrant_client import QdrantClient
    from qdrant_client.http import models as qmodels
    import core.vector_store as vs

    mem_client = QdrantClient(":memory:")
    vs.init_qdrant_collection(mem_client, vector_size=384)
    mem_client.upsert(
        collection_name=vs.COLLECTION_NAME,
        points=[qmodels.PointStruct(id=999, vector=[0.1] * 384, payload={"chunk_text": "stale"})],
    )
    assert mem_client.get_collection(vs.COLLECTION_NAME).points_count == 1

    with patch("core.vector_store.get_qdrant_client", return_value=mem_client):
        res = vs.run_reindexing(repo_names=None)
    assert res["chunks"] == 0
    assert mem_client.get_collection(vs.COLLECTION_NAME).points_count == 0


def test_tech_detector_closes_connection_on_error():
    from storage.tech_detector import detect_tech_for_repo
    fake_conn = MagicMock()
    fake_conn.cursor.return_value.execute.side_effect = sqlite3.OperationalError("boom")
    with patch("storage.tech_detector.get_repository_details", return_value={"description": "x"}), \
         patch("storage.tech_detector.get_connection", return_value=fake_conn):
        with pytest.raises(sqlite3.OperationalError):
            detect_tech_for_repo("demo")
    fake_conn.close.assert_called_once()

