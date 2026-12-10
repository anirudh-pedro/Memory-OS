"""
core.chat: Unified conversational chat orchestration layer for Memory-OS.

Strict Personal-Memory-Only Policy:
1. Casual conversation: greetings, thanks, acknowledgements, and simple social exchanges
   handled naturally without RAG retrieval.
2. Personal-memory questions: questions about the user's emails, repositories, documents,
   projects, notes, decisions, and indexed information routed through hybrid RAG.
   - If retrieval returns no relevant evidence: exactly "I couldn't find this information in your memory."
   - If retrieved information is insufficient: "I found some related information in your memory, but there isn't enough information to answer that fully."
   - Never invent or supplement from general model knowledge.
   - Citations included only when supported by actual retrieved documents.
3. Follow-up questions: resolved using previous conversation and retrieved memory without introducing unsupported facts.
4. Out-of-scope knowledge questions: general educational, scientific, historical, coding questions
   not grounded in personal memory return "I couldn't find this information in your memory."

Preserves transient multi-turn conversation memory within the active session without persisting
unwanted data to disk or vector/graph databases.
"""

import os
import re
import logging
from enum import Enum
from typing import Iterator, Optional, Callable, Dict, Any, List

from core.llm import (
    query_llm_with_retry,
    stream_llm_with_retry,
    run_hybrid_rag,
    run_hybrid_rag_stream,
)
from core.context_builder import ContextBuilder

try:
    from infrastructure.config import load_config
    load_config()
except Exception:
    pass

logger = logging.getLogger("chat_orchestrator")


class ChatIntent(str, Enum):
    GREETING = "greeting"
    CASUAL = "casual"
    FOLLOW_UP = "follow_up"
    PERSONAL_MEMORY = "personal_memory"
    PERSONAL_KNOWLEDGE = "personal_memory"
    OUT_OF_SCOPE = "out_of_scope"
    GENERAL = "out_of_scope"


def _check_db_for_repo(query_lower: str) -> Optional[str]:
    """Helper to detect if query mentions an indexed repository."""
    try:
        from core.vector_store import detect_repo_in_query
        repo = detect_repo_in_query(query_lower)
        if repo:
            return repo
    except Exception:
        pass

    try:
        from storage.db import get_connection
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT repo_name FROM repositories WHERE repo_name IS NOT NULL")
            for row in cursor.fetchall():
                rname = row[0]
                if rname and rname.lower() in query_lower:
                    return rname
        finally:
            conn.close()
    except Exception:
        pass

    return None


class ConversationSession:
    """Manages transient in-memory conversation history for a chat session.

    Strictly stored in memory per session. Never written to permanent databases
    to ensure user privacy, security, and workspace isolation.
    """

    def __init__(self, max_turns: int = 10):
        self.max_turns = max_turns
        self.turns: List[Dict[str, Any]] = []

    def add_user_message(self, message: str) -> None:
        self.turns.append({
            "role": "user",
            "content": message
        })
        self._trim()

    def add_assistant_message(
        self,
        content: str,
        mode: str = "conversational",
        sources: Optional[List[str]] = None,
        repositories: Optional[List[str]] = None,
        confidence: float = 1.0
    ) -> None:
        self.turns.append({
            "role": "assistant",
            "content": content,
            "mode": mode,
            "sources": sources or [],
            "repositories": repositories or [],
            "confidence": confidence
        })
        self._trim()

    def _trim(self) -> None:
        max_messages = self.max_turns * 2
        if len(self.turns) > max_messages:
            self.turns = self.turns[-max_messages:]

    def get_history_messages(self) -> List[Dict[str, str]]:
        """Returns standard chat format messages: [{'role': role, 'content': content}, ...]."""
        return [{"role": t["role"], "content": t["content"]} for t in self.turns]

    def get_last_turn(self) -> Optional[Dict[str, Any]]:
        return self.turns[-1] if self.turns else None

    def get_last_assistant_turn(self) -> Optional[Dict[str, Any]]:
        for turn in reversed(self.turns):
            if turn["role"] == "assistant":
                return turn
        return None

    def get_last_repositories(self) -> List[str]:
        """Extract all repositories associated with recent turns."""
        repos = []
        for turn in reversed(self.turns):
            for r in turn.get("repositories", []):
                if r and r not in repos:
                    repos.append(r)
            for s in turn.get("sources", []):
                extracted = self._extract_repo_from_source(s)
                if extracted and extracted not in repos:
                    repos.append(extracted)
        return repos

    def get_last_sources(self) -> List[str]:
        """Get sources cited in the most recent assistant turn."""
        for turn in reversed(self.turns):
            if turn.get("role") == "assistant" and turn.get("sources"):
                return turn.get("sources", [])
        return []

    def get_last_active_project(self) -> Optional[str]:
        """Identify the most recently referenced project / repository."""
        repos = self.get_last_repositories()
        if repos:
            return repos[0]
        for turn in reversed(self.turns):
            content = turn.get("content", "").lower()
            detected = _check_db_for_repo(content)
            if detected:
                return detected
        return None

    @staticmethod
    def _extract_repo_from_source(source_str: str) -> Optional[str]:
        """Extract repository name from source string representation."""
        if not source_str:
            return None
        if "/" in source_str:
            prefix = source_str.split("/")[0].strip()
            if prefix.lower() not in ["notion", "email", "gmail", "http", "https"]:
                return prefix
        m = re.search(r"repository metadata for ['\"]?([^'\"]+)['\"]?", source_str, re.IGNORECASE)
        if m:
            return m.group(1).strip()
        m = re.search(r"^repo(?:sitory)?:\s*([^\s,]+)", source_str, re.IGNORECASE)
        if m:
            return m.group(1).strip()
        return None

    def has_history(self) -> bool:
        return len(self.turns) > 0

    def clear(self) -> None:
        self.turns.clear()


