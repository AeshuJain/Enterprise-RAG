"""
document_processor.py
Loads .txt / .pdf / .docx files and splits them into retrieval-ready chunks.
Adapted from the original study-assistant sample; operates on a local
(temporary, decrypted) file path so it stays agnostic of how the caller
stores the document at rest.
"""
from pathlib import Path
from typing import Any, Dict, List

from langchain_community.document_loaders import Docx2txtLoader, PyPDFLoader, TextLoader
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

import config


class DocumentProcessor:
    def __init__(self, chunk_size: int = config.CHUNK_SIZE, chunk_overlap: int = config.CHUNK_OVERLAP):
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            separators=["\n\n", "\n", ". ", " ", ""],
        )

    @staticmethod
    def detect_file_type(file_path: str) -> str:
        return Path(file_path).suffix.lower()

    def load_document(self, file_path: str, metadata: Dict[str, Any] = None) -> List[Document]:
        file_type = self.detect_file_type(file_path)

        if file_type == ".txt":
            documents = TextLoader(file_path, encoding="utf-8").load()
        elif file_type == ".pdf":
            documents = PyPDFLoader(file_path).load()
            if sum(len(d.page_content) for d in documents) < 50:
                raise ValueError(
                    "This PDF appears to be scanned/image-only with no extractable text. "
                    "OCR is not enabled in this deployment — upload a text-based PDF or a .docx/.txt export."
                )
        elif file_type == ".docx":
            documents = Docx2txtLoader(file_path).load()
        else:
            raise ValueError(f"Unsupported file type: {file_type}")

        for doc in documents:
            if metadata:
                doc.metadata.update(metadata)
            doc.metadata["file_type"] = file_type

        return documents

    def split_documents(self, documents: List[Document]) -> List[Document]:
        return self.text_splitter.split_documents(documents)

    def process_file(self, file_path: str, metadata: Dict[str, Any] = None) -> List[Document]:
        documents = self.load_document(file_path, metadata)
        return self.split_documents(documents)


def validate_file(file_path: str) -> bool:
    p = Path(file_path)
    if not p.exists():
        return False
    return p.suffix.lower() in config.SUPPORTED_FORMATS
