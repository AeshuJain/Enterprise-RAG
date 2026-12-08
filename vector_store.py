"""
vector_store.py
Wraps ChromaDB with one collection PER WORKSPACE, so a query in one
workspace can never retrieve chunks from another tenant's documents —
isolation is enforced at the storage layer, not just in application logic.

Within a workspace, restricted documents are further filtered out of
retrieval unless the caller explicitly passes their ids in
allowed_document_ids (see rag_service.py, which computes that set from
rbac.can_view_document for the current user).
"""
from functools import lru_cache
from typing import List, Optional

from langchain_community.vectorstores import Chroma
from langchain_core.documents import Document
from langchain_huggingface import HuggingFaceEmbeddings

import config


@lru_cache(maxsize=1)
def get_embeddings() -> HuggingFaceEmbeddings:
    # Runs locally (no network calls) — keeps study material off third-party servers.
    return HuggingFaceEmbeddings(model_name=config.EMBEDDING_MODEL)


def _collection_name(workspace_id: int) -> str:
    return f"workspace_{workspace_id}"


def get_vectorstore(workspace_id: int) -> Chroma:
    return Chroma(
        collection_name=_collection_name(workspace_id),
        persist_directory=str(config.VECTOR_DB_DIR),
        embedding_function=get_embeddings(),
    )


def add_chunks(workspace_id: int, document_id: int, version_number: int, chunks: List[Document]) -> int:
    """Tags every chunk with document_id/version so it can be filtered by
    access control and so old versions can be purged on re-upload."""
    if not chunks:
        return 0
    for i, chunk in enumerate(chunks):
        chunk.metadata["document_id"] = document_id
        chunk.metadata["version"] = version_number
        chunk.metadata["chunk_index"] = i

    vs = get_vectorstore(workspace_id)
    ids = [f"doc{document_id}_v{version_number}_c{i}" for i in range(len(chunks))]
    vs.add_documents(chunks, ids=ids)
    return len(chunks)


def delete_document_chunks(workspace_id: int, document_id: int):
    vs = get_vectorstore(workspace_id)
    try:
        vs._collection.delete(where={"document_id": document_id})
    except Exception:
        pass  # collection may not exist yet / already empty


def similarity_search(workspace_id: int, query: str, k: int,
                       allowed_document_ids: Optional[List[int]]) -> List[Document]:
    """allowed_document_ids=None means 'no restriction beyond workspace'
    (used for admins/owners); an empty list means 'nothing visible'."""
    vs = get_vectorstore(workspace_id)
    where = None
    if allowed_document_ids is not None:
        if not allowed_document_ids:
            return []
        where = {"document_id": {"$in": allowed_document_ids}}
    return vs.similarity_search(query, k=k, filter=where)
