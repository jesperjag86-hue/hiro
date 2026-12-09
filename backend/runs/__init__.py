"""The run service: HIRO inside Horizon.

The pipeline (``pipeline/``) reads one PDF and stores nothing. This service keeps
the *runs*: every invoice PDF it receives, the pipeline's answer, and whether an
employee stored the result. It

- takes PDFs from Horizon's mail handler (POST /inbox),
- reads each one with the pipeline API (POST /invoices), with this project's
  own settings (hyperparams.py),
- keeps the run in its own SQLite database (``RunStore``),
- reports each run to Horizon's board, with a link to its page: /runs/<id>,
- serves the runs to the web page (/api/runs/...), where an employee stores the
  result or reads the PDF again.

Horizon keeps only the card: status, one line of text and the link.

    python -m runs        # settings from environment variables (runs/settings.py)
"""
