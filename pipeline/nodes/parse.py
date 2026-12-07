"""PDF parser node: PDF file -> plain text per page."""

from __future__ import annotations

from ..hyperparams import ParseParams
from . import NodeOutput


def parse_pdf(pdf_path: str, params: ParseParams, rt=None) -> NodeOutput:
    if params.engine != "pymupdf":
        raise NotImplementedError(f"Parser engine '{params.engine}' is not implemented yet")
    if params.ocr:
        raise NotImplementedError("OCR is not implemented yet")

    import pymupdf

    with pymupdf.open(pdf_path, filetype="pdf") as doc:
        pages = [page.get_text("text", sort=True) for page in doc]

    text = "\n".join(pages)
    if not text.strip():
        raise ValueError("No text layer found (scanned PDF? enable OCR once implemented)")
    return NodeOutput(result={"page_count": len(pages), "pages": pages, "text": text})
