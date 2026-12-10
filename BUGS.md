# Memory-OS Bug Register (BUGS.md)

Persistent bug register tracking **27 total verified bug records** (**24 original tracked bugs** `MEM-001`–`MEM-024` + **3 newly discovered bugs** `MEM-025`–`MEM-027`) across the Memory-OS repository.

---

## Bug Index

| Bug ID | Title | Severity | Validation Status | Status | Affected Files |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **MEM-001** | Silent Database Query Failure in `_check_db_for_repo` | **High** | Confirmed | Verified | `core/chat.py` |
| **MEM-002** | Hardcoded 384 Vector Dimension in `init_qdrant_collection` | **Medium** | Confirmed | Verified | `core/vector_store.py` |
| **MEM-003** | `Embedder` Class Cache Ignores Model Name & Dimension | **Medium** | Confirmed | Verified | `core/embedder.py` |
| **MEM-004** | Cypher String Interpolation Injection Risk & Connection Leaks in `GraphStore` | **High** | Confirmed | Verified | `storage/graph.py` |
| **MEM-005** | Backup/Import Asymmetry, Workspace Extraction & Plaintext Secret Exposure | **High** | Confirmed | Verified | `cli/commands/backup.py`, `cli/commands/import_cmd.py`, `cli/commands/export.py` |
| **MEM-006** | SentenceTransformer Dimension API Deprecation Warning | **Low** | Confirmed | Verified | `core/embedder.py` |
| **MEM-007** | SQLite Self-Deadlock in Incremental Chunking (`database is locked`) | **Critical** | Confirmed | Verified | `core/chunker.py`, `storage/db.py` |
| **MEM-008** | Workspace Profile Split-Brain (`active_workspace` vs `config.toml`) | **High** | Confirmed | Verified | `infrastructure/config.py`, `infrastructure/workspace.py`, `cli/commands/workspace.py` |
| **MEM-009** | Notion Connector Title Collisions, Timezone Skew & Missing Pagination | **High** | Confirmed | Verified | `connectors/notion.py` |
| **MEM-010** | TUI `Rebuild Index` Ignores `rebuild=True` & `ThreadPoolExecutor` Leaks | **High** | Confirmed | Verified | `cli/tui/app.py` |
| **MEM-011** | Qdrant Local Fallback Path & URL Export Conflict | **Medium** | Confirmed | Verified | `infrastructure/config.py`, `core/vector_store.py` |
| **MEM-012** | Default Groq Model Mismatch (`llm.py` vs `config.py`) | **Medium** | Confirmed | Verified | `core/llm.py`, `infrastructure/config.py` |
| **MEM-013** | GitHub Connector Limited to 6 Hardcoded Root Files | **Medium** | Confirmed | Verified | `connectors/github.py` |
| **MEM-014** | Gmail Connector `nextPageToken` Nesting Pagination Bug | **Medium** | Confirmed | Verified | `connectors/gmail.py` |
| **MEM-015** | Source-Specific `sync --source` Triggers Full Reindex & Graph Rebuild | **Medium** | Confirmed | Verified | `cli/commands/sync.py` |
| **MEM-016** | Duplicate `check_python` Definition in `cli/tui/app.py` | **Low** | Confirmed | Verified | `cli/tui/app.py` |
| **MEM-017** | Silent Exception Handling & Error Observability Gaps | **Low** | Confirmed | Verified | `core/vector_store.py`, `core/chat.py`, `cli/tui/app.py` |
| **MEM-018** | Stale & Misleading Audit/Architecture Documentation | **Low** | Confirmed | Verified | `AUDIT_REPORT.md`, `production_readiness_audit.md`, `BUGS.md`, `FIX_LOG.md` |
| **MEM-019** | Obsolete Groq Default/Fallback Models (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`) | **High** | Confirmed | Verified | `core/llm.py`, `infrastructure/config.py`, `cli/tui/app.py` |
| **MEM-020** | Unvalidated Clean Empty Workspace Initialization Path | **Medium** | Confirmed | Verified | `cli/commands/init.py`, `AUDIT_REPORT.md` |
| **MEM-021** | OAuth Timeout & Ambiguous Connector Status in `init` | **Medium** | Confirmed | Verified | `cli/commands/init.py` |
| **MEM-022** | Singular GitHub/Project Queries Classified as `General Knowledge Question` | **Medium** | Confirmed | Verified | `core/context_builder.py` |
| **MEM-023** | Email Source Ordering, Comma-Subject Splitting & Confidence Calibration | **Medium** | Confirmed | Verified | `core/context_builder.py`, `core/llm.py` |
| **MEM-024** | Plaintext API Key Echoed in `init` Default Prompt | **High** | Confirmed | Verified | `cli/commands/init.py` |
| **MEM-025** | `run_reindexing` Skips Qdrant Clear on Empty Full Rebuild & Hardcodes 384 | **Medium** | Confirmed | Verified | `core/vector_store.py` |
| **MEM-026** | `status` vs `get_db_path(profile)` Override Leak During Profile Switch | **High** | Confirmed | Verified | `infrastructure/workspace.py`, `cli/commands/status.py` |
| **MEM-027** | Unclosed SQLite Connections on Error in `tech_detector`, `vector_store`, `llm` | **Low** | Confirmed | Verified | `storage/tech_detector.py`, `core/vector_store.py`, `core/llm.py` |

---

## Detailed Bug Records

### MEM-001: Silent Database Query Failure in `_check_db_for_repo`
- **Unique ID**: `MEM-001`
- **Title**: Silent Database Query Failure in `_check_db_for_repo`
- **Severity**: High
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `core/chat.py` :: `_check_db_for_repo`
- **Reproduction Conditions**: Have a repository in SQLite `repositories` table with no Qdrant points; call `_check_db_for_repo("tell me about <repo>")`.
- **Expected Behavior**: Queries `SELECT repo_name FROM repositories WHERE repo_name IS NOT NULL` and closes connection in `finally`.
- **Actual Behavior**: Previously queried `SELECT name FROM repos`, raising `sqlite3.OperationalError` which was swallowed. (Fixed in working tree prior to this audit.)
- **Root Cause**: Legacy table/column name mismatch (`repos.name` vs `repositories.repo_name`).
- **User Impact**: Intent misrouting to `OUT_OF_SCOPE`.
- **Security / Data-Integrity Impact**: Connection leak on exception.
- **Proposed Solution**: Query `repositories.repo_name` with `try...finally: conn.close()`.
- **Regression Test**: `tests/test_conversational_chat.py::test_check_db_for_repo_finds_repo_in_sqlite_table`
- **Current Status**: Verified
- **Verification Results**: Passed in `pytest -q` (186 passed).

---

### MEM-002: Hardcoded 384 Vector Dimension in `init_qdrant_collection`
- **Unique ID**: `MEM-002`
- **Title**: Hardcoded 384 Vector Dimension in `init_qdrant_collection`
- **Severity**: Medium
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `core/vector_store.py` :: `init_qdrant_collection`, `run_reindexing`, `get_vector_index_stats`
- **Reproduction Conditions**: Configure a non-384-dim model (e.g. 768-dim) and call `init_qdrant_collection(client)`.
- **Expected Behavior**: Collection vector size dynamically matches `Embedder().dimension()` or explicit `vector_size`, without silently destroying an incompatible existing index without warning/handling.
- **Actual Behavior**: Hardcodes `if dim != 384:` and `size=384`.
- **Root Cause**: Literal `384` in `init_qdrant_collection` and `get_vector_index_stats`.
- **User Impact**: Breaks alternative embedding models.
- **Security / Data-Integrity Impact**: Dimension mismatch or unintended collection recreation.
- **Proposed Solution**: Accept `vector_size: int | None = None` defaulting to `Embedder().dimension()`, and handle dimension mismatch safely.
- **Regression Test**: Test `init_qdrant_collection` with custom vector sizes and model mismatch handling.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-003: `Embedder` Class Cache Ignores Model Name & Dimension
- **Unique ID**: `MEM-003`
- **Title**: `Embedder` Class Cache Ignores Model Name & Dimension
- **Severity**: Medium
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `core/embedder.py` :: `Embedder`
- **Reproduction Conditions**: Instantiate `Embedder("model-a")` then `Embedder("model-b")`; access `.model`, `.dimension()`, `.version()`.
- **Expected Behavior**: Per-model cache keyed by `model_name`, dynamic dimension, dynamic version string.
- **Actual Behavior**: Single `_model` class attribute returns `"model-a"` for `"model-b"`; `dimension()` returns `384`; `version()` returns `"all-MiniLM-L6-v2-384"`.
- **Root Cause**: Single class attribute `_model = None` and hardcoded return values.
- **User Impact**: Wrong model/dimension metadata when switching models.
- **Security / Data-Integrity Impact**: Risk of mixing incompatible vector spaces.
- **Proposed Solution**: Use `_models: dict[str, Any]` keyed by `self.model_name` and dynamic dimension/version methods.
- **Regression Test**: Unit test with two distinct mocked model names and dimensions.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-004: Cypher String Interpolation Injection Risk & Connection Leaks in `GraphStore`
- **Unique ID**: `MEM-004`
- **Title**: Cypher String Interpolation Injection Risk & Connection Leaks in `GraphStore`
- **Severity**: High
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `storage/graph.py` :: `insert_node`, `insert_relationship`, `lookup_relationships`, `get_node_relationships`, `extract_and_sync_graph`
- **Reproduction Conditions**: Pass a malicious label/rel_type containing Cypher syntax (e.g. `"Repo {id:'x'}) DETACH DELETE (n) //"`) to `insert_node` or `insert_relationship`; or trigger an error in SQLite fallback queries.
- **Expected Behavior**: Labels and relationship types validated against `^[A-Za-z_][A-Za-z0-9_]*$`; SQLite connections always closed via `try...finally` / context manager.
- **Actual Behavior**: Direct f-string interpolation into Cypher; `conn.close()` skipped on exception.
- **Root Cause**: Missing identifier validator and missing `finally` blocks around `get_connection()`.
- **User Impact**: Query corruption or connection leaks.
- **Security / Data-Integrity Impact**: Cypher injection risk in Neo4j mode.
- **Proposed Solution**: Add `_validate_identifier()` and wrap all SQLite connections in `get_db_connection()` or `try...finally`.
- **Regression Test**: Tests for invalid Cypher identifiers raising `ValueError` and SQLite connection cleanup on error.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-005: Backup/Import Asymmetry, Workspace Extraction & Plaintext Secret Exposure
- **Unique ID**: `MEM-005`
- **Title**: Backup/Import Asymmetry, Workspace Extraction & Plaintext Secret Exposure
- **Severity**: High
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `cli/commands/backup.py` :: `execute`, `cli/commands/import_cmd.py` :: `execute`, `cli/commands/export.py` :: `execute`, `cli/parser.py`
- **Reproduction Conditions**: Run `memory-os backup` with API keys in `config.toml`, then inspect archive; or run `memory-os import` on an archive containing `workspace/` files.
- **Expected Behavior**: Backups sanitize secrets by default (with opt-in `--include-secrets`), avoid duplicating `qdrant/` and `neo4j/` inside `workspace/`, and `import` safely extracts `workspace/` entries without Zip Slip or symlinks.
- **Actual Behavior**: `backup.py` writes plaintext secrets to `config.toml` and double-packs `qdrant/`/`neo4j/` under `workspace/`; `import_cmd.py` ignores `workspace/` entirely and does not check for symlink entries.
- **Root Cause**: Divergent implementations between `backup.py`, `export.py`, and `import_cmd.py`.
- **User Impact**: Data loss on restore; accidental credential exposure in backup zips.
- **Security / Data-Integrity Impact**: Plaintext API key/password leakage; potential symlink extraction risk.
- **Proposed Solution**: Share TOML sanitization helper, deduplicate archive layout, add `--include-secrets` to `backup`, and add Zip Slip + symlink-safe `workspace/` extraction in `import_cmd.py`.
- **Regression Test**: Round-trip backup/import test with dummy secrets and custom workspace files.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-006: SentenceTransformer Dimension API Deprecation Warning
- **Unique ID**: `MEM-006`
- **Title**: SentenceTransformer Dimension API Deprecation Warning
- **Severity**: Low
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `core/embedder.py` :: `Embedder.dimension`
- **Reproduction Conditions**: Call `Embedder().dimension()` with modern `sentence-transformers`.
- **Expected Behavior**: Prefers `get_embedding_dimension()`, falls back to `get_sentence_embedding_dimension()`, then 384.
- **Actual Behavior**: Hardcoded `return 384`.
- **Root Cause**: Hardcoded stub.
- **User Impact**: Incorrect dimension for non-384 models.
- **Security / Data-Integrity Impact**: None directly (covered by MEM-002/MEM-003).
- **Proposed Solution**: Implement dynamic dimension lookup preferring `get_embedding_dimension()`.
- **Regression Test**: Unit test verifying `get_embedding_dimension()` is preferred without warnings.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-007: SQLite Self-Deadlock in Incremental Chunking (`database is locked`)
- **Unique ID**: `MEM-007`
- **Title**: SQLite Self-Deadlock in Incremental Chunking (`database is locked`)
- **Severity**: Critical
- **Validation Status**: Confirmed (Reproduced: `sqlite3.OperationalError: database is locked`)
- **Affected Files & Functions**: `core/chunker.py` :: `generate_and_save_chunks`, `storage/db.py` :: `insert_document_chunks_batch`
- **Reproduction Conditions**: Call `generate_and_save_chunks(repo_names=["demo"])` or `generate_and_save_chunks(repo_names=["__emails__"])`.
- **Expected Behavior**: Incremental chunk deletion and batch insertion execute atomically without locking.
- **Actual Behavior**: Opens `with get_db_connection() as conn:`, executes `DELETE FROM document_chunks`, then calls `insert_document_chunks_batch()` which opens a second write connection while the first transaction is uncommitted—blocking for 30s and raising `OperationalError: database is locked`.
- **Root Cause**: Nested competing SQLite write connections in the same call stack.
- **User Impact**: Incremental chunking crashes every time.
- **Security / Data-Integrity Impact**: Blocks incremental indexing and risks partial state.
- **Proposed Solution**: Allow `insert_document_chunks_batch(chunks, conn=None)` to reuse the active transaction connection.
- **Regression Test**: Test `generate_and_save_chunks(repo_names=["demo"])` and `["__emails__"]` completes cleanly without lock errors.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-008: Workspace Profile Split-Brain (`active_workspace` vs `config.toml`)
- **Unique ID**: `MEM-008`
- **Title**: Workspace Profile Split-Brain (`active_workspace` vs `config.toml`)
- **Severity**: High
- **Validation Status**: Confirmed (Reproduced: `active_workspace`=`work`, `MEMORY_OS_DB_PATH`=`.../default/workspace.db`)
- **Affected Files & Functions**: `infrastructure/config.py` :: `load_config`, `_export_to_environ`; `infrastructure/workspace.py` :: `set_active_profile`; `cli/commands/workspace.py` :: `execute`
- **Reproduction Conditions**: Create profile `work`, run `memory-os workspace switch work`, call `load_config()`.
- **Expected Behavior**: All components (`MEMORY_OS_DB_PATH`, `MEMORY_OS_QDRANT_PATH`, `MEMORY_OS_NEO4J_PATH`, `config["active_profile"]`) resolve to `work`.
- **Actual Behavior**: `load_config()` reads `active_profile` from `config.toml` (`default`) and never updates `MEMORY_OS_DB_PATH` once set.
- **Root Cause**: Two uncoordinated sources of truth (`active_workspace` file vs `config.toml`) and write-once env export guard.
- **User Impact**: Switching profiles silently continues using `default` database.
- **Security / Data-Integrity Impact**: Cross-workspace data leakage / corruption.
- **Proposed Solution**: Synchronize `active_workspace` and `config.toml` on switch, have `load_config()` honor `get_active_profile()`, and update exported workspace paths on profile change.
- **Regression Test**: Test switching between two temp profiles and verifying DB/Qdrant/Neo4j paths isolate cleanly.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-009: Notion Connector Title Collisions, Timezone Skew & Missing Pagination
- **Unique ID**: `MEM-009`
- **Title**: Notion Connector Title Collisions, Timezone Skew & Missing Pagination
- **Severity**: High
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `connectors/notion.py` :: `sync_notion`
- **Reproduction Conditions**: Sync two Notion pages with identical titles; sync a page edited in a UTC+ timezone; or sync >100 pages.
- **Expected Behavior**: Pages are keyed by `page_id` (disambiguating duplicate titles), timestamps are compared in UTC, archived/trashed pages are skipped, and `next_cursor` pagination is followed.
- **Actual Behavior**: Keys by `file_name=title` (overwriting duplicates), compares naive local `datetime.now()` against UTC `last_edited_time`, ignores `archived`/`in_trash`, and fetches only 1 page of search results.
- **Root Cause**: Missing `page_id` tracking, naive timestamp formatting, and unpaginated `notion_search_notion_page` call.
- **User Impact**: Silent data loss (overwritten pages) and missed updates/pages.
- **Security / Data-Integrity Impact**: Data loss / stale index.
- **Proposed Solution**: Track `source = f"notion_page:{page_id}"`, disambiguate colliding titles, use UTC timestamps, skip archived/trashed pages, and paginate via `start_cursor`.
- **Regression Test**: Tests for duplicate titles, UTC vs naive timestamps, pagination, incremental update, and archived pages.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-010: TUI `Rebuild Index` Ignores `rebuild=True` & `ThreadPoolExecutor` Leaks
- **Unique ID**: `MEM-010`
- **Title**: TUI `Rebuild Index` Ignores `rebuild=True` & `ThreadPoolExecutor` Leaks
- **Severity**: High
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `cli/tui/app.py` :: `SyncPanel.execute_sync`, `ChatPanel`, `DoctorPanel`, `GraphPanel`, `SearchPanel`, `MonitorPanel`
- **Reproduction Conditions**: Click "Rebuild Index" in TUI `SyncPanel`; or run TUI with 10s polling in `GraphPanel`/`MonitorPanel`.
- **Expected Behavior**: `Rebuild Index` clears SQLite/Qdrant/Graph for the active workspace before re-syncing; executors are cleanly closed via `with` context managers.
- **Actual Behavior**: `execute_sync` accepts `rebuild: bool` but never checks it; `ThreadPoolExecutor` instances are created without `with` or `.shutdown()`.
- **Root Cause**: Missing `if rebuild:` branch and unclosed executor instances.
- **User Impact**: "Rebuild Index" fails to clear stale data; long-running TUI leaks threads.
- **Security / Data-Integrity Impact**: Stale/inconsistent index after rebuild.
- **Proposed Solution**: Handle `if rebuild:` in `execute_sync` and wrap all `ThreadPoolExecutor` usages in `with` statements.
- **Regression Test**: Test `SyncPanel.execute_sync(rebuild=True, ...)` clears DB/Qdrant/Graph and test executor cleanup.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-011: Qdrant Local Fallback Path & URL Export Conflict
- **Unique ID**: `MEM-011`
- **Title**: Qdrant Local Fallback Path & URL Export Conflict
- **Severity**: Medium
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `infrastructure/config.py` :: `_export_to_environ`, `core/vector_store.py` :: `get_qdrant_client`
- **Reproduction Conditions**: Run without Qdrant Docker server; `config.py` still exports `QDRANT_URL=http://localhost:6333` and never exports `MEMORY_OS_QDRANT_PATH`.
- **Expected Behavior**: `MEMORY_OS_QDRANT_PATH` points to the active workspace profile's `qdrant/` directory; embedded mode is predictable and never writes to CWD `./qdrant_storage` when workspace is configured.
- **Actual Behavior**: `QDRANT_URL` is always exported to `http://localhost:6333`; if unset, `get_qdrant_client()` defaults to relative `"qdrant_storage"` in CWD.
- **Root Cause**: Missing `MEMORY_OS_QDRANT_PATH` export in `config.py` and relative default in `vector_store.py`.
- **User Impact**: Vector writes to CWD or connection failures when Qdrant server is offline.
- **Security / Data-Integrity Impact**: Workspace isolation breach if CWD `./qdrant_storage` is shared across profiles.
- **Proposed Solution**: Export `MEMORY_OS_QDRANT_PATH` from `config.py` and resolve fallback path via `infrastructure.workspace.get_qdrant_path()` in `get_qdrant_client()`.
- **Regression Test**: Tests for server mode, embedded workspace path mode, and workspace isolation.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-012: Default Groq Model Mismatch (`llm.py` vs `config.py`)
- **Unique ID**: `MEM-012`
- **Title**: Default Groq Model Mismatch (`llm.py` vs `config.py`)
- **Severity**: Medium
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `core/llm.py` :: `query_llm_with_retry`, `stream_llm_with_retry`, `VALID_GROQ_FALLBACK_MODELS`; `infrastructure/config.py` :: `DEFAULTS`
- **Reproduction Conditions**: Call `query_llm_with_retry` without `GROQ_MODEL` env var set.
- **Expected Behavior**: Consistent default model across `config.py` and `core/llm.py`.
- **Actual Behavior**: `config.py` defaults to `"llama-3.3-70b-versatile"`, while `core/llm.py` defaults to `"openai/gpt-oss-120b"`.
- **Root Cause**: Unsynchronized hardcoded default strings.
- **User Impact**: Unexpected model selection if `config.py` wasn't loaded first.
- **Security / Data-Integrity Impact**: None.
- **Proposed Solution**: Centralize `DEFAULT_GROQ_MODEL = "llama-3.3-70b-versatile"` and use it consistently in `core/llm.py` and `infrastructure/config.py`.
- **Regression Test**: Tests verifying default model consistency and override precedence.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-013: GitHub Connector Limited to 6 Hardcoded Root Files
- **Unique ID**: `MEM-013`
- **Title**: GitHub Connector Limited to 6 Hardcoded Root Files
- **Severity**: Medium
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `connectors/github.py` :: `sync_github`
- **Reproduction Conditions**: Sync a repository whose code/docs live in `src/`, `docs/`, or `*.py`/`*.ts` files.
- **Expected Behavior**: Discovers repository tree (within configurable limits/exclusions for binary, huge, or secret files) while preserving incremental sync.
- **Actual Behavior**: Only checks `["README.md", "package.json", "requirements.txt", "pyproject.toml", "docker-compose.yml", "Dockerfile"]`.
- **Root Cause**: Hardcoded 6-item list without tree traversal.
- **User Impact**: Source code and nested docs are missing from personal knowledge retrieval.
- **Security / Data-Integrity Impact**: Must exclude secrets (`.env`, `*.pem`, `*.key`) and binary/huge files.
- **Proposed Solution**: Add safe tree discovery (`github_get_a_tree`) with extension allowlist, size limit, ignored dirs (`node_modules`, `.git`, `dist`), secret filename exclusion, and fallback to the 6 core files.
- **Regression Test**: Unit tests for tree discovery, secret/binary/size filtering, and incremental skip.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-014: Gmail Connector `nextPageToken` Nesting Pagination Bug
- **Unique ID**: `MEM-014`
- **Title**: Gmail Connector `nextPageToken` Nesting Pagination Bug
- **Severity**: Medium
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `connectors/gmail.py` :: `sync_gmail`
- **Reproduction Conditions**: Composio returns `nextPageToken` inside `resp.data["response_data"]["nextPageToken"]`.
- **Expected Behavior**: Pagination continues until `nextPageToken` is exhausted (or cap reached).
- **Actual Behavior**: Only checks `resp.data.get("nextPageToken")`, stopping after 20 emails.
- **Root Cause**: Asymmetric response unwrapping (`messages` checks `response_data`, `nextPageToken` does not).
- **User Impact**: Incomplete Gmail sync.
- **Security / Data-Integrity Impact**: Missing email memory.
- **Proposed Solution**: Unwrap `response_data` consistently for both `messages` and `nextPageToken` / `next_page_token`.
- **Regression Test**: Tests for multi-page nested `response_data`, empty pages, and missing token.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-015: Source-Specific `sync --source` Triggers Full Reindex & Graph Rebuild
- **Unique ID**: `MEM-015`
- **Title**: Source-Specific `sync --source` Triggers Full Reindex & Graph Rebuild
- **Severity**: Medium
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `cli/commands/sync.py` :: `execute`
- **Reproduction Conditions**: Run `memory-os sync --source gmail` or `--source notion`.
- **Expected Behavior**: Only reindexes and updates graph for the selected source (unless `--rebuild` is set).
- **Actual Behavior**: Calls `run_reindexing()` and `GraphStore().extract_and_sync_graph()` with `repo_names=None`, wiping and rebuilding all sources.
- **Root Cause**: `repo_names` not scoped to the selected `--source`.
- **User Impact**: Slow syncs and unnecessary re-embedding of unrelated sources.
- **Security / Data-Integrity Impact**: Unnecessary full-index churn.
- **Proposed Solution**: Scope `repo_names` for `gmail` (`["__emails__"]`), `notion` (`["Notion"]`), and `github` (repo names from DB excluding `"Notion"`).
- **Regression Test**: Test `sync --source gmail` only reindexes `["__emails__"]` and does not wipe GitHub/Notion chunks.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-016: Duplicate `check_python` Definition in `cli/tui/app.py`
- **Unique ID**: `MEM-016`
- **Title**: Duplicate `check_python` Definition in `cli/tui/app.py`
- **Severity**: Low
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `cli/tui/app.py` :: `check_python` (L903-908)
- **Reproduction Conditions**: Inspect `cli/tui/app.py` L28 and L903.
- **Expected Behavior**: Uses `infrastructure.health.check_python` directly.
- **Actual Behavior**: Local `check_python()` shadows the imported function.
- **Root Cause**: Leftover helper function.
- **User Impact**: None currently; maintenance hazard.
- **Security / Data-Integrity Impact**: None.
- **Proposed Solution**: Remove the redundant `check_python()` definition in `cli/tui/app.py`.
- **Regression Test**: Verify `cli.tui.app.check_python is infrastructure.health.check_python`.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-017: Silent Exception Handling & Error Observability Gaps
- **Unique ID**: `MEM-017`
- **Title**: Silent Exception Handling & Error Observability Gaps
- **Severity**: Low
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `core/vector_store.py` :: `run_semantic_search`, `core/chat.py` :: `_check_db_for_repo`, `cli/tui/app.py` :: `Sidebar.update_stats`
- **Reproduction Conditions**: Trigger a Qdrant or SQLite failure during search or sidebar refresh.
- **Expected Behavior**: Exceptions are logged at warning/error level (without secrets) and retrieval distinguishes technical failures from empty results where appropriate.
- **Actual Behavior**: Bare `except Exception: pass` or `return []` hides failures completely.
- **Root Cause**: Defensive catch-all blocks without logging.
- **User Impact**: Harder debugging; Qdrant outage looks like "0 results".
- **Security / Data-Integrity Impact**: Masked operational failures.
- **Proposed Solution**: Add structured `logger.warning`/`logger.error` logging (no secrets) in catch blocks and surface retrieval errors in diagnostics.
- **Regression Test**: Verify logger receives warning when Qdrant search raises an exception.
- **Current Status**: Verified
- **Verification Results**: Verified via regression test and full `pytest -q` suite.

---

### MEM-018: Stale & Misleading Audit/Architecture Documentation
- **Unique ID**: `MEM-018`
- **Title**: Stale & Misleading Audit/Architecture Documentation
- **Severity**: Low
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `production_readiness_audit.md`, `AUDIT_REPORT.md`, `BUGS.md`, `FIX_LOG.md`
- **Reproduction Conditions**: Compare `production_readiness_audit.md` and prior `AUDIT_REPORT.md` against actual codebase.
- **Expected Behavior**: Documentation accurately reflects real file paths, bug statuses, and verified test outcomes.
- **Actual Behavior**: `production_readiness_audit.md` referenced non-existent files (`core/rag.py`, `core/graph_store.py`, `core/ingest.py`, `models/schemas.py`, `cli/tui.py`); prior `AUDIT_REPORT.md` claimed MEM-002..006 were fixed when they were not.
- **Root Cause**: Documentation written ahead of or out of sync with code changes.
- **User Impact**: Misleading architectural guidance.
- **Security / Data-Integrity Impact**: False confidence in unpatched security/data-integrity issues.
- **Proposed Solution**: Update `AUDIT_REPORT.md`, `BUGS.md`, `FIX_LOG.md`, and add an accuracy note / fix references in `production_readiness_audit.md`.
- **Regression Test**: Verify all referenced file paths in `AUDIT_REPORT.md` and `BUGS.md` exist in the repository.
- **Current Status**: Verified
- **Verification Results**: Verified across `AUDIT_REPORT.md`, `BUGS.md`, `FIX_LOG.md`, and `FINAL_VERIFICATION_REPORT.md`.

---

### MEM-019: Obsolete Groq Default/Fallback Models (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`)
- **Unique ID**: `MEM-019`
- **Title**: Obsolete Groq Default/Fallback Models (`llama-3.3-70b-versatile`, `llama-3.1-8b-instant`)
- **Severity**: High
- **Validation Status**: Confirmed (live `client.models.list()` confirmed both removed)
- **Affected Files & Functions**: `core/llm.py` :: `DEFAULT_GROQ_MODEL`, `VALID_GROQ_FALLBACK_MODELS`, `_build_model_candidates`; `infrastructure/config.py` :: `DEFAULTS`; `cli/tui/app.py`
- **Proposed Solution**: Set default to `"openai/gpt-oss-120b"` and cache unavailable models in `_unavailable_models`.
- **Regression Test**: `tests/test_post_release_validation.py::test_llm_defaults_and_unavailable_model_fallback`
- **Current Status**: Verified

### MEM-020: Unvalidated Clean Empty Workspace Initialization Path
- **Unique ID**: `MEM-020`
- **Title**: Unvalidated Clean Empty Workspace Initialization Path
- **Severity**: Medium
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `cli/commands/init.py` :: `execute`, `AUDIT_REPORT.md`
- **Proposed Solution**: Test `init` on a genuinely empty `tmp_path` workspace and document the fresh-install procedure.
- **Regression Test**: `tests/test_post_release_validation.py::test_clean_empty_workspace_init_has_zero_preexisting_data`
- **Current Status**: Verified

### MEM-021: OAuth Timeout & Ambiguous Connector Status in `init`
- **Unique ID**: `MEM-021`
- **Title**: OAuth Timeout & Ambiguous Connector Status in `init`
- **Severity**: Medium
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `cli/commands/init.py` :: `execute` (Step 9)
- **Proposed Solution**: Pre-check active connections, increase default timeout to 120s, re-check `check_connector()` on timeout, and distinguish connected/pending/timed-out/failed states.
- **Regression Test**: `tests/test_post_release_validation.py::test_init_oauth_distinguishes_connected_timeout_and_failure`
- **Current Status**: Verified

### MEM-022: Singular GitHub/Project Queries Classified as `General Knowledge Question`
- **Unique ID**: `MEM-022`
- **Title**: Singular GitHub/Project Queries Classified as `General Knowledge Question`
- **Severity**: Medium
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `core/context_builder.py` :: `ContextBuilder.classify_query`, `core/chat.py` :: `classify_chat_intent`
- **Proposed Solution**: Add generic singular/plural repo/project/GitHub detection after follow-up resolution.
- **Regression Test**: `tests/test_post_release_validation.py::test_query_classification_github_project_variants`
- **Current Status**: Verified

### MEM-023: Email Source Ordering, Comma-Subject Splitting & Confidence Calibration
- **Unique ID**: `MEM-023`
- **Title**: Email Source Ordering, Comma-Subject Splitting & Confidence Calibration
- **Severity**: Medium
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `core/context_builder.py` :: `build_context`; `core/llm.py` :: `parse_rag_response`
- **Proposed Solution**: Preserve relevance order via `dict.fromkeys()`, match `fallback_sources` verbatim before splitting, and calibrate confidence `<= 0.7` when no sources are cited.
- **Regression Test**: `tests/test_post_release_validation.py::test_email_source_order_comma_subjects_and_confidence`
- **Current Status**: Verified

### MEM-024: Plaintext API Key Echoed in `init` Default Prompt
- **Unique ID**: `MEM-024`
- **Title**: Plaintext API Key Echoed in `init` Default Prompt
- **Severity**: High
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `cli/commands/init.py` :: `get_input`
- **Proposed Solution**: Display `[configured]` instead of plaintext default when `secret=True`.
- **Regression Test**: `tests/test_post_release_validation.py::test_init_get_input_masks_secret_default`
- **Current Status**: Verified

### MEM-025: `run_reindexing` Skips Qdrant Clear on Empty Full Rebuild & Hardcodes 384
- **Unique ID**: `MEM-025`
- **Title**: `run_reindexing` Skips Qdrant Clear on Empty Full Rebuild & Hardcodes 384
- **Severity**: Medium
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `core/vector_store.py` :: `run_reindexing`
- **Proposed Solution**: Clear Qdrant collection on `repo_names=None` even when `chunks` is empty, return `Embedder().dimension()`, and wrap `conn` in `try...finally`.
- **Regression Test**: `tests/test_audit_remediation.py::test_run_reindexing_empty_rebuild_clears_qdrant`
- **Current Status**: Verified

### MEM-026: `status` vs `get_db_path(profile)` Override Leak During Profile Switch
- **Unique ID**: `MEM-026`
- **Title**: `status` vs `get_db_path(profile)` Override Leak During Profile Switch
- **Severity**: High
- **Validation Status**: Confirmed (`test_export_import_flow` failed on Windows trying to unlink `default/workspace.db` during `test_exp_imp_p` import)
- **Affected Files & Functions**: `infrastructure/workspace.py` :: `get_db_path`, `cli/commands/status.py` :: `execute`
- **Proposed Solution**: Only apply `MEMORY_OS_DB_PATH` in `get_db_path(profile)` when `profile is None`, and call `get_db_path()` in `status.py`.
- **Regression Test**: `tests/test_v1_features.py::TestExportImportSubsystem::test_export_import_flow` & `tests/test_cli_integration.py::TestStatusCommand`
- **Current Status**: Verified

### MEM-027: Unclosed SQLite Connections on Error in `tech_detector`, `vector_store`, `llm`
- **Unique ID**: `MEM-027`
- **Title**: Unclosed SQLite Connections on Error in `tech_detector`, `vector_store`, `llm`
- **Severity**: Low
- **Validation Status**: Confirmed
- **Affected Files & Functions**: `storage/tech_detector.py` :: `detect_tech_for_repo`, `core/vector_store.py` :: `detect_repo_in_query`, `core/llm.py` :: `inject_repository_summary_chunk`
- **Proposed Solution**: Wrap `get_connection()` calls in `try...finally: conn.close()`.
- **Regression Test**: `tests/test_audit_remediation.py::test_tech_detector_closes_connection_on_error`
- **Current Status**: Verified
