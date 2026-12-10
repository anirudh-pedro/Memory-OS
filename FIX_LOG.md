# Memory-OS Fix Log (FIX_LOG.md)

Chronological record of all code remediations, bug fixes, regression tests, and verification outcomes.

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
| **FIX-012** | MEM-012 | Centralize `DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"` in `core/llm.py` | `core/llm.py` | Verified |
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

---

## Verification Details (2026-11-25)

- **Focused Regression Suite**: `tests/test_audit_remediation.py` (14 tests covering `MEM-002`..`MEM-017`, malformed import preservation, and interrupted backup cleanup) — **14/14 passed**.
- **Existing Baseline**: `pytest -q` — **186 passed** (includes `MEM-001` regression test).
- **Post-Release Validation Suite (`tests/test_post_release_validation.py`)**: **10/10 passed** (`MEM-019`..`MEM-024`).
- **Full Post-Release Suite (`pytest -q`)**: **210 passed in 58.79s** (exit code `0`).
- **Package Build**: `pip wheel --no-deps .` built `cli_memory_os-0.1.19-py3-none-any.whl` (62 entries, `storage/schema.sql` included, no secrets bundled).
- **CLI Smoke Test**: `python main.py --help` and `python main.py version` exited `0`.
