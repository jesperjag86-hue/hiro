from pipeline.realistic import sample_specs
from pipeline.samples import basic_samples


def test_sample_data_layout(repo_root):
    data = repo_root / ".data"
    pdfs = {p.relative_to(data).as_posix() for p in data.glob("*/*.pdf")}
    expected = set(basic_samples()) | {f"{s.folder}/{s.filename}" for s in sample_specs()}
    assert pdfs == expected


def test_outputs_are_gitignored(repo_root):
    ignore = (repo_root / ".gitignore").read_text()
    assert ".run/" in ignore and ".cache/" in ignore


def test_langgraph_importable():
    import langgraph.graph  # noqa: F401
