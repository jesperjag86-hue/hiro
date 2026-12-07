from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_sample_data_layout():
    pdfs = sorted(p.relative_to(ROOT / ".data").as_posix() for p in (ROOT / ".data").glob("*/*.pdf"))
    assert pdfs == [
        "acme_ab/invoice_2026_001.pdf",
        "acme_ab/invoice_2026_002.pdf",
        "nordic_supply/invoice_8841.pdf",
    ]


def test_outputs_are_gitignored():
    ignore = (ROOT / ".gitignore").read_text()
    assert ".run/" in ignore and ".cache/" in ignore


def test_langgraph_importable():
    import langgraph.graph  # noqa: F401