# Strict Memory-Only Fallback & Standard Constants
FALLBACK_GREETING = "Hi! How can I help you with your memory?"
FALLBACK_THANKS = "You're welcome!"
FALLBACK_CASUAL_HOW_ARE_YOU = "I'm doing well, thank you! I'm ready to help you with your indexed memory, emails, code, and documents."
FALLBACK_ACKNOWLEDGEMENT = "Let me know whenever you'd like to check your memory."
FALLBACK_CASUAL_GENERAL = "I'm Memory-OS, your personal memory assistant. How can I help you with your indexed data today?"

MEMORY_NOT_FOUND_MESSAGE = "I couldn't find this information in your memory."
MEMORY_INSUFFICIENT_MESSAGE = "I found some related information in your memory, but there isn't enough information to answer that fully."


def get_fallback_conversational_response(intent: ChatIntent, query: str) -> str:
    """Generate a natural conversational response for greetings, thanks, pleasantries, and capabilities."""
    q_lower = query.lower().strip()
    clean_text = re.sub(r'^[^\w]+|[^\w]+$', '', q_lower)

    if intent == ChatIntent.GREETING or clean_text in [
        "hi", "hello", "hey", "hiya", "howdy", "yo", "greetings",
        "good morning", "good afternoon", "good evening", "good day",
        "hey there", "hello there", "hi there", "sup"
    ]:
        return FALLBACK_GREETING

    if any(k in clean_text for k in ["thank", "thx", "ty", "cheers"]):
        return FALLBACK_THANKS

    if clean_text in ["ok", "okay", "got it", "cool", "great", "nice", "awesome", "understood", "alright", "sounds good", "perfect"]:
        return FALLBACK_ACKNOWLEDGEMENT

    if "how are you" in clean_text or "how's it going" in clean_text or "how do you do" in clean_text:
        return FALLBACK_CASUAL_HOW_ARE_YOU

    if any(k in q_lower for k in [
        "what can you do", "what you can do", "capabilities", "what do you do",
        "how can you help", "who are you", "what are you", "how do you work", "about yourself"
    ]):
        return (
            "I'm Memory-OS, your personal memory assistant. I index and search your personal data across "
            "Gmail, GitHub repositories, and Notion notes. You can ask me about your emails, projects, "
            "codebases, and documents!"
        )

    return FALLBACK_CASUAL_GENERAL


SYSTEM_CASUAL_PROMPT = (
    "You are Memory-OS, a personal knowledge assistant grounded in the user's indexed Gmail, GitHub, and Notion data.\n"
    "Respond warmly, naturally, and concisely to greetings, thanks, acknowledgements, questions about your identity, and questions about what you can do.\n"
    "- If greeted (e.g. 'Hi', 'Hello'): Greet them warmly and offer to help with their memory (e.g. 'Hi! How can I help you with your memory?').\n"
    "- If thanked (e.g. 'Thanks'): Respond warmly (e.g. 'You're welcome!').\n"
    "- If acknowledged (e.g. 'Okay', 'Cool'): Acknowledge pleasantly.\n"
    "- If asked who you are, what you can do, or how you work (capabilities or help): Explain that you are Memory-OS, a personal memory assistant that indexes Gmail, GitHub, and Notion. You can search emails, explore repositories and codebases, query Notion notes, and answer questions grounded strictly in their indexed personal memory.\n"
    "- Keep responses brief, polite, and focused on being their personal memory assistant.\n"
    "- Do NOT answer general knowledge questions here. You are strictly a personal memory assistant."
)

