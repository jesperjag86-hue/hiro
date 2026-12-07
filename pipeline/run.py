"""CLI: python -m pipeline.run [--config configs/default.yaml]"""

from __future__ import annotations

import argparse
import json
import sys

from .hyperparams import load_config
from .runner import run_pipeline


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Run the cached invoice pipeline.")
    ap.add_argument("--config", default="configs/default.yaml", help="YAML hyperparameter file")
    ap.add_argument("--data", default=".data", help="input folder, one subfolder per company")
    ap.add_argument("--runs", default=".run", help="where run folders are created")
    ap.add_argument("--cache", default=".cache", help="node result cache")
    ap.add_argument("--max-concurrency", type=int, default=None, help="override run.max_concurrency")
    args = ap.parse_args(argv)

    cfg = load_config(args.config)
    record = run_pipeline(
        cfg,
        data_dir=args.data,
        run_root=args.runs,
        cache_root=args.cache,
        max_concurrency=args.max_concurrency,
    )
    s = record["summary"]
    print(f"Run folder: {record['run_dir']}")
    print(
        f"PDFs: {s['pdfs']}  ok: {s['ok']}  partial: {s['partial']}  failed: {s['failed']}  "
        f"cache hits: {s['cache_hits']}  misses: {s['cache_misses']}  "
        f"LLM calls: {s['llm_calls']}  tokens in/out: {s['input_tokens']}/{s['output_tokens']}"
    )
    for f in s["failures"]:
        print(f"  FAIL {f['pdf_path']}: {json.dumps(f['errors'])}", file=sys.stderr)
    return 0 if s["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
