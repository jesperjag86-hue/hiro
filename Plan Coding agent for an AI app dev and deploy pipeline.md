# Plan: Coding agent build of a cached PDF invoice pipeline

Dec 7, 2026 · @Jesper jæger

## Goal

A coding agent builds a Python pipeline that parses invoice PDFs, extracts dates and amounts, and hands the results to a downstream LLM agent. Every step is a node configured by a hyperparameter class; the hash of that config decides whether a result is computed or loaded from an earlier run. Every PDF runs in parallel.

The pipeline is a directed acyclic graph (DAG) built with LangGraph: each step is a node, a shared state object carries results from node to node, and LangGraph's `Send` API starts one branch per PDF so all invoices run in parallel. Caching stays our own, keyed on the PDF and the hyperparameter hash.

Scope for version 1:

- Invoices only, read from `.data/<company>/`
- Three nodes: PDF parser, date extractor, amount extractor, then a handoff to the downstream LLM agent
- Content-hashed caching of every node result
- One process per PDF, run in parallel

## Folder layout

Input PDFs live in `.data/` with one folder per company; each run gets a timestamped folder in `.run/`; node results are stored once in `.cache/` under their hash so any later run can reuse them.

```
project/
  .data/
    acme_ab/
      invoice_2026_001.pdf
      invoice_2026_002.pdf
    nordic_supply/
      invoice_8841.pdf
  .run/
    2026-12-07T14-05-12/
      run.json              # hyperparameters, their hashes, git commit, start/end time
      acme_ab/
        invoice_2026_001/
          parse.json        # pointer: hash + cache hit or miss
          dates.json
          amounts.json
          handoff.json      # what was sent to the downstream LLM agent
  .cache/
    parse/<hash>/result.json
    dates/<hash>/result.json
    amounts/<hash>/result.json
  pipeline/
    hyperparams.py          # one dataclass per node
    nodes/                  # parse.py, dates.py, amounts.py
    graph.py                # LangGraph graphs
    runner.py               # parallel execution
  tests/
```

A run folder is a readable record of what happened; it holds small pointers, not copies, so reruns cost no disk.

## Node graph

Each PDF flows through the same small DAG; the highlighted nodes each have a hyperparameter class and a cached result.

&#91;embedded content: node graph per PDF · 3 hashed nodes, 1 handoff\]

Before a node runs, it computes its key from its params and its inputs; if that key is already in `.cache/`, the stored result is loaded instead. New nodes (for example a supplier or VAT extractor) are added as one more LangGraph node and edge in graph.py; nothing else changes.

## Hyperparameter classes and hashing

Each node has one frozen dataclass in `hyperparams.py`; a node's cache key combines its own settings with the PDF's content and its upstream nodes' keys, so changing the parser invalidates everything after it, but changing only the amount extractor reuses the parse.

```python
@dataclass(frozen=True)
class ParseParams:
    engine: str = "pymupdf"        # or "pdfplumber", "docling", "llm-vision"
    ocr: bool = False
    version: str = "1"             # bump when parser code changes

@dataclass(frozen=True)
class DateParams:
    model: str = "claude-haiku-5-5"
    prompt_id: str = "dates_v1"
    temperature: float = 0.0
    version: str = "1"

@dataclass(frozen=True)
class AmountParams:
    model: str = "claude-haiku-5-5"
    prompt_id: str = "amounts_v1"
    currency_default: str = "DKK"
    temperature: float = 0.0
    version: str = "1"
```

The cache key is built like this:

1. Serialize the dataclass to canonical JSON (sorted keys, no whitespace) plus the class name.
2. Add the inputs: the SHA-256 of the PDF bytes for the parser, the upstream node's cache key for every other node.
3. Add the text of any prompt file the node uses, so editing a prompt changes the key.
4. SHA-256 the result; the first 16 hex characters name the folder in `.cache/<node>/`.

The PDF is hashed by content, not by file name, so a renamed or duplicated invoice still hits the cache.

## LangGraph wiring, caching and parallel runs

The run is two LangGraph graphs: an outer graph that finds the PDFs and sends one branch per PDF, and an inner per-invoice graph whose nodes are wrapped by our own cache.

