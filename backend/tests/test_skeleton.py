from dummy_data.basic import basic_samples
from dummy_data.insurance import insurance_specs
from dummy_data.realistic import sample_specs


def test_sample_data_layout(sample_data):
    data = sample_data
    pdfs = {p.relative_to(data).as_posix() for p in data.glob("*/*.pdf")}
    expected = set(basic_samples()) | {f"{s.folder}/{s.filename}" for s in [*sample_specs(), *insurance_specs()]}
    assert pdfs == expected
    for pdf in pdfs:  # every invoice has its answer file next to it
        assert (data / pdf).with_suffix(".json").is_file(), pdf


def test_outputs_are_gitignored(repo_root):
    ignore = (repo_root / ".gitignore").read_text()
    assert ".run/" in ignore and ".cache/" in ignore


def test_langgraph_importable():
    import langgraph.graph  # noqa: F401


def test_invoices_are_not_tracked_by_git(repo_root):
    ignore = (repo_root / ".gitignore").read_text().splitlines()
    assert ".data/" in ignore and ".env" in ignore
