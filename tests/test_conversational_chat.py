"""
tests.test_conversational_chat: Comprehensive regression test suite proving
Strict Personal-Memory-Only Answering in Memory-OS:

1. Greetings and thanks work without RAG.
2. Personal-memory questions invoke retrieval.
3. Empty retrieval never produces a general-knowledge answer.
4. Irrelevant retrieved documents are not treated as sufficient evidence.
5. Partially relevant documents produce an honest insufficient-information response.
6. Photosynthesis and other unrelated knowledge questions are rejected.
7. Personal questions about projects, emails, GitHub, and Notion still work when relevant evidence exists.
8. Follow-ups do not introduce unsupported facts.
9. CLI and TUI use the same orchestration rules.
10. LLM retries, fallbacks, and streaming cannot bypass the strict memory-only policy.
"""

import io
import sys
from unittest.mock import patch, MagicMock
import pytest

from core.chat import (
    ChatIntent,
    ConversationSession,
    classify_chat_intent,
    resolve_follow_up_query,
    orchestrate_chat,
    orchestrate_chat_stream,
    get_fallback_conversational_response,
    FALLBACK_GREETING,
    FALLBACK_THANKS,
    MEMORY_NOT_FOUND_MESSAGE,
    MEMORY_INSUFFICIENT_MESSAGE,
)
from cli.commands.ask import run_and_print_ask


class TestIntentClassification:
    """Test intent classification rules across various user query types."""

    def test_greetings_routing(self):
        queries = ["Hi", "Hello", "Hey", "Good morning", "good afternoon", "good evening", "hiya", "howdy", "Hello there!"]
        for q in queries:
            intent, diag = classify_chat_intent(q)
            assert intent in [ChatIntent.GREETING, ChatIntent.CASUAL], f"Expected GREETING for '{q}', got {intent}"

    def test_casual_conversation_routing(self):
        queries = [
            "How are you?",
            "how's it going",
            "Thanks",
            "Thank you very much",
            "Who are you?",
            "What can you do?",
            "Good job",
            "Goodbye"
        ]
        for q in queries:
            intent, diag = classify_chat_intent(q)
            assert intent in [ChatIntent.CASUAL, ChatIntent.GREETING], f"Expected CASUAL for '{q}', got {intent}"

    def test_personal_memory_routing_personal_keywords(self):
        queries = [
            "What did I work on recently?",
            "What did I do yesterday?",
            "Why did I choose PostgreSQL?",
            "What was the decision in that meeting?",
            "Show my projects",
            "What are my repositories?",
            "Find my code for authentication",
            "Check my emails from yesterday",
            "Show my commits in the branch",
            "What repositories use Python?",
            "Which projects use Docker?",
            "What did I discuss in my latest email?",
            "What is Memory-OS?",
        ]
        for q in queries:
            intent, diag = classify_chat_intent(q)
            assert intent in [ChatIntent.PERSONAL_MEMORY, ChatIntent.PERSONAL_KNOWLEDGE], f"Expected PERSONAL_MEMORY for '{q}', got {intent}"

    def test_short_queries_not_falsely_classified_as_greetings(self):
        # Explicit requirement: Do not classify every short message as a greeting.
        # "Why did I choose PostgreSQL?" is a personal-memory question.
        intent, _ = classify_chat_intent("Why did I choose PostgreSQL?")
        assert intent in [ChatIntent.PERSONAL_MEMORY, ChatIntent.PERSONAL_KNOWLEDGE]

        intent2, _ = classify_chat_intent("What did I do?")
        assert intent2 in [ChatIntent.PERSONAL_MEMORY, ChatIntent.PERSONAL_KNOWLEDGE]

    def test_follow_up_with_history(self):
        session = ConversationSession()
        session.add_user_message("What is Memory-OS?")
        session.add_assistant_message("Memory-OS is a grounded Personal Knowledge Operating System.")

        follow_ups = [
            "Explain that more simply",
            "explain this simply",
            "Can you elaborate on that?",
            "Tell me more about that",
            "Summarize that",
            "Why is that?",
            "What do you mean by that?"
        ]
        for q in follow_ups:
            intent, diag = classify_chat_intent(q, session=session)
            assert intent == ChatIntent.FOLLOW_UP, f"Expected FOLLOW_UP for '{q}', got {intent}"

    def test_follow_up_without_history_not_classified_as_follow_up(self):
        empty_session = ConversationSession()
        intent, _ = classify_chat_intent("Explain that more simply", session=empty_session)
        assert intent != ChatIntent.FOLLOW_UP

    def test_out_of_scope_knowledge_routing(self):
        queries = [
            "What is photosynthesis?",
            "Explain quantum physics",
            "How does quicksort work?",
            "Explain the difference between TCP and UDP",
            "Write a Python function to check palindromes",
            "What is the capital of France?",
            "Who was Napoleon?"
        ]
        for q in queries:
            intent, diag = classify_chat_intent(q)
            assert intent in [ChatIntent.OUT_OF_SCOPE, ChatIntent.GENERAL], f"Expected OUT_OF_SCOPE for '{q}', got {intent}"


