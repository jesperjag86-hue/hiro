"""Regenerate the synthetic sample invoices in .data/ and the handoff schema.

    uv run python -m scripts.make_samples
"""

from pathlib import Path

from pipeline.handoff import write_schema
from pipeline.samples import make_samples

if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    for p in make_samples(root / ".data"):
        print(p.relative_to(root))
    write_schema(root / "schemas" / "handoff.schema.json")
    print("schemas/handoff.schema.json")
