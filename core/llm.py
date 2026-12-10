import os
import time
import logging
import threading
from typing import Optional, Any, List, Dict
from groq import Groq
from storage.graph import GraphStore

logger = logging.getLogger("llm")

_key_lock = threading.Lock()
_current_key_idx = 0

def get_groq_client_and_key():
    global _current_key_idx
    keys = []
    
    key1 = os.getenv("GROQ_API_KEY_1")
    key2 = os.getenv("GROQ_API_KEY_2")
    if key1:
        keys.append(key1)
    if key2:
        keys.append(key2)
        
    if not keys:
        fallback = os.getenv("GROQ_API_KEY")
        if fallback:
            keys.append(fallback)
            
    if not keys:
        raise ValueError("No Groq API keys found. Please set GROQ_API_KEY_1, GROQ_API_KEY_2, or GROQ_API_KEY.")
        
    with _key_lock:
        selected_key = keys[_current_key_idx % len(keys)]
    return Groq(api_key=selected_key), selected_key

def rotate_groq_key():
    global _current_key_idx
    with _key_lock:
        _current_key_idx += 1
    logger.info("Rotated Groq API key.")

DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"

VALID_GROQ_FALLBACK_MODELS = [
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "qwen/qwen3.8-27b",
]

_unavailable_models: set[str] = set()
_unavailable_lock = threading.Lock()


def _is_model_unavailable(model_name: str) -> bool:
    with _unavailable_lock:
        return model_name in _unavailable_models


def _mark_model_unavailable(model_name: str) -> None:
    with _unavailable_lock:
        _unavailable_models.add(model_name)


def _build_model_candidates(primary_model: str | None) -> list[str]:
    model = primary_model or os.getenv("GROQ_MODEL") or DEFAULT_GROQ_MODEL
    candidates = [model]
    for fb in VALID_GROQ_FALLBACK_MODELS:
        if fb != model and fb not in candidates:
            candidates.append(fb)
    available = [m for m in candidates if not _is_model_unavailable(m)]
    return available if available else list(VALID_GROQ_FALLBACK_MODELS)


def query_llm_with_retry(messages: list, model: str = None, max_retries: int = 3) -> str:
    models_to_try = _build_model_candidates(model)

    last_error = None

    for m_idx, current_model in enumerate(models_to_try):
        for attempt in range(max_retries):
            try:
                client, key = get_groq_client_and_key()
                response = client.chat.completions.create(
                    model=current_model,
                    messages=messages,
                    temperature=0.0
                )
                content = response.choices[0].message.content
                if content is not None:
                    return content
                return ""
            except Exception as e:
                last_error = e
                err_str = str(e)
                is_429 = "429" in err_str or "rate limit" in err_str.lower() or "tpm" in err_str.lower()

                # If rate limited, rotate key and retry this model
                if is_429 and attempt < max_retries - 1:
                    print(f"[Warning] Groq rate limit hit for '{current_model}'. Rotating key and retrying (Attempt {attempt+1}/{max_retries})...")
                    rotate_groq_key()
                    time.sleep(1.0)
                    continue

                is_model_error = (
                    "model_not_found" in err_str.lower()
                    or "decommissioned" in err_str.lower()
                    or "model" in err_str.lower()
                    or "not found" in err_str.lower()
                    or "404" in err_str
                )
                if is_model_error:
                    _mark_model_unavailable(current_model)
                    next_model = models_to_try[m_idx + 1] if m_idx + 1 < len(models_to_try) else None
                    if next_model:
                        logger.warning(f"Model '{current_model}' unavailable ({e}). Falling back to '{next_model}'.")
                        time.sleep(0.2)
                    break

                # If not a model error and attempts remain, retry with key rotation
                if attempt < max_retries - 1:
                    rotate_groq_key()
                    time.sleep(0.5)
                    continue
                break

    raise RuntimeError(f"All LLM generation attempts failed across models {models_to_try}. Last error: {last_error}")


def inject_repository_summary_chunk(formatted_chunks: list, query_class: str) -> list:
    """If the query is a cross-repository query, pre-append a summary chunk listing all repos."""
    if query_class != "Cross Repository Question":
        return formatted_chunks

    try:
        from storage.db import get_connection
        conn = get_connection()
        try:
            cursor = conn.cursor()
            cursor.execute("SELECT repo_name, description, language FROM repositories")
            all_repos = cursor.fetchall()
        finally:
            conn.close()
        
        if all_repos:
            repo_list_lines = ["All Connected Repositories:"]
            for r in all_repos:
                desc_str = f" - Description: {r[1]}" if r[1] else ""
                lang_str = f" (Language: {r[2]})" if r[2] else ""
                repo_list_lines.append(f"- {r[0]}{lang_str}{desc_str}")
            repo_list_str = "\n".join(repo_list_lines)
            
            # Pre-append to formatted_chunks with a high score to prevent trimming
            formatted_chunks.insert(0, {
                "text": repo_list_str,
                "score": 999.0,
                "type": "repository_summary"
            })
    except Exception as e:
        import logging
        logging.getLogger("llm").error(f"Failed to generate repository summary context chunk: {e}")
        
    return formatted_chunks

