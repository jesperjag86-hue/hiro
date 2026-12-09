"""PDF parser node: PDF file -> text per page.

Engines:
- "pymupdf":    local text layer, no OCR.
- "llamaparse": LlamaParse (LlamaCloud API). Sends the PDF to LlamaCloud;
                needs LLAMA_CLOUD_API_KEY (put it in .env). Does OCR itself.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from . import NodeOutput

if TYPE_CHECKING:
    from hyperparams import ParseParams


def parse_pdf(pdf: str | bytes, params: ParseParams, rt=None) -> NodeOutput:
    """``pdf`` is a path, or the PDF's bytes (HTTP uploads, nothing on disk)."""
    if params.engine == "pymupdf":
        pages = _parse_pymupdf(pdf, params)
    elif params.engine == "llamaparse":
        pages = _parse_llamaparse(pdf, params, rt)
    else:
        raise NotImplementedError(f"Parser engine '{params.engine}' is not implemented")

    text = "\n".join(pages)
    if not text.strip():
        raise ValueError("No text found (scanned PDF? use engine='llamaparse' with ocr=True)")
    return NodeOutput(result={"page_count": len(pages), "pages": pages, "text": text})


def _parse_pymupdf(pdf: str | bytes, params: ParseParams) -> list[str]:
    if params.ocr:
        raise NotImplementedError("OCR is not available with pymupdf; use engine='llamaparse'")

    import pymupdf

    opened = pymupdf.open(stream=pdf, filetype="pdf") if isinstance(pdf, bytes) else pymupdf.open(pdf, filetype="pdf")
    with opened as doc:
        return [page.get_text("text", sort=True) for page in doc]


def _parse_llamaparse(pdf: str | bytes, params: ParseParams, rt) -> list[str]:
    if params.result_type not in ("markdown", "text"):
        raise ValueError("engine='llamaparse' needs result_type 'markdown' or 'text'")
    options = {"result_type": params.result_type, "disable_ocr": not params.ocr}
    if params.language is not None:
        options["language"] = params.language
    if params.tier is not None:
        options["tier"] = params.tier
        options["version"] = params.tier_version or "latest"

    make_parser = getattr(rt, "llamaparse", None) or default_llamaparse
    parser = make_parser(**options)
    if isinstance(pdf, bytes):  # LlamaParse needs a file name with raw bytes
        result = parser.parse(pdf, extra_info={"file_name": "invoice.pdf"})
    else:
        result = parser.parse(pdf)
    docs = (
        result.get_markdown_documents(split_by_page=True)
        if params.result_type == "markdown"
        else result.get_text_documents(split_by_page=True)
    )
    return [d.text or "" for d in docs]


def default_llamaparse(**options: Any):
    """A LlamaParse client; the API key comes from LLAMA_CLOUD_API_KEY."""
    if not os.environ.get("LLAMA_CLOUD_API_KEY"):
        raise RuntimeError("LLAMA_CLOUD_API_KEY is not set: add it to the .env file")
    from llama_cloud_services import LlamaParse

    return LlamaParse(verbose=False, **options)
