# Memory-OS Fix Log (FIX_LOG.md)

Chronological record of **27 total verified bug remediations** (**24 original tracked bugs** `FIX-001`–`FIX-024` + **3 newly discovered bugs** `FIX-025`–`FIX-027`), regression tests, and verification outcomes.

---

## Remediation Index

| Fix ID | Bug ID | Summary | Affected Files | Status |
| :--- | :--- | :--- | :--- | :--- |
| **FIX-001** | MEM-001 | Correct `_check_db_for_repo` query to `repositories.repo_name` | `core/chat.py` | Verified |
| **FIX-002** | MEM-002 | Dynamic vector dimensions & mismatch guard in `init_qdrant_collection` | `core/vector_store.py` | Verified |
| **FIX-003** | MEM-003 | Per-model caching (`_models`) and dynamic `dimension()`/`version()` in `Embedder` | `core/embedder.py` | Verified |
| **FIX-004** | MEM-004 | Cypher identifier validation (`_validate_identifier`) & safe SQLite connection cleanup | `storage/graph.py` | Verified |
| **FIX-005** | MEM-005 | Backup secret sanitization, deduplication, and Zip Slip + symlink-safe `workspace/` import | `cli/commands/backup.py`, `cli/commands/import_cmd.py`, `cli/parser.py` | Verified |
| **FIX-006** | MEM-006 | Prefer `get_embedding_dimension()` over deprecated API in `Embedder` | `core/embedder.py` | Verified |
| **FIX-007** | MEM-007 | Reuse active SQLite transaction connection in incremental `generate_and_save_chunks` | `core/chunker.py`, `storage/db.py` | Verified |
| **FIX-008** | MEM-008 | Sync `active_workspace` & `config.toml`; update managed workspace env paths on switch | `infrastructure/config.py`, `cli/commands/workspace.py` | Verified |
| **FIX-009** | MEM-009 | Notion `page_id` identity, UTC timestamp comparison, cursor pagination, skip archived | `connectors/notion.py` | Verified |
| **FIX-010** | MEM-010 | Implement `rebuild=True` in TUI `SyncPanel.execute_sync` & wrap `ThreadPoolExecutor`s | `cli/tui/app.py` | Verified |
| **FIX-011** | MEM-011 | Export `MEMORY_OS_QDRANT_PATH` & `MEMORY_OS_NEO4J_PATH` and use workspace path fallback | `infrastructure/config.py`, `core/vector_store.py` | Verified |
| **FIX-012** | MEM-012 | Centralize `DEFAULT_GROQ_MODEL` in `core/llm.py` (later updated to `openai/gpt-oss-120b` in `FIX-019`) | `core/llm.py`, `infrastructure/config.py` | Verified |
| **FIX-013** | MEM-013 | Bounded, secret-safe GitHub tree discovery (`is_indexable_repo_file`) | `connectors/github.py` | Verified |
| **FIX-014** | MEM-014 | Unwrap nested `response_data` for Gmail `nextPageToken` pagination | `connectors/gmail.py` | Verified |
| **FIX-015** | MEM-015 | Scope `run_reindexing` and `extract_and_sync_graph` by `--source` | `cli/commands/sync.py` | Verified |
| **FIX-016** | MEM-016 | Remove duplicate `check_python` redefinition in `cli/tui/app.py` | `cli/tui/app.py` | Verified |
| **FIX-017** | MEM-017 | Log warning on `run_semantic_search` Qdrant failures | `core/vector_store.py` | Verified |
| **FIX-018** | MEM-018 | Update `AUDIT_REPORT.md`, `BUGS.md`, `FIX_LOG.md`, and `production_readiness_audit.md` | Docs | Verified |
| **FIX-019** | MEM-019 | Replace deprecated Groq models with `openai/gpt-oss-120b` & cache unavailable models | `core/llm.py`, `infrastructure/config.py`, `cli/tui/app.py` | Verified |
| **FIX-020** | MEM-020 | Validate genuinely empty workspace `init` flow and document fresh-install procedure | `tests/test_post_release_validation.py`, `AUDIT_REPORT.md` | Verified |
| **FIX-021** | MEM-021 | Pre-check active OAuth connectors, 120s timeout, and distinguish connected/pending/failed | `cli/commands/init.py` | Verified |
| **FIX-022** | MEM-022 | Detect singular & plural GitHub/project/repo queries in `ContextBuilder.classify_query` | `core/context_builder.py` | Verified |
| **FIX-023** | MEM-023 | Preserve source relevance order, prevent comma-subject splitting, calibrate confidence | `core/context_builder.py`, `core/llm.py` | Verified |
| **FIX-024** | MEM-024 | Mask `secret=True` defaults as `[configured]` in `init.get_input` | `cli/commands/init.py` | Verified |
| **FIX-025** | MEM-025 | Clear Qdrant on empty full rebuild, return dynamic dimension, close `conn` in `finally` | `core/vector_store.py` | Verified |
| **FIX-026** | MEM-026 | Scope `MEMORY_OS_DB_PATH` to `profile is None` in `get_db_path`; call `get_db_path()` in `status.py` | `infrastructure/workspace.py`, `cli/commands/status.py` | Verified |
| **FIX-027** | MEM-027 | Wrap `get_connection()` in `try...finally: conn.close()` in `tech_detector`, `vector_store`, `llm` | `storage/tech_detector.py`, `core/vector_store.py`, `core/llm.py` | Verified |

---

## Verification Details (2026-12-10)

- **Focused Regression Suites**: `tests/test_audit_remediation.py` (16/16 passed), `tests/test_post_release_validation.py` (10/10 passed), and `tests/test_audit_closure.py` (6/6 passed).
- **Full Verification Suite (`pytest -q`)**: **218 passed, 1 warning in 159.41s (0:02:39)** (exit code `0`).
- **Package Build**: `pip wheel --no-deps .` built `cli_memory_os-0.1.20-py3-none-any.whl` (62 entries, `storage/schema.sql` included, no secrets bundled).
- **CLI Smoke Test**: `python main.py --help` and `python main.py version` exited `0` (`Memory-OS 0.1.20`).
