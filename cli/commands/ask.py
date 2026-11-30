"""
Command: memory-os ask

Queries the RAG pipeline with a question.
"""

import sys
import json
import time
import sqlite3
from typing import Optional
from core.llm import run_hybrid_rag
from core.chat import ConversationSession, orchestrate_chat
from storage.db import init_db


def _load_cli_session() -> ConversationSession:
    """Load recent transient CLI session history from cache if available."""
    session = ConversationSession()
    try:
        from infrastructure.workspace import get_workspace_root
        cache_file = get_workspace_root() / "cache" / "cli_session.json"
        if cache_file.exists():
            data = json.loads(cache_file.read_text(encoding="utf-8"))
            mtime = cache_file.stat().st_mtime
            if time.time() - mtime < 3600:
                session.turns = data.get("turns", [])
    except Exception:
        pass
    return session


def _save_cli_session(session: ConversationSession) -> None:
    """Save transient CLI session history to cache."""
    try:
        from infrastructure.workspace import get_workspace_root
        cache_dir = get_workspace_root() / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_file = cache_dir / "cli_session.json"
        cache_file.write_text(json.dumps({"turns": session.turns}), encoding="utf-8")
    except Exception:
        pass


def run_and_print_ask(query: str, session: Optional[ConversationSession] = None):
    """Run unified chat orchestration pipeline and print the structured result."""
    if session is None:
        session = _load_cli_session()

    rag_res = orchestrate_chat(query, session=session, rag_fn=run_hybrid_rag)
    _save_cli_session(session)
    mode = rag_res.get("mode", "rag")
    sources = rag_res.get("sources", [])
    repos = rag_res.get("repositories", [])
    confidence = rag_res.get("confidence", 0.0)

    print("========================================")
    print("ANSWER")
    print("========================================")
    print(rag_res["answer"])

    if bool(sources) or bool(repos):
        print("\n========================================")
        print("SOURCES")
        print("========================================")
        if sources:
            for s in sources:
                print(f"- {s}")
        else:
            print("None")
        print("\n========================================")
        print("REPOSITORIES USED")
        print("========================================")
        if repos:
            for r in repos:
                print(f"- {r}")
        else:
            print("None")
        print("\n========================================")
        print(f"Confidence: {confidence:.2f}")
        print("========================================")


def execute(args):
    """Run the ask command parser handler."""
    # Ensure database is initialized
    try:
        init_db()
    except sqlite3.OperationalError as e:
        print("----------------------------------")
        print("Workspace has not been initialized.")
        print("")
        print("Run:")
        print("memory-os init")
        print("----------------------------------")
        sys.exit(1)

    if not args.question:
        print("Usage: memory-os ask <question>")
        sys.exit(1)

    query = " ".join(args.question)
    
    try:
        run_and_print_ask(query)
    except Exception as e:
        print(f"❌ Error executing query: {e}")
        sys.exit(1)