```python
class InvoiceState(TypedDict):                  # one branch = one PDF
    pdf_path: str
    company: str
    run_dir: str
    parsed: dict
    dates: dict
    amounts: dict
    results: Annotated[list[dict], operator.add]

class RunState(TypedDict):                      # the whole run
    run_dir: str
    pdfs: list[dict]
    results: Annotated[list[dict], operator.add]  # merged from all branches

def fan_out(state: RunState):
    return [Send("process_invoice", {**pdf, "run_dir": state["run_dir"]})
            for pdf in state["pdfs"]]

invoice = StateGraph(InvoiceState)
invoice.add_node("parse", cached(parse, ParseParams()))
invoice.add_node("dates", cached(extract_dates, DateParams()))
invoice.add_node("amounts", cached(extract_amounts, AmountParams()))
invoice.add_node("handoff", handoff)        # to the downstream LLM agent
invoice.add_edge(START, "parse")
invoice.add_edge("parse", "dates")
invoice.add_edge("parse", "amounts")
invoice.add_edge(["dates", "amounts"], "handoff")
invoice.add_edge("handoff", END)

run = StateGraph(RunState)
run.add_node("discover", list_pdfs)          # walks .data/*/
run.add_node("process_invoice", invoice.compile())
run.add_edge(START, "discover")
run.add_conditional_edges("discover", fan_out, ["process_invoice"])
run.add_edge("process_invoice", END)
```

What happens when a run starts:

1. `python -m pipeline.run` creates `.run/<timestamp>/`, writes `run.json` with every hyperparameter class and its hash, and invokes the outer graph.
2. `discover` lists every PDF under `.data/*/`; `fan_out` returns one `Send` per PDF, and LangGraph runs those branches in parallel. `max_concurrency` in the run config caps how many run at once.
3. Inside a branch, `cached(...)` wraps each node: it computes the key, loads `.cache/<node>/<key>/result.json` if it exists, and otherwise runs the node and stores the result (temp file, then rename, so parallel branches cannot corrupt it).
4. Each node writes a pointer file into the run folder, marking a cache hit or miss.
5. Each branch's `handoff` adds one entry to `results`; the reducer merges all branches, and the run writes its summary (PDFs, hits, misses, failures, tokens) to `run.json`.

Design notes:

- **Own cache, not LangGraph's.** LangGraph has node caching, but our key must follow the hyperparameter-class hash and the PDF content, and results must be readable files on disk.
- **One bad PDF stays local.** `cached(...)` catches a node's exception and records it in `results`; otherwise one failure would stop the whole LangGraph run.
- **Concurrency model.** LangGraph runs branches concurrently in one process, which suits LLM calls that wait on the network. If parsing scanned PDFs turns out CPU-heavy, the parse node hands that work to a process pool.
- **Rate limits.** The date and amount nodes share one rate limiter so parallel branches stay under the API's limits.

Source: [LangGraph Send API docs](https://docs.langchain.com/oss/python/langgraph/graph-api-send-command).

## Phased tasks for the coding agent

The agent builds in five steps, one pull request each, and moves on only when the step's check passes.

1. **Skeleton and data layout**
   - Repo with `pipeline/`, `tests/`, `configs/`, `.data/` with 2 sample companies and 3 sample invoices, `.run/` and `.cache/` in `.gitignore`; `langgraph` as a dependency
   - Check: `pytest` runs green on a fresh clone
2. **Hyperparameters and hashing**
   - The three dataclasses, canonical JSON, the key function, and YAML config loading
   - Check: tests prove the same config gives the same key, any field change gives a new key, and a parser change changes every downstream key
3. **Nodes and the per-invoice graph**
   - `InvoiceState`, the parse, date and amount node functions, the `cached(...)` wrapper, and the inner `StateGraph`
   - Check: one sample invoice yields an invoice date, due date, net, VAT and total that match a hand-written expected file
4. **Cache and run folders**
   - Cache lookup, atomic writes, the `.run/<timestamp>/` record and `run.json` summary
   - Check: a second run with unchanged config shows 100% cache hits and makes zero LLM calls
5. **Parallel run and handoff**
   - The outer graph with `discover` and `Send` fan-out, `max_concurrency`, the shared rate limiter, per-PDF error capture, and the handoff to the downstream LLM agent
   - Check: 50 sample PDFs finish faster than with `max_concurrency=1`, one deliberately broken PDF fails alone, and the handoff file validates against its schema

**Rules the agent follows** (written into `CLAUDE.md`): every node change bumps its `version` field; never edit files in `.cache/` by hand; never commit real invoices; run `pytest` before every PR.

## Open questions

The agent can start steps 1 and 2 with the defaults above while these are open.

- [ ] Should cached results live in a shared `.cache/` (as planned, with pointers in each `.run/` folder) or inside earlier `.run/` folders, found through an index?
- [ ] Which PDF parser: a text parser (PyMuPDF, pdfplumber), Docling, or an LLM reading page images? Are some invoices scanned?
- [ ] Should date and amount extraction use an LLM, rules, or both? Default currency DKK is a guess.
- [ ] What is the downstream LLM agent, and what format does it expect? Should it be a LangGraph node in the same graph?
- [ ] Repo: a new private GitHub repo?