def prepare_rag_context(question: str, repo_filter: Optional[Any] = None) -> dict:
    """Prepares retrieval context, prompt templates, and diagnostics for RAG pipelines."""
    import time
    import re
    from core.vector_store import run_semantic_search, detect_repo_in_query
    from storage.db import search_local_knowledge_ranked
    from core.context_builder import ContextBuilder

    start_time = time.perf_counter()
    detected_repo = repo_filter or detect_repo_in_query(question)
    query_class = ContextBuilder.classify_query(question, detected_repo)

    effective_repo_filter = repo_filter or detected_repo
    if not repo_filter and query_class == "Technology Question":
        known_techs = ["python", "javascript", "typescript", "react", "node", "express", "mongodb", "fastapi", "postgresql", "tailwind", "docker", "kafka", "redis", "plotly", "gemini", "groq", "next.js", "firebase", "sqlite", "neo4j", "qdrant", "composio", "langchain", "sentence-transformer", "sentence-transformers"]
        query_lower = question.lower()
        matched_techs = []
        for tech in known_techs:
            patterns = [
                r'\b' + re.escape(tech) + r'\b',
                r'\b' + re.escape(tech.replace('.', '')) + r'\b',
                r'\b' + re.escape(tech.replace('-', '')) + r'\b'
            ]
            if any(re.search(pat, query_lower) for pat in patterns):
                matched_techs.append(tech)

        graph_repos = []
        if matched_techs:
            try:
                graph = GraphStore()
                for tech in matched_techs:
                    rels = graph.lookup_relationships(tech)
                    for r in rels:
                        if "Repository '" in r:
                            parts = r.split("Repository '")
                            if len(parts) > 1:
                                repo_name = parts[1].split("'")[0]
                                graph_repos.append(repo_name)
            except Exception as e:
                logger.error(f"Graph guided filtering query failed: {e}")

        if graph_repos:
            effective_repo_filter = list(set(graph_repos))

    vector_results = run_semantic_search(question, limit=20, source_filter=None, raw_scores=True, repo_filter=effective_repo_filter)
    keyword_results = search_local_knowledge_ranked(question, repo_filter=effective_repo_filter)

    graph = GraphStore()
    graph_results = graph.lookup_relationships(question)

    builder = ContextBuilder()
    formatted_chunks, sources, repos, num_vector, num_keyword, num_graph, after_dedup = builder.build_context(
        question, vector_results, keyword_results, graph_results, repo_filter=effective_repo_filter, query_class=query_class
    )
    formatted_chunks = inject_repository_summary_chunk(formatted_chunks, query_class)

    system_prompt = (
        "You are Memory-OS, an assistant answering ONLY from the user's indexed memory (emails, repositories, documents, notes).\n\n"
        "STRICT GROUNDING RULES:\n"
        "1. Never use external general knowledge, definitions, or assumptions.\n"
        "2. Answer ONLY using the facts explicitly stated in the retrieved context.\n"
        "3. If the answer cannot be found in the supplied context, respond exactly:\n"
        "\"I couldn't find this information in your memory.\"\n\n"
        "4. If the retrieved context contains some related information, but lacks enough details to answer the question fully, respond:\n"
        "\"I found some related information in your memory, but there isn't enough information to answer that fully.\"\n\n"
        "5. If the question specifies a repository, answer ONLY from chunks belonging to that repository.\n"
        "6. Mention technologies exactly as written.\n"
        "7. Never infer reasons, decisions, or rationales from mere dependency listings, file names, or imports. For example, do NOT infer why a technology was chosen just because it is listed in requirements.txt, package.json, or build files. If the context does not explicitly state the decision rationale or reason, respond:\n"
        "\"I found some related information in your memory, but there isn't enough information to answer that fully.\"\n\n"
        "8. Cite ONLY sources that directly provide evidence for the answer. Never cite unrelated emails or documents.\n\n"
        "Return:\n"
        "Answer\n"
        "Sources\n"
        "Repositories Used"
    )

    user_prompt_template = (
        "Retrieved Context:\n"
        "---------------------\n"
        "{context}\n"
        "---------------------\n\n"
        f"Question: {question}\n\n"
        "Format the output strictly as:\n"
        "Answer: [Provide the answer here]\n"
        "Sources: [Provide the sources here]\n"
        "Repositories Used: [Provide the repositories here]"
    )

    merged_context, final_chunks_count = builder.trim_context_to_limit(
        system_prompt, user_prompt_template, formatted_chunks
    )

    total_chars = len(merged_context)
    est_prompt_tokens = builder.estimate_tokens(system_prompt + user_prompt_template.replace("{context}", merged_context))

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_prompt_template.replace("{context}", merged_context)}
    ]

    diagnostics = {
        "query_class": query_class,
        "repo_filter": repo_filter,
        "num_vector": num_vector,
        "num_keyword": num_keyword,
        "num_graph": num_graph,
        "after_dedup": after_dedup,
        "final_chunks_count": final_chunks_count,
        "total_chars": total_chars,
        "est_prompt_tokens": est_prompt_tokens
    }

    return {
        "messages": messages,
        "merged_context": merged_context,
        "query_class": query_class,
        "sources": sources,
        "repos": repos,
        "diagnostics": diagnostics,
        "start_time": start_time
    }