class TestConversationSessionMemory:
    """Verify session memory preserves turns in-memory and keeps indexed data separate."""

    def test_session_turns_management(self):
        session = ConversationSession(max_turns=3)
        assert session.has_history() is False
        assert len(session.turns) == 0

        session.add_user_message("Hello")
        session.add_assistant_message("Hi! How can I help you with your memory?", mode="conversational")
        assert session.has_history() is True
        assert len(session.turns) == 2

        last_assistant = session.get_last_assistant_turn()
        assert last_assistant["role"] == "assistant"
        assert last_assistant["content"] == "Hi! How can I help you with your memory?"

        # Add more turns exceeding limit
        session.add_user_message("Question 2")
        session.add_assistant_message("Answer 2")
        session.add_user_message("Question 3")
        session.add_assistant_message("Answer 3")
        session.add_user_message("Question 4")
        session.add_assistant_message("Answer 4")

        # Bounded by max_turns * 2 messages (6 messages)
        assert len(session.turns) == 6
        assert session.turns[0]["content"] == "Question 2"

        # Clear session
        session.clear()
        assert len(session.turns) == 0
        assert session.has_history() is False

    def test_session_keeps_data_transient_no_db_persistence(self):
        session = ConversationSession()
        session.add_user_message("My secret transient question")
        session.add_assistant_message("Transient answer")
        
        assert len(session.turns) == 2
        assert not hasattr(session, "save")
        assert not hasattr(session, "persist")