SYSTEM_FOLLOW_UP_PROMPT = (
    "You are Memory-OS, a personal memory assistant answering ONLY from the user's indexed memory and conversation history.\n\n"
    "STRICT GROUNDING RULES FOR FOLLOW-UPS:\n"
    "1. Answer using ONLY facts established in the previous conversation turns and retrieved context.\n"
    "2. NEVER introduce new external facts, concepts, or assumptions that were not present in the preceding answer.\n"
    "3. If asked to simplify ('explain that more simply', 'simplify that', 'make it simpler'), rephrase and explain the previous answer in clear, plain language using ONLY the facts from that answer.\n"
    "4. If the user asks for new facts or details that are not in the conversation history or retrieved context, respond exactly:\n"
    "\"I couldn't find this information in your memory.\"\n"
    "5. Do NOT invent or hallucinate missing information."
)


PROJECT_REFERENT_REGEXES = [
    r'\b(?:the\s+)?above\s+project\b',
    r'\b(?:the\s+)?above\s+repo(?:sitory)?\b',
    r'\b(?:the\s+)?above\s+codebase\b',
    r'\bthat\s+project\b',
    r'\bthis\s+project\b',
    r'\bthe\s+project\b',
    r'\bthat\s+repo(?:sitory)?\b',
    r'\bthis\s+repo(?:sitory)?\b',
    r'\bthe\s+repo(?:sitory)?\b',
    r'\bthat\s+codebase\b',
    r'\bthis\s+codebase\b',
    r'\bthe\s+codebase\b',
    r'\b(?:the\s+)?mentioned\s+project\b',
    r'\b(?:the\s+)?mentioned\s+repo(?:sitory)?\b',
    r'\b(?:the\s+)?previous\s+project\b',
    r'\b(?:the\s+)?previous\s+repo(?:sitory)?\b',
]

PRONOUN_PROJECT_REGEXES = [
    r'\b(tell(?:\s+me)?\s+about\s+it)\b',
    r'\b(explain\s+it)\b',
    r'\b(what\s+does\s+it\s+do)\b',
    r'\b(how\s+does\s+it\s+work)\b',
    r'\b(what\s+is\s+it\s+used\s+for)\b',
    r'\b(what\s+is\s+it)\b',
]


def resolve_follow_up_query(
    query: str,
    session: Optional[ConversationSession] = None
) -> tuple[str, Optional[str], bool, bool]:
    """Resolve context-dependent follow-up queries against conversation history.

    Returns:
        (resolved_query, repo_filter, is_resolved_follow_up, unresolvable_referent)
    """
    clean_query = query.strip()
    q_lower = clean_query.lower()

    # Check if query directly references a known repository in DB
    direct_repo = _check_db_for_repo(q_lower)
    if direct_repo:
        return clean_query, direct_repo, False, False

    # Check for anaphoric project references
    matched_project_pattern = None
    for pat in PROJECT_REFERENT_REGEXES:
        m = re.search(pat, q_lower)
        if m:
            matched_project_pattern = m
            break

    # Check for pronoun project references
    matched_pronoun_pattern = None
    if not matched_project_pattern:
        for pat in PRONOUN_PROJECT_REGEXES:
            m = re.search(pat, q_lower)
            if m:
                matched_pronoun_pattern = m
                break

    if matched_project_pattern or matched_pronoun_pattern:
        if session is None or not session.has_history():
            return clean_query, None, False, True

        last_project = session.get_last_active_project()
        if not last_project:
            return clean_query, None, False, True

        if matched_project_pattern:
            span = matched_project_pattern.span()
            rewritten = clean_query[:span[0]] + f"{last_project} project" + clean_query[span[1]:]
        else:
            span = matched_pronoun_pattern.span()
            matched_text = clean_query[span[0]:span[1]]
            rewritten_text = re.sub(r'\bit\b', last_project, matched_text, flags=re.IGNORECASE)
            rewritten = clean_query[:span[0]] + rewritten_text + clean_query[span[1]:]

        return rewritten.strip(), last_project, True, False

    return clean_query, None, False, False


