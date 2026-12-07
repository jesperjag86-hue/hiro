"""Generate six realistic-looking synthetic invoices into .data/.

    uv run python -m scripts.make_realistic_invoices
"""

from pathlib import Path

from pipeline.realistic import make_realistic

if __name__ == "__main__":
    root = Path(__file__).resolve().parent.parent
    for p in make_realistic(root / ".data"):
        print(p.relative_to(root))
