"""
citation_viewer.py
Renders the exact source page for a citation: for PDFs, the page is
rendered as an image with the matched snippet highlighted in place (via
PyMuPDF's text search on that page); for non-paginated formats (.docx,
.txt) there's no "page" concept, so the snippet is shown as text only.
This stays deliberately lightweight — no embedded PDF.js viewer — while
still giving the person the actual page, not just a text quote.
"""
from dataclasses import dataclass
from typing import Optional

import pymupdf

import document_manager

HIGHLIGHT_COLOR = (1, 0.84, 0.2)  # amber, matches .snippet-highlight in ui_styles.py


@dataclass
class CitationView:
    document_name: str
    file_type: str
    page_number: Optional[int]   # 1-indexed for display
    snippet: str
    page_image_png: Optional[bytes]  # None when the format has no page concept


def _find_snippet_rects(page, snippet: str):
    """Try progressively shorter prefixes of the snippet, since chunk text
    can include whitespace/formatting PyMuPDF's exact search won't match
    verbatim — this keeps the highlight useful even on an imperfect match."""
    candidates = [snippet.strip()]
    words = snippet.split()
    if len(words) > 12:
        candidates.append(" ".join(words[:12]))
    if len(words) > 6:
        candidates.append(" ".join(words[:6]))
    for candidate in candidates:
        if not candidate:
            continue
        rects = page.search_for(candidate)
        if rects:
            return rects
    return []


def get_citation_view(document_id: int, page_number: Optional[int], snippet: str) -> CitationView:
    doc_row = document_manager.get_document(document_id)
    file_type = doc_row["file_type"]
    name = doc_row["original_name"]

    if file_type != ".pdf" or page_number is None:
        return CitationView(document_name=name, file_type=file_type, page_number=page_number,
                             snippet=snippet, page_image_png=None)

    try:
        raw = document_manager.read_decrypted(document_id)
        pdf = pymupdf.open(stream=raw, filetype="pdf")
        if page_number < 0 or page_number >= len(pdf):
            return CitationView(document_name=name, file_type=file_type, page_number=None,
                                 snippet=snippet, page_image_png=None)
        page = pdf[page_number]
        rects = _find_snippet_rects(page, snippet)
        for r in rects:
            annot = page.add_highlight_annot(r)
            annot.set_colors(stroke=HIGHLIGHT_COLOR)
            annot.update()
        pix = page.get_pixmap(matrix=pymupdf.Matrix(1.6, 1.6))
        png_bytes = pix.tobytes("png")
        pdf.close()
        return CitationView(document_name=name, file_type=file_type, page_number=page_number + 1,
                             snippet=snippet, page_image_png=png_bytes)
    except Exception:
        # Rendering is a nice-to-have on top of the text answer — never let it break the page.
        return CitationView(document_name=name, file_type=file_type,
                             page_number=(page_number + 1) if page_number is not None else None,
                             snippet=snippet, page_image_png=None)