def classify_chat_intent(query: str, session: Optional[ConversationSession] = None) -> tuple[ChatIntent, Dict[str, Any]]:
    """Classify user intent into Greeting, Casual, Follow-Up, Personal Memory, or Out-of-Scope Question.

    Supports:
    - Casual conversation: greetings, thanks, acknowledgements, social pleasantries.
    - Personal-memory questions: questions about user's emails, repositories, docs, projects, notes, decisions.
    - Follow-up questions: resolving follow-ups using previous conversation memory.
    - Out-of-scope knowledge questions: general educational/scientific/historical/coding questions not grounded in memory.

    Returns:
        (ChatIntent, diagnostics_dict)
    """
    clean_query = query.strip()
    q_lower = clean_query.lower()
    text_stripped = re.sub(r'^[^\w]+|[^\w]+$', '', q_lower)

    diagnostics = {
        "raw_query": clean_query,
        "matched_rule": None
    }

    # ---------------------------------------------------------
    # 1. Guard Against False Casual Classification
    # Queries like "Why did I choose PostgreSQL?" or "What did I do yesterday?"
    # must NEVER be classified as casual greetings or chitchat.
    # ---------------------------------------------------------
    personal_keywords = [
        "my project", "my projects", "my repo", "my repos", "my repository", "my repositories",
        "my code", "my work", "what did i work on", "what did i do", "what have i done",
        "recent work", "worked on recently", "my commit", "my commits", "my branch", "my branches",
        "my email", "my emails", "my inbox", "my doc", "my docs", "my document", "my documents",
        "my note", "my notes", "my notion", "in my repo", "in my workspace", "our project", "our repo",
        "why did i", "what did i", "when did i", "where did i", "how did i", "who did i",
        "did i choose", "did i write", "did i commit", "did i send", "did i receive",
        "what was the decision", "the decision in", "decision in that meeting", "in that meeting",
        "meeting notes", "my decision", "my decisions"
    ]
    if any(k in q_lower for k in personal_keywords):
        diagnostics["matched_rule"] = "personal_keywords"
        return ChatIntent.PERSONAL_MEMORY, diagnostics

    # Memory-OS explicit reference
    memory_os_patterns = [r'\bmemory[-_ ]os\b', r'\bcli-memory-os\b']
    if any(re.search(pat, q_lower) for pat in memory_os_patterns):
        diagnostics["matched_rule"] = "memory_os_system_query"
        return ChatIntent.PERSONAL_MEMORY, diagnostics

    # Detected repository in database/workspace
    detected_repo = _check_db_for_repo(q_lower)
    if detected_repo:
        diagnostics["matched_rule"] = f"detected_repo:{detected_repo}"
        diagnostics["detected_repo"] = detected_repo
        return ChatIntent.PERSONAL_MEMORY, diagnostics

    # Check for Context-Dependent Project Follow-Ups before generic ContextBuilder rules
    resolved_q, rf_target, is_resolved, is_unresolvable = resolve_follow_up_query(clean_query, session)
    if is_resolved:
        diagnostics["matched_rule"] = "resolved_project_follow_up"
        diagnostics["resolved_query"] = resolved_q
        diagnostics["repo_filter"] = rf_target
        diagnostics["query_class"] = "Repository Question"
        return ChatIntent.PERSONAL_MEMORY, diagnostics
    elif is_unresolvable:
        diagnostics["matched_rule"] = "unresolvable_referent"
        return ChatIntent.OUT_OF_SCOPE, diagnostics

    # Check ContextBuilder query classification for personal memory domains
    context_class = ContextBuilder.classify_query(clean_query, detected_repo)
    if context_class in ["Technology Question", "Email Question", "Repository Question", "Documentation Question", "Cross Repository Question"]:
        diagnostics["matched_rule"] = f"context_builder:{context_class}"
        diagnostics["query_class"] = context_class
        return ChatIntent.PERSONAL_MEMORY, diagnostics

    # ---------------------------------------------------------
    # 2. Check for Conversational Follow-Ups
    # ---------------------------------------------------------

    has_history = session is not None and session.has_history()
    if has_history:
        follow_up_patterns = [
            r'\bexplain that(\s+more\s+simply|\s+simply|\s+better|\s+again)?\b',
            r'\bexplain this(\s+more\s+simply|\s+simply)?\b',
            r'\bexplain it(\s+more\s+simply|\s+simply)?\b',
            r'\b(simplify that|simplify it|make it simpler|break that down|put that simply)\b',
            r'\b(can you elaborate|elaborate on that|elaborate|tell me more|tell me more about that|more details)\b',
            r'\b(summarize that|summarize this|summarize it|give me a summary|recap that)\b',
            r'\b(why is that|why\?|how so\?|what do you mean|what do you mean by that|repeat that)\b',
            r'\b(what about the second one|what about the first one|what about the other)\b',
            r'^(what about|what does it|how does it|where is it|can it|does it|is it|why did it)\b',
        ]
        if any(re.search(pat, q_lower) for pat in follow_up_patterns):
            diagnostics["matched_rule"] = "follow_up_pattern"
            return ChatIntent.FOLLOW_UP, diagnostics

    # ---------------------------------------------------------
    # 3. Check for Pure Greetings & Social Chit-Chat
    # ---------------------------------------------------------
    greeting_words = {
        "hi", "hello", "hey", "hiya", "howdy", "yo", "greetings",
        "good morning", "good afternoon", "good evening", "good day",
        "hey there", "hello there", "hi there", "sup"
    }
    if text_stripped in greeting_words or re.match(r'^(hi|hello|hey|greetings|good (morning|afternoon|evening|day))(\s+(there|memory[-_ ]os|bot|assistant))?[\s!.,:;~]*$', q_lower):
        diagnostics["matched_rule"] = "greeting_exact"
        return ChatIntent.GREETING, diagnostics

    casual_patterns = [
        r'^\s*how are you( doing)?\s*[?!.]*$',
        r"^\s*how('s| is) it going\s*[?!.]*$",
        r'^\s*how do you do\s*[?!.]*$',
        r"^\s*what('s|s) up\s*[?!.]*$",
        r'^\s*(thanks|thank you|thanks a lot|thank you very much|thx|ty|cheers)\s*[!.]*$',
        r'^\s*(ok|okay|got it|cool|great|awesome|nice|understood|alright|sounds good|perfect)\s*[!.]*$',
        r'^\s*(good job|great job|nice work)\s*[!.]*$',
        r'^\s*(bye|goodbye|see you|see ya|have a good day|have a nice day|take care)\s*[!.]*$'
    ]
    if any(re.search(pat, q_lower) for pat in casual_patterns):
        diagnostics["matched_rule"] = "casual_phrase"
        return ChatIntent.CASUAL, diagnostics

    capability_patterns = [
        r'\b(?:tell\s+me\s+)?what\s+(?:can\s+you|you\s+can)\s+do\b',
        r'\bwhat\s+can\s+you\s+do(?:\s+for\s+me)?\b',
        r'\bwhat\s+do\s+you\s+do\b',
        r'\bwhat\s+are\s+you\s+capable\s+of\b',
        r'\bwhat\s+are\s+your\s+capabilities\b',
        r'\bwhat\s+are\s+your\s+features\b',
        r'\bwhat\s+features\s+do\s+you\s+(?:have|offer|provide)\b',
        r'\bhow\s+can\s+you\s+help(?:\s+me)?\b',
        r'\bwhat\s+can\s+you\s+help(?:\s+me)?\s+with\b',
        r'\bhow\s+do\s+you\s+work\b',
        r'\bhow\s+do\s+i\s+use\s+you\b',
        r'\bwhat\s+can\s+i\s+ask(?:\s+you)?\b',
        r'\btell\s+me\s+about\s+yourself\b',
        r'\bwho\s+are\s+you\b',
        r'\bwhat\s+are\s+you\b',
        r'\bwhat\s+is\s+your\s+name\b',
        r'\bintroduce\s+yourself\b',
        r'\bcan\s+you\s+help\s+me\b',
        r'^\s*(?:please\s+)?help(?:\s+me)?\s*[?!.]*$',
    ]
    if any(re.search(pat, q_lower) for pat in capability_patterns):
        diagnostics["matched_rule"] = "capability_phrase"
        return ChatIntent.CASUAL, diagnostics

    # ---------------------------------------------------------
    # 4. Out-of-Scope vs Personal Memory Disambiguation
    # If the query contains personal pronouns (I, my, our, we, to me),
    # or mentions personal entities, route to PERSONAL_MEMORY.
    # Otherwise, it's an Out-of-Scope knowledge question.
    # ---------------------------------------------------------
    normalized_q = re.sub(
        r'^(?:can\s+you\s+|could\s+you\s+|please\s+)?(?:tell|show|explain\s+to|give|inform|remind)\s+me\s+',
        '',
        q_lower
    ).strip()

    has_personal_pronoun = any(
        re.search(r'\b' + re.escape(p) + r'\b', normalized_q)
        for p in ["i", "my", "me", "we", "our", "mine", "ours"]
    ) or any(
        re.search(r'\b' + re.escape(p) + r'\b', q_lower)
        for p in ["my", "i", "we", "our", "mine", "ours", "to me", "for me", "about me", "assigned to me"]
    )
    has_memory_domain_word = any(
        re.search(r'\b' + re.escape(w) + r'\b', q_lower)
        for w in [
            "email", "emails", "inbox", "gmail", "mail", "sent", "received", "message", "messages",
            "repo", "repos", "repository", "repositories", "github", "commit", "commits", "branch", "pr",
            "doc", "docs", "document", "documents", "readme", "notion", "note", "notes", "workspace",
            "meeting", "meetings", "decision", "decisions", "project", "projects", "task", "tasks", "bug", "issues"
        ]
    )

    if has_personal_pronoun or has_memory_domain_word:
        diagnostics["matched_rule"] = "personal_pronoun_or_domain"
        return ChatIntent.PERSONAL_MEMORY, diagnostics

    diagnostics["matched_rule"] = "out_of_scope_knowledge"
    return ChatIntent.OUT_OF_SCOPE, diagnostics


