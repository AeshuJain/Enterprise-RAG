"""
rag_service.py
Core retrieval + generation for Smart Search:
- answer_question(): single-turn or follow-up Q&A, access-controlled,
  conversation-aware, logged to search analytics for gap detection.
- compare_documents(): retrieves context PER SELECTED DOCUMENT separately
  (so a thin document doesn't get drowned out by a thick one) and asks the
  model to produce a structured comparison.

Every answer's sources carry document_id + page + a text snippet, which is
what citation_viewer.py uses to jump to the right PDF page.
"""
from typing import List, Optional

import analytics
import audit
import config
import conversation
import document_manager
import llm_service
import security
import vector_store

ANSWER_PROMPT = """You are an enterprise document assistant. Answer the question using ONLY the context
below, which comes from the company's own documents. If the answer isn't in the context, say so plainly
rather than guessing — do not invent facts, figures, or clauses.

{history_block}
Context:
{context}

Question: {question}

Give a clear, well-structured answer. Reference source file names inline where relevant (e.g. "per
vendor_contract_2026.pdf").
Answer:"""

COMPARE_PROMPT = """You are an enterprise document assistant. Compare the documents below and answer the
user's question, using ONLY the provided context. Structure your answer with a short summary followed by
a clear comparison (use a markdown table if it helps), explicitly noting agreements, differences, and
anything present in one document but missing from another. If information needed to answer is not present
in the context, say so plainly.

{context}

Question: {question}

Comparison:"""


def _snippet(text: str, length: int = 280) -> str:
    text = text.strip().replace("\n", " ")
    return text if len(text) <= length else text[:length] + "…"


def _chunk_to_source(chunk) -> dict:
    return {
        "document_id": chunk.metadata.get("document_id"),
        "source_file": chunk.metadata.get("source_file", "unknown"),
        "page": chunk.metadata.get("page"),
        "snippet": _snippet(chunk.page_content),
    }


def answer_question(actor: dict, workspace_id: int, question: str,
                     conversation_id: Optional[int] = None) -> dict:
    doc_ids = document_manager.allowed_document_ids(actor, workspace_id)

    docs = vector_store.similarity_search(
        workspace_id, question, k=config.TOP_K_RESULTS, allowed_document_ids=doc_ids
    )

    analytics.log_query(actor, workspace_id, question, hit_count=len(docs), mode="search")
    audit.log_event("query.ask", user=actor, workspace_id=workspace_id, resource_type="query",
                     details={"question": security.redact_for_log(question), "hits": len(docs)})

    if not docs:
        return {
            "answer": "I couldn't find anything relevant in the documents you have access to. "
                      "Try rephrasing, or check with a workspace admin about which documents are shared with you.",
            "sources": [],
            "found": False,
        }

    history_block = ""
    if conversation_id:
        history = conversation.build_history_context(conversation_id)
        if history:
            history_block = f"Prior conversation (for resolving follow-up questions):\n{history}\n\n"

    context = "\n\n---\n\n".join(
        f"[{d.metadata.get('source_file', 'unknown')}] {d.page_content}" for d in docs
    )
    prompt = ANSWER_PROMPT.format(history_block=history_block, context=context, question=question)

    try:
        answer_text = llm_service.generate(prompt)
    except (llm_service.OllamaUnavailable, llm_service.LLMConfigurationError) as exc:
        return {"answer": f"LLM configuration notice: {exc}", "sources": [], "found": False}
    except Exception as exc:
        return {"answer": f"Unable to generate answer right now ({exc}).", "sources": [], "found": False}

    sources = [_chunk_to_source(d) for d in docs]
    # de-duplicate by (document, page) while preserving order
    seen = set()
    unique_sources = []
    for s in sources:
        key = (s["document_id"], s["page"])
        if key not in seen:
            seen.add(key)
            unique_sources.append(s)

    return {"answer": answer_text, "sources": unique_sources, "found": True}


def compare_documents(actor: dict, workspace_id: int, document_ids: List[int], question: str) -> dict:
    allowed = document_manager.allowed_document_ids(actor, workspace_id)
    if allowed is not None:
        document_ids = [d for d in document_ids if d in allowed]
    if len(document_ids) < 2:
        return {"answer": "Pick at least two documents you have access to in order to compare them.",
                "sources": [], "found": False}

    context_blocks = []
    all_sources = []
    total_hits = 0
    for doc_id in document_ids:
        doc_row = document_manager.get_document(doc_id)
        chunks = vector_store.similarity_search(
            workspace_id, question, k=config.TOP_K_PER_DOCUMENT, allowed_document_ids=[doc_id]
        )
        total_hits += len(chunks)
        label = doc_row["original_name"] if doc_row else f"document {doc_id}"
        body = "\n\n".join(c.page_content for c in chunks) or "(no matching content found in this document)"
        context_blocks.append(f"=== {label} ===\n{body}")
        all_sources.extend(_chunk_to_source(c) for c in chunks)

    analytics.log_query(actor, workspace_id, question, hit_count=total_hits, mode="compare")
    audit.log_event("query.compare", user=actor, workspace_id=workspace_id, resource_type="query",
                     details={"question": security.redact_for_log(question), "document_ids": document_ids,
                               "hits": total_hits})

    if total_hits == 0:
        return {"answer": "None of the selected documents contain content relevant to that question.",
                "sources": [], "found": False}

    prompt = COMPARE_PROMPT.format(context="\n\n".join(context_blocks), question=question)

    try:
        answer_text = llm_service.generate(prompt)
    except (llm_service.OllamaUnavailable, llm_service.LLMConfigurationError) as exc:
        return {"answer": f"LLM configuration notice: {exc}", "sources": [], "found": False}
    except Exception as exc:
        return {"answer": f"Unable to generate comparison right now ({exc}).", "sources": [], "found": False}

    seen = set()
    unique_sources = []
    for s in all_sources:
        key = (s["document_id"], s["page"])
        if key not in seen:
            seen.add(key)
            unique_sources.append(s)

    return {"answer": answer_text, "sources": unique_sources, "found": True}