class TestStrictPersonalMemoryPolicy:
    """10 Mandatory Regression Tests proving strict personal-memory-only answering."""

    # 1. Greetings and thanks work without RAG
    def test_1_greetings_and_thanks_work_without_rag(self):
        rag_mock = MagicMock()
        
        # Greeting
        res_hi = orchestrate_chat("Hi", rag_fn=rag_mock)
        assert res_hi["answer"] == "Hi! How can I help you with your memory?"
        assert res_hi["sources"] == []
        assert res_hi["repositories"] == []
        assert res_hi["confidence"] == 1.0
        rag_mock.assert_not_called()

        # Thanks
        res_thanks = orchestrate_chat("Thanks", rag_fn=rag_mock)
        assert res_thanks["answer"] == "You're welcome!"
        assert res_thanks["sources"] == []
        rag_mock.assert_not_called()

    # 2. Personal-memory questions invoke retrieval
    def test_2_personal_memory_questions_invoke_retrieval(self):
        rag_mock = MagicMock(return_value={
            "answer": "You discussed the Q3 roadmaps in your latest email.",
            "sources": ["Email: Q3 Roadmaps"],
            "repositories": [],
            "confidence": 0.95
        })

        res = orchestrate_chat("What did I discuss in my latest email?", rag_fn=rag_mock)
        rag_mock.assert_called_once_with("What did I discuss in my latest email?")
        assert res["mode"] == "rag"
        assert "Q3 roadmaps" in res["answer"]
        assert res["sources"] == ["Email: Q3 Roadmaps"]

    # 3. Empty retrieval never produces a general-knowledge answer
    def test_3_empty_retrieval_never_produces_general_knowledge(self):
        rag_mock = MagicMock(return_value={
            "answer": "I couldn't find this information in your memory.",
            "sources": [],
            "repositories": [],
            "confidence": 0.0
        })

        with patch("core.chat.query_llm_with_retry") as mock_llm:
            res = orchestrate_chat("What was the decision in that meeting?", rag_fn=rag_mock)
            # Must strictly return exact message
            assert res["answer"] == MEMORY_NOT_FOUND_MESSAGE
            assert res["sources"] == []
            assert res["confidence"] == 0.0
            # LLM must not be queried to invent or provide general knowledge
            mock_llm.assert_not_called()

    # 4. Irrelevant retrieved documents are not treated as sufficient evidence
    def test_4_irrelevant_retrieved_documents_not_treated_as_evidence(self):
        from core.context_builder import ContextBuilder
        builder = ContextBuilder()

        # Simulate vector search returning distant documents with low similarity and no query match
        vector_noise = [
            {
                "source_type": "document",
                "repository_name": "RepoA",
                "document_name": "README.md",
                "chunk_text": "Random unrelated text about database connections.",
                "score": 0.21
            }
        ]
        chunks, sources, repos, _, _, _, _ = builder.build_context(
            "What is photosynthesis?",
            vector_results=vector_noise,
            keyword_results=[],
            graph_results=[]
        )

        # Context builder must discard irrelevant results as non-evidence
        assert chunks == []
        assert sources == []
        assert repos == []

    # 5. Partially relevant documents produce an honest insufficient-information response
    def test_5_partially_relevant_documents_produce_insufficient_info_response(self):
        rag_mock = MagicMock(return_value={
            "answer": "I found some related information in your memory, but there isn't enough information to answer that fully.",
            "sources": ["meeting_notes.md"],
            "repositories": ["project-x"],
            "confidence": 0.5
        })

        res = orchestrate_chat("What was the budget decision in that meeting?", rag_fn=rag_mock)
        assert res["answer"] == MEMORY_INSUFFICIENT_MESSAGE
        assert res["sources"] == ["meeting_notes.md"]
        assert res["confidence"] == 0.5

    # 6. Photosynthesis and other unrelated knowledge questions are rejected
    def test_6_photosynthesis_and_unrelated_knowledge_rejected(self):
        rag_mock = MagicMock()
        with patch("core.chat.query_llm_with_retry") as mock_llm:
            res_photo = orchestrate_chat("What is photosynthesis?", rag_fn=rag_mock)
            assert res_photo["answer"] == MEMORY_NOT_FOUND_MESSAGE
            assert res_photo["sources"] == []
            assert res_photo["confidence"] == 0.0

            res_quantum = orchestrate_chat("Explain quantum physics", rag_fn=rag_mock)
            assert res_quantum["answer"] == MEMORY_NOT_FOUND_MESSAGE
            assert res_quantum["sources"] == []

            # Never calls general LLM to define or teach concepts
            mock_llm.assert_not_called()
            rag_mock.assert_not_called()

    # 7. Personal questions about projects, emails, GitHub, and Notion work when evidence exists
    def test_7_personal_questions_work_when_evidence_exists(self):
        rag_mock = MagicMock(return_value={
            "answer": "In Notion, you documented the authentication architecture using JWT tokens.",
            "sources": ["Notion/Auth-Architecture.md"],
            "repositories": ["core-auth"],
            "confidence": 0.95
        })

        res = orchestrate_chat("Show my notes on authentication architecture", rag_fn=rag_mock)
        assert "JWT tokens" in res["answer"]
        assert res["sources"] == ["Notion/Auth-Architecture.md"]
        assert res["repositories"] == ["core-auth"]
        assert res["confidence"] == 0.95

    # 8. Follow-ups do not introduce unsupported facts
    def test_8_follow_ups_do_not_introduce_unsupported_facts(self):
        session = ConversationSession()
        session.add_user_message("What does DataCue do?")
        session.add_assistant_message(
            "DataCue is an indexed analytics tool for monitoring database queries.",
            sources=["datacue/README.md"],
            repositories=["DataCue"]
        )

        captured_messages = []
        def mock_llm(messages):
            captured_messages.extend(messages)
            return "Simply put, DataCue monitors your database queries."

        with patch("core.chat.query_llm_with_retry", side_effect=mock_llm):
            res = orchestrate_chat("Explain that more simply", session=session)
            assert res["intent"] == "follow_up"
            assert "database queries" in res["answer"].lower()

            # Verify the system prompt instructs against adding unsupported external facts
            system_msg = next(m["content"] for m in captured_messages if m["role"] == "system")
            assert "ONLY facts established in the previous conversation" in system_msg
            assert "NEVER introduce new external facts" in system_msg

    # 9. CLI and TUI use the same orchestration rules
    def test_9_cli_and_tui_use_same_orchestration_rules(self):
        # Test CLI output formatting
        captured_stdout = io.StringIO()
        with patch("sys.stdout", captured_stdout):
            with patch("core.chat.orchestrate_chat") as mock_orch:
                mock_orch.return_value = {
                    "answer": MEMORY_NOT_FOUND_MESSAGE,
                    "mode": "rag",
                    "sources": [],
                    "repositories": [],
                    "confidence": 0.0
                }
                run_and_print_ask("What is photosynthesis?")

        cli_out = captured_stdout.getvalue()
        assert MEMORY_NOT_FOUND_MESSAGE in cli_out
        # Strict citation rule: Sources not printed when unsupported
        assert "SOURCES" not in cli_out

        # Test streaming orchestration used by TUI
        stream_items = list(orchestrate_chat_stream("What is photosynthesis?"))
        token_items = [it for it in stream_items if it.get("type") == "token"]
        done_items = [it for it in stream_items if it.get("type") == "done"]

        assert len(done_items) == 1
        assert done_items[0]["answer"] == MEMORY_NOT_FOUND_MESSAGE
        assert done_items[0]["sources"] == []
        assert done_items[0]["confidence"] == 0.0

    # 10. LLM retries, fallbacks, and streaming cannot bypass the strict memory-only policy
    def test_10_streaming_and_fallbacks_cannot_bypass_policy(self):
        # 10a: Streaming out-of-scope question yields rejection without LLM
        tokens = []
        for item in orchestrate_chat_stream("Explain quantum physics"):
            if item.get("type") == "token":
                tokens.append(item.get("content"))
            elif item.get("type") == "done":
                assert item["answer"] == MEMORY_NOT_FOUND_MESSAGE
                assert item["sources"] == []
        assert "".join(tokens) == MEMORY_NOT_FOUND_MESSAGE

        # 10b: Fallback offline greeting returns grounded memory assistant greeting
        with patch("core.chat.query_llm_with_retry", side_effect=RuntimeError("Offline")):
            res_hi = orchestrate_chat("Hello")
            assert res_hi["answer"] == FALLBACK_GREETING
            assert res_hi["sources"] == []

        # 10c: Empty streaming RAG yields exact not-found message
        def mock_empty_rag_stream(q):
            yield {"type": "diagnostics", "data": {}}
            yield {"type": "token", "content": MEMORY_NOT_FOUND_MESSAGE}
            yield {"type": "done", "answer": MEMORY_NOT_FOUND_MESSAGE, "sources": [], "repositories": [], "confidence": 0.0}

        tokens = []
        for item in orchestrate_chat_stream("What was discussed in meeting with Bob?", rag_stream_fn=mock_empty_rag_stream):
            if item.get("type") == "token":
                tokens.append(item.get("content"))
            elif item.get("type") == "done":
                assert item["answer"] == MEMORY_NOT_FOUND_MESSAGE
        assert "".join(tokens) == MEMORY_NOT_FOUND_MESSAGE