def orchestrate_chat(
    query: str,
    session: Optional[ConversationSession] = None,
    rag_fn: Optional[Callable[[str], Dict[str, Any]]] = None
) -> Dict[str, Any]:
    """Execute unified chat routing synchronously adhering to strict personal-memory-only policy.

    Returns dict with:
        answer: str
        mode: 'conversational' | 'rag' | 'fallback'
        intent: str
        sources: list[str]
        repositories: list[str]
        confidence: float
        diagnostics: dict
    """
    if rag_fn is None:
        rag_fn = run_hybrid_rag

    intent, diag = classify_chat_intent(query, session)
    diag["selected_intent"] = intent.value

    # ---------------------------------------------------------
    # Mode 1: Casual Conversation (Greetings, Thanks, Pleasantries)
    # Natural response without invoking RAG.
    # ---------------------------------------------------------
    if intent in [ChatIntent.GREETING, ChatIntent.CASUAL]:
        clean_text = re.sub(r'^[^\w]+|[^\w]+$', '', query.lower().strip())
        
        # High-fidelity deterministic natural responses for common courtesies
        if intent == ChatIntent.GREETING or clean_text in ["hi", "hello", "hey", "hiya", "howdy"]:
            answer = "Hi! How can I help you with your memory?"
            mode = "conversational"
        elif any(k in clean_text for k in ["thank", "thx", "ty", "cheers"]):
            answer = "You're welcome!"
            mode = "conversational"
        elif clean_text in ["ok", "okay", "got it", "cool", "great", "nice", "awesome", "understood", "alright"]:
            answer = "Let me know whenever you'd like to check your memory."
            mode = "conversational"
        else:
            messages = [{"role": "system", "content": SYSTEM_CASUAL_PROMPT}]
            if session is not None:
                messages.extend(session.get_history_messages()[-4:])
            messages.append({"role": "user", "content": query})

            try:
                answer = query_llm_with_retry(messages).strip()
                mode = "conversational"
            except Exception as e:
                logger.info(f"Casual LLM offline ({e}); using friendly fallback.")
                answer = get_fallback_conversational_response(intent, query)
                mode = "fallback"

        if session is not None:
            session.add_user_message(query)
            session.add_assistant_message(answer, mode=mode, sources=[], repositories=[], confidence=1.0)

        return {
            "answer": answer,
            "mode": mode,
            "intent": intent.value,
            "sources": [],
            "repositories": [],
            "confidence": 1.0,
            "diagnostics": diag
        }

    # ---------------------------------------------------------
    # Mode 2: Out-of-Scope General Knowledge Questions
    # Strictly rejected without external knowledge answering.
    # ---------------------------------------------------------
    if intent in [ChatIntent.OUT_OF_SCOPE, ChatIntent.GENERAL]:
        answer = MEMORY_NOT_FOUND_MESSAGE
        if session is not None:
            session.add_user_message(query)
            session.add_assistant_message(answer, mode="rag", sources=[], repositories=[], confidence=0.0)

        return {
            "answer": answer,
            "mode": "rag",
            "intent": intent.value,
            "sources": [],
            "repositories": [],
            "confidence": 0.0,
            "diagnostics": diag
        }

    # ---------------------------------------------------------
    # Mode 3: Follow-Up Questions
    # Grounded strictly in previous turns and retrieved context.
    # ---------------------------------------------------------
    if intent == ChatIntent.FOLLOW_UP:
        messages = [{"role": "system", "content": SYSTEM_FOLLOW_UP_PROMPT}]
        if session is not None:
            messages.extend(session.get_history_messages()[-8:])
        messages.append({"role": "user", "content": query})

        try:
            answer = query_llm_with_retry(messages).strip()
            mode = "conversational"
            if "i couldn't find this information in your memory" in answer.lower():
                answer = MEMORY_NOT_FOUND_MESSAGE
                confidence = 0.0
            else:
                confidence = 0.9
        except Exception as e:
            logger.warning(f"Follow-up LLM inference failed: {e}")
            answer = (
                "I'm unable to reach the language model right now to process this follow-up. "
                "Please check your internet connection or run 'memory-os doctor'."
            )
            mode = "fallback"
            confidence = 0.0

        if session is not None:
            session.add_user_message(query)
            session.add_assistant_message(answer, mode=mode, sources=[], repositories=[], confidence=confidence)

        return {
            "answer": answer,
            "mode": mode,
            "intent": intent.value,
            "sources": [],
            "repositories": [],
            "confidence": confidence,
            "diagnostics": diag
        }

    # ---------------------------------------------------------
    # Mode 4: Personal Memory Questions (Hybrid RAG)
    # Grounded strictly in indexed personal memory.
    # ---------------------------------------------------------
    query_to_use = diag.get("resolved_query") or query
    repo_filter_to_use = diag.get("repo_filter")

    try:
        if repo_filter_to_use:
            rag_result = rag_fn(query_to_use, repo_filter=repo_filter_to_use)
        else:
            rag_result = rag_fn(query_to_use)
    except TypeError:
        rag_result = rag_fn(query_to_use)

    sources = rag_result.get("sources", [])
    repos = rag_result.get("repositories", [])
    confidence = rag_result.get("confidence", 0.0)
    answer = rag_result.get("answer", "")

    if repo_filter_to_use and not repos and confidence > 0.0:
        repos = [repo_filter_to_use] if isinstance(repo_filter_to_use, str) else repo_filter_to_use

    # Check if retrieval returned no relevant evidence
    is_missing = (
        confidence == 0.0 or
        not sources or
        "i couldn't find this information in your memory" in answer.lower() or
        "i couldn't find that information in the indexed knowledge" in answer.lower()
    )

    if is_missing:
        # Strict Personal-Memory Rule: Return exact message, never invent or supplement from general knowledge
        answer = MEMORY_NOT_FOUND_MESSAGE
        sources = []
        repos = []
        confidence = 0.0
    elif "there isn't enough information to answer that fully" in answer.lower():
        answer = MEMORY_INSUFFICIENT_MESSAGE
        confidence = 0.5

    if session is not None:
        session.add_user_message(query)
        session.add_assistant_message(
            answer,
            mode="rag",
            sources=sources,
            repositories=repos,
            confidence=confidence
        )

    return {
        "answer": answer,
        "mode": "rag",
        "intent": intent.value,
        "sources": sources,
        "repositories": repos,
        "confidence": confidence,
        "diagnostics": diag
    }