def parse_rag_response(answer: str, fallback_sources: list, fallback_repos: list) -> dict:
    """Parses structured output from LLM answer and calculates confidence score."""
    confidence = 0.9
    sources = fallback_sources
    repos = fallback_repos

    if "i couldn't find this information in your memory" in answer.lower():
        answer = "I couldn't find this information in your memory."
        confidence = 0.0
        sources = []
        repos = []
    elif "i couldn't find that information in the indexed knowledge" in answer.lower():
        answer = "I couldn't find that information in the indexed knowledge."
        confidence = 0.0
        sources = []
        repos = []
    elif "there isn't enough information to answer that fully" in answer.lower():
        confidence = 0.5
    elif answer.lower().startswith("error communicating with groq:"):
        confidence = 0.0
        sources = []
        repos = []
    else:
        parsed_answer = ""
        parsed_sources = []
        parsed_repos = []

        answer_marker = "Answer:"
        sources_marker = "Sources:"
        repos_marker = "Repositories Used:"

        try:
            if answer_marker in answer:
                ans_start = answer.find(answer_marker) + len(answer_marker)
                ans_end = answer.find(sources_marker) if sources_marker in answer else len(answer)
                parsed_answer = answer[ans_start:ans_end].strip()

                if sources_marker in answer:
                    src_start = answer.find(sources_marker) + len(sources_marker)
                    src_end = answer.find(repos_marker) if repos_marker in answer else len(answer)
                    srcs_str = answer[src_start:src_end].strip()
                    if srcs_str.lower() != "none" and srcs_str:
                        # Match known fallback_sources verbatim first so subjects with commas are never split
                        remaining = srcs_str
                        for fb_src in fallback_sources:
                            if fb_src and fb_src.lower() in remaining.lower():
                                parsed_sources.append(fb_src)
                                idx_pos = remaining.lower().find(fb_src.lower())
                                remaining = remaining[:idx_pos] + " " + remaining[idx_pos + len(fb_src):]
                        # Parse any remaining items not matched verbatim
                        leftover = remaining.strip(" ,;\n\t")
                        if leftover:
                            sep = "\n" if "\n" in leftover else (";" if ";" in leftover else ",")
                            for part in leftover.split(sep):
                                cleaned_part = part.strip(" -\t")
                                if cleaned_part and cleaned_part not in parsed_sources:
                                    parsed_sources.append(cleaned_part)
                    if not parsed_sources:
                        confidence = min(confidence, 0.7)

                if repos_marker in answer:
                    rep_start = answer.find(repos_marker) + len(repos_marker)
                    rep_str = answer[rep_start:].strip()
                    if rep_str.lower() != "none" and rep_str:
                        parsed_repos = [r.strip() for r in rep_str.split(",") if r.strip()]
            else:
                parsed_answer = answer
        except Exception:
            parsed_answer = answer

        if parsed_answer:
            answer = parsed_answer
        if parsed_sources:
            sources = list(dict.fromkeys(parsed_sources))
        if parsed_repos:
            repos = list(dict.fromkeys(parsed_repos))

    return {
        "answer": answer,
        "sources": sources,
        "repositories": repos,
        "confidence": confidence
    }