class TestTUIIntegration:
    """Verify TUI interactions with the strict memory-only assistant."""

    @pytest.mark.asyncio
    async def test_tui_chat_panel_greeting(self):
        from cli.tui.app import MemoryOSTUIApp

        with patch("cli.tui.app.Sidebar.perform_health_checks"):
            app = MemoryOSTUIApp()
            async with app.run_test() as pilot:
                chat_input = app.query_one("#chat_input")
                chat_input.value = "Hi"
                await pilot.press("enter")
                await pilot.pause()

                history = app.query_one("#chat_history_scroll")
                agent_msgs = history.query(".chat_msg_agent")
                assert len(agent_msgs) >= 1
                last_widget = agent_msgs[-1]
                visual = last_widget.render()
                renderable = getattr(visual, "_renderable", visual)
                markup_text = str(getattr(renderable, "markup", renderable))
                assert "Hi! How can I help you with your memory?" in markup_text
                assert "Sources" not in markup_text


class TestFollowUpAndRetrievalRelevance:
    """Regression tests for follow-up context resolution and retrieval relevance."""

    # 1. "Tell me about the above project" after a question about ReviewPay
    def test_tell_about_above_project_resolves_to_reviewpay(self):
        session = ConversationSession()
        session.add_user_message("Why did I choose PostgreSQL?")
        session.add_assistant_message(
            "I found some related information in your memory, but there isn't enough information to answer that fully.",
            mode="rag",
            sources=["ReviewPay/requirements.txt"],
            repositories=["ReviewPay"],
            confidence=0.5
        )

        # Verify entity resolution
        resolved_q, repo_filter, is_resolved, is_unresolvable = resolve_follow_up_query(
            "tell about the above project?",
            session=session
        )
        assert is_resolved is True
        assert repo_filter == "ReviewPay"
        assert "ReviewPay" in resolved_q

        # Verify orchestrate_chat routes with ReviewPay repo_filter
        mock_rag = MagicMock(return_value={
            "answer": "ReviewPay is a payment review microservice.",
            "sources": ["ReviewPay/README.md"],
            "repositories": ["ReviewPay"],
            "confidence": 0.95
        })

        res = orchestrate_chat("tell about the above project?", session=session, rag_fn=mock_rag)
        assert res["mode"] == "rag"
        assert "ReviewPay" in res["answer"]
        assert res["sources"] == ["ReviewPay/README.md"]
        assert res["repositories"] == ["ReviewPay"]
        mock_rag.assert_called_once()
        call_args, call_kwargs = mock_rag.call_args
        assert call_kwargs.get("repo_filter") == "ReviewPay" or "ReviewPay" in call_args[0]

    # 2. Follow-ups referring to a project mentioned in the previous turn
    def test_follow_ups_referring_to_project_mentioned_in_previous_turn(self):
        session = ConversationSession()
        session.add_user_message("What is DataCue?")
        session.add_assistant_message(
            "DataCue is an analytics tool.",
            mode="rag",
            sources=["DataCue/README.md"],
            repositories=["DataCue"],
            confidence=0.9
        )

        queries = [
            "what does that project do?",
            "tell me about this project",
            "what does that repo do?",
            "what is the codebase about?",
            "tell me about it"
        ]

        for q in queries:
            resolved_q, repo_filter, is_resolved, is_unresolvable = resolve_follow_up_query(q, session=session)
            assert is_resolved is True, f"Failed for query: {q}"
            assert repo_filter == "DataCue", f"Failed repo_filter for query: {q}"
            assert "DataCue" in resolved_q, f"Failed rewritten query for: {q}"

    # 3. Irrelevant email results being rejected
    def test_irrelevant_email_results_being_rejected(self):
        from core.context_builder import ContextBuilder
        builder = ContextBuilder()

        unrelated_email = [
            {
                "source_type": "email",
                "repository_name": None,
                "document_name": "Weekly AI Newsletter: Engineering Projects",
                "chunk_text": "In this edition, we explore modern AI engineering projects and architectures.",
                "score": 0.42
            }
        ]

        chunks, sources, repos, _, _, _, _ = builder.build_context(
            "tell about the ReviewPay project",
            vector_results=unrelated_email,
            keyword_results=[],
            graph_results=[],
            repo_filter="ReviewPay",
            query_class="Repository Question"
        )

        assert chunks == [], "Unrelated email was not rejected!"
        assert sources == []
        assert repos == []

    # 4. Relevant project documents being used when available
    def test_relevant_project_documents_used_when_available(self):
        from core.context_builder import ContextBuilder
        builder = ContextBuilder()

        candidates = [
            {
                "source_type": "document",
                "repository_name": "ReviewPay",
                "document_name": "README.md",
                "chunk_text": "ReviewPay provides payment transaction review APIs.",
                "score": 0.85
            },
            {
                "source_type": "email",
                "repository_name": None,
                "document_name": "AI Engineering Projects",
                "chunk_text": "Newsletter discussing various machine learning projects.",
                "score": 0.45
            }
        ]

        chunks, sources, repos, _, _, _, _ = builder.build_context(
            "tell about the ReviewPay project",
            vector_results=candidates,
            keyword_results=[],
            graph_results=[],
            repo_filter="ReviewPay",
            query_class="Repository Question"
        )

        assert len(chunks) == 1
        assert "ReviewPay provides payment transaction review APIs." in chunks[0]["text"]
        assert sources == ["ReviewPay/README.md"]
        assert repos == ["ReviewPay"]

    # 5. No relevant results producing the not-found response
    def test_no_relevant_results_produces_not_found_response(self):
        session = ConversationSession()
        session.add_user_message("Why did I choose PostgreSQL?")
        session.add_assistant_message(
            "I found some related information in your memory, but there isn't enough information to answer that fully.",
            sources=["ReviewPay/requirements.txt"],
            repositories=["ReviewPay"]
        )

        empty_rag = MagicMock(return_value={
            "answer": MEMORY_NOT_FOUND_MESSAGE,
            "sources": [],
            "repositories": [],
            "confidence": 0.0
        })

        res = orchestrate_chat("tell about the above project?", session=session, rag_fn=empty_rag)
        assert res["answer"] == MEMORY_NOT_FOUND_MESSAGE
        assert res["sources"] == []
        assert res["confidence"] == 0.0

    # 6. Assistant not inventing reasons for technology choices
    def test_assistant_not_inventing_reasons_for_technology_choices(self):
        from core.llm import prepare_rag_context
        ctx = prepare_rag_context("Why did I choose PostgreSQL?")
        system_prompt = next(m["content"] for m in ctx["messages"] if m["role"] == "system")
        assert "Never infer reasons, decisions, or rationales from mere dependency listings" in system_prompt
        assert "requirements.txt" in system_prompt

    # 7. Consistent behavior in both CLI and TUI
    def test_consistent_behavior_in_cli_and_tui(self):
        session = ConversationSession()
        session.add_user_message("Why did I choose PostgreSQL?")
        session.add_assistant_message(
            "I found some related information in your memory, but there isn't enough information to answer that fully.",
            sources=["ReviewPay/requirements.txt"],
            repositories=["ReviewPay"],
            confidence=0.5
        )

        mock_cli_rag = MagicMock(return_value={
            "answer": "ReviewPay is a payment review microservice.",
            "sources": ["ReviewPay/README.md"],
            "repositories": ["ReviewPay"],
            "confidence": 0.95
        })
        cli_out = io.StringIO()
        with patch("sys.stdout", cli_out):
            with patch("cli.commands.ask.run_hybrid_rag", mock_cli_rag):
                run_and_print_ask("tell about the above project?", session=session)

        cli_text = cli_out.getvalue()
        assert "ReviewPay is a payment review microservice." in cli_text
        assert "ReviewPay/README.md" in cli_text
        assert "ReviewPay" in cli_text

        def mock_tui_rag_stream(q, repo_filter=None):
            assert repo_filter == "ReviewPay" or "ReviewPay" in q
            yield {"type": "token", "content": "ReviewPay is a payment review microservice."}
            yield {
                "type": "done",
                "answer": "ReviewPay is a payment review microservice.",
                "sources": ["ReviewPay/README.md"],
                "repositories": ["ReviewPay"],
                "confidence": 0.95
            }

        tui_stream = list(orchestrate_chat_stream(
            "tell about the above project?",
            session=session,
            rag_stream_fn=mock_tui_rag_stream
        ))
        done_item = next(it for it in tui_stream if it.get("type") == "done")
        assert done_item["answer"] == "ReviewPay is a payment review microservice."
        assert done_item["sources"] == ["ReviewPay/README.md"]
        assert done_item["repositories"] == ["ReviewPay"]