def orchestrate_chat_stream(
    query: str,
    session: Optional[ConversationSession] = None,
    rag_stream_fn: Optional[Callable[[str], Iterator[Dict[str, Any]]]] = None
) -> Iterator[Dict[str, Any]]:
    """Execute unified chat routing in streaming mode adhering to strict personal-memory-only policy.

    Yields:
        {"type": "diagnostics", "data": dict}
        {"type": "token", "content": str}
        {"type": "done", "answer": str, "mode": str, "sources": list, "repositories": list, "confidence": float}
    """
    if rag_stream_fn is None:
        rag_stream_fn = run_hybrid_rag_stream

    intent, diag = classify_chat_intent(query, session)
    diag["selected_intent"] = intent.value

    # ---------------------------------------------------------
    # Mode 1: Casual Conversation
    # ---------------------------------------------------------
    if intent in [ChatIntent.GREETING, ChatIntent.CASUAL]:
        yield {
            "type": "diagnostics",
            "data": {
                "mode": "conversational",
                "intent": intent.value,
                "query_class": "Casual Conversation",
                **diag
            }
        }

        clean_text = re.sub(r'^[^\w]+|[^\w]+$', '', query.lower().strip())
        if intent == ChatIntent.GREETING or clean_text in ["hi", "hello", "hey", "hiya", "howdy"]:
            quick_reply = "Hi! How can I help you with your memory?"
            yield {"type": "token", "content": quick_reply}
            if session is not None:
                session.add_user_message(query)
                session.add_assistant_message(quick_reply, mode="conversational", sources=[], repositories=[], confidence=1.0)
            yield {
                "type": "done",
                "answer": quick_reply,
                "mode": "conversational",
                "sources": [],
                "repositories": [],
                "confidence": 1.0
            }
            return

        if any(k in clean_text for k in ["thank", "thx", "ty", "cheers"]):
            quick_reply = "You're welcome!"
            yield {"type": "token", "content": quick_reply}
            if session is not None:
                session.add_user_message(query)
                session.add_assistant_message(quick_reply, mode="conversational", sources=[], repositories=[], confidence=1.0)
            yield {
                "type": "done",
                "answer": quick_reply,
                "mode": "conversational",
                "sources": [],
                "repositories": [],
                "confidence": 1.0
            }
            return

        messages = [{"role": "system", "content": SYSTEM_CASUAL_PROMPT}]
        if session is not None:
            messages.extend(session.get_history_messages()[-4:])
        messages.append({"role": "user", "content": query})

        full_answer = ""
        try:
            for token in stream_llm_with_retry(messages):
                full_answer += token
                yield {"type": "token", "content": token}
            mode = "conversational"
        except Exception as e:
            logger.info(f"Streaming LLM unavailable for casual ({e}); using fallback.")
            fallback = get_fallback_conversational_response(intent, query)
            yield {"type": "token", "content": fallback}
            full_answer = fallback
            mode = "fallback"

        if session is not None:
            session.add_user_message(query)
            session.add_assistant_message(full_answer, mode=mode, sources=[], repositories=[], confidence=1.0)

        yield {
            "type": "done",
            "answer": full_answer,
            "mode": mode,
            "sources": [],
            "repositories": [],
            "confidence": 1.0
        }
        return

    # ---------------------------------------------------------
    # Mode 2: Out-of-Scope General Knowledge Questions
    # ---------------------------------------------------------
    if intent in [ChatIntent.OUT_OF_SCOPE, ChatIntent.GENERAL]:
        yield {
            "type": "diagnostics",
            "data": {
                "mode": "rag",
                "intent": intent.value,
                "query_class": "Out-of-Scope Knowledge",
                **diag
            }
        }
        answer = MEMORY_NOT_FOUND_MESSAGE
        yield {"type": "token", "content": answer}

        if session is not None:
            session.add_user_message(query)
            session.add_assistant_message(answer, mode="rag", sources=[], repositories=[], confidence=0.0)

        yield {
            "type": "done",
            "answer": answer,
            "mode": "rag",
            "sources": [],
            "repositories": [],
            "confidence": 0.0
        }
        return

    # ---------------------------------------------------------
    # Mode 3: Follow-Up Questions
    # ---------------------------------------------------------
    if intent == ChatIntent.FOLLOW_UP:
        yield {
            "type": "diagnostics",
            "data": {
                "mode": "conversational",
                "intent": intent.value,
                "query_class": "Follow-Up Conversation",
                **diag
            }
        }

        messages = [{"role": "system", "content": SYSTEM_FOLLOW_UP_PROMPT}]
        if session is not None:
            messages.extend(session.get_history_messages()[-8:])
        messages.append({"role": "user", "content": query})

        full_answer = ""
        try:
            for token in stream_llm_with_retry(messages):
                full_answer += token
                yield {"type": "token", "content": token}
            mode = "conversational"
            confidence = 0.9
            if "i couldn't find this information in your memory" in full_answer.lower():
                confidence = 0.0
        except Exception as e:
            logger.warning(f"Follow-up streaming failed ({e})")
            err_msg = (
                "I'm unable to reach the language model right now to process this follow-up. "
                "Please check your internet connection or run 'memory-os doctor'."
            )
            yield {"type": "token", "content": err_msg}
            full_answer = err_msg
            mode = "fallback"
            confidence = 0.0

        if session is not None:
            session.add_user_message(query)
            session.add_assistant_message(full_answer, mode=mode, sources=[], repositories=[], confidence=confidence)

        yield {
            "type": "done",
            "answer": full_answer,
            "mode": mode,
            "sources": [],
            "repositories": [],
            "confidence": confidence
        }
        return

    # ---------------------------------------------------------
    # Mode 4: Personal Memory Questions (Hybrid RAG)
    # ---------------------------------------------------------
    yield {
        "type": "diagnostics",
        "data": {
            "mode": "rag",
            "intent": intent.value,
            "query_class": diag.get("query_class", "Personal Knowledge"),
            **diag
        }
    }

    full_answer = ""
    sources = []
    repos = []
    confidence = 0.0

    query_to_use = diag.get("resolved_query") or query
    repo_filter_to_use = diag.get("repo_filter")

    try:
        if repo_filter_to_use:
            stream_gen = rag_stream_fn(query_to_use, repo_filter=repo_filter_to_use)
        else:
            stream_gen = rag_stream_fn(query_to_use)
    except TypeError:
        stream_gen = rag_stream_fn(query_to_use)

    for item in stream_gen:
        if item.get("type") == "token":
            full_answer += item.get("content", "")
            yield item
        elif item.get("type") == "done":
            sources = item.get("sources", [])
            repos = item.get("repositories", [])
            confidence = item.get("confidence", 0.0)
            full_answer = item.get("answer", full_answer)

    if repo_filter_to_use and not repos and confidence > 0.0:
        repos = [repo_filter_to_use] if isinstance(repo_filter_to_use, str) else repo_filter_to_use

    # Check if RAG yielded missing context or failure
    is_missing = (
        confidence == 0.0 or
        not sources or
        "i couldn't find this information in your memory" in full_answer.lower() or
        "i couldn't find that information in the indexed knowledge" in full_answer.lower()
    )

    if is_missing:
        full_answer = MEMORY_NOT_FOUND_MESSAGE
        sources = []
        repos = []
        confidence = 0.0
    elif "there isn't enough information to answer that fully" in full_answer.lower():
        full_answer = MEMORY_INSUFFICIENT_MESSAGE
        confidence = 0.5

    if session is not None:
        session.add_user_message(query)
        session.add_assistant_message(
            full_answer,
            mode="rag",
            sources=sources,
            repositories=repos,
            confidence=confidence
        )

    yield {
        "type": "done",
        "answer": full_answer,
        "mode": "rag",
        "sources": sources,
        "repositories": repos,
        "confidence": confidence
    }