def run_hybrid_rag(question: str, repo_filter: Optional[Any] = None) -> dict:
    import time
    logger.info(f"Starting RAG pipeline for question: '{question}' (repo_filter={repo_filter})")
    ctx = prepare_rag_context(question, repo_filter=repo_filter)

    d = ctx["diagnostics"]
    repo_filter_str = str(d["repo_filter"]) if d["repo_filter"] else "None"
    print("========================================")
    print("QUERY CLASS")
    print(d["query_class"])
    print("Repository Filter")
    print(repo_filter_str)
    print("Vector Candidates")
    print(d["num_vector"])
    print("Keyword Candidates")
    print(d["num_keyword"])
    print("Graph Candidates")
    print(d["num_graph"])
    print("After Deduplication")
    print(d["after_dedup"])
    print("Final Context Chunks")
    print(d["final_chunks_count"])
    print("Context Characters")
    print(d["total_chars"])
    print("Estimated Tokens")
    print(d["est_prompt_tokens"])
    print("========================================")

    if not ctx["merged_context"].strip():
        logger.info("Empty RAG context. Skipping LLM query.")
        duration = time.perf_counter() - ctx["start_time"]
        print(f"Total RAG Pipeline Duration: {duration:.2f}s")
        return {
            "answer": "I couldn't find this information in your memory.",
            "sources": [],
            "repositories": [],
            "confidence": 0.0
        }

    try:
        llm_start = time.perf_counter()
        raw_answer = query_llm_with_retry(ctx["messages"]).strip()
        llm_duration = time.perf_counter() - llm_start
        logger.info(f"Groq LLM generation finished in {llm_duration:.2f}s")
        print(f"LLM Generation Duration: {llm_duration:.2f}s")
    except Exception as e:
        raw_answer = f"Error communicating with Groq: {e}"
        logger.error(f"Groq LLM generation failed: {e}")

    result = parse_rag_response(raw_answer, ctx["sources"], ctx["repos"])
    total_duration = time.perf_counter() - ctx["start_time"]
    logger.info(f"RAG pipeline complete for question: '{question}' in {total_duration:.2f}s")
    print(f"Total RAG Pipeline Duration: {total_duration:.2f}s")
    return result


def stream_llm_with_retry(messages: list, model: str = None, max_retries: int = 3):
    models_to_try = _build_model_candidates(model)

    last_error = None

    for m_idx, current_model in enumerate(models_to_try):
        for attempt in range(max_retries):
            tokens_yielded = False
            try:
                client, key = get_groq_client_and_key()
                response = client.chat.completions.create(
                    model=current_model,
                    messages=messages,
                    temperature=0.0,
                    stream=True
                )
                for chunk in response:
                    content = chunk.choices[0].delta.content
                    if content:
                        tokens_yielded = True
                        yield content
                return
            except Exception as e:
                last_error = e
                # If we already yielded tokens, do not retry or switch models midway
                if tokens_yielded:
                    raise e

                err_str = str(e)
                is_429 = "429" in err_str or "rate limit" in err_str.lower() or "tpm" in err_str.lower()
                if is_429 and attempt < max_retries - 1:
                    rotate_groq_key()
                    time.sleep(1.0)
                    continue

                is_model_error = (
                    "model_not_found" in err_str.lower()
                    or "decommissioned" in err_str.lower()
                    or "model" in err_str.lower()
                    or "not found" in err_str.lower()
                    or "404" in err_str
                )
                if is_model_error:
                    _mark_model_unavailable(current_model)
                    next_model = models_to_try[m_idx + 1] if m_idx + 1 < len(models_to_try) else None
                    if next_model:
                        logger.warning(f"Streaming model '{current_model}' unavailable ({e}). Falling back to '{next_model}'.")
                        time.sleep(0.2)
                    break

                if attempt < max_retries - 1:
                    rotate_groq_key()
                    time.sleep(0.5)
                    continue
                break

    raise RuntimeError(f"All LLM streaming attempts failed across models {models_to_try}. Last error: {last_error}")



def run_hybrid_rag_stream(question: str, repo_filter: Optional[Any] = None):
    import time
    logger.info(f"Starting streaming RAG pipeline for question: '{question}' (repo_filter={repo_filter})")
    ctx = prepare_rag_context(question, repo_filter=repo_filter)

    yield {
        "type": "diagnostics",
        "data": ctx["diagnostics"]
    }

    if not ctx["merged_context"].strip():
        yield {
            "type": "token",
            "content": "I couldn't find this information in your memory."
        }
        yield {
            "type": "done",
            "answer": "I couldn't find this information in your memory.",
            "sources": [],
            "repositories": [],
            "confidence": 0.0
        }
        return

    full_response = ""
    try:
        for chunk in stream_llm_with_retry(ctx["messages"]):
            full_response += chunk
            yield {
                "type": "token",
                "content": chunk
            }
    except Exception as e:
        error_msg = f"Error communicating with Groq: {e}"
        yield {
            "type": "token",
            "content": error_msg
        }
        yield {
            "type": "done",
            "answer": error_msg,
            "sources": [],
            "repositories": [],
            "confidence": 0.0
        }
        return

    result = parse_rag_response(full_response, ctx["sources"], ctx["repos"])
    total_duration = time.perf_counter() - ctx["start_time"]
    logger.info(f"Streaming RAG pipeline complete in {total_duration:.2f}s")

    yield {
        "type": "done",
        "answer": result["answer"],
        "sources": result["sources"],
        "repositories": result["repositories"],
        "confidence": result["confidence"]
    }


