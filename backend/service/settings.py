"""The run service's settings. These are about where it runs, not how a PDF is
read: reading is configured in hyperparams.py, as always."""

from __future__ import annotations

from dataclasses import dataclass, fields
from typing import Any, Mapping


@dataclass(frozen=True)
class RunServiceSettings:
    """Defaults are for running it locally next to `make dev-api`. In Docker every
    value comes from an environment variable of the same name in upper case
    (DATABASE_URL, PUBLIC_URL, PIPELINE_URL, ...)."""

    # HIRO's database: the PDFs, runs and reads (database/). PostgreSQL in Docker and
    # on Azure (postgresql://user:password@host:5432/hiro?sslmode=require); SQLite locally.
    database_url: str = "sqlite:///.runs-data/runs.db"
    # The database password, kept out of DATABASE_URL: from DATABASE_PASSWORD or, if that is
    # not set, HIRO_DB_PASSWORD (this project's .env, which Horizon passes to the container).
    # Added to a PostgreSQL DATABASE_URL that has no password of its own.
    database_password: str = ""
    # Where the documents' bytes go (integrations/documents.py): file:///data/documents (Docker),
    # azure://<account>/<container> (Azure); empty: in the database (tests, local development).
    documents_url: str = ""
    # Retention: a stored run's document is removed this many days after it was stored (the run
    # and its reads stay). 0: kept forever. python -m database retention (the migrate step runs it).
    document_retention_days: int = 0
    # True: bring the database to the latest revision when the service starts (tests, make dev);
    # Docker and Azure set False: the migrate step (python -m database upgrade) has done it.
    migrate_on_start: bool = True
    host: str = "127.0.0.1"
    port: int = 8011  # locally (make dev-runs); 8001 in Docker
    # How browsers reach the web page; each run's link on Horizon's board starts with it.
    public_url: str = "http://localhost:8080"
    pipeline_url: str = "http://localhost:8010"  # the pipeline API (python main.py --serve)
    pipeline_timeout: float = 600  # seconds per PDF (LLM calls can wait on rate limits)
    # The built web page (frontend/dist), served by this service with the pipeline's API under
    # /api (service/web.py); /app/web in the image. Empty: no page (make dev: Vite serves it).
    web_dir: str = ""
    horizon_url: str = ""  # Horizon's API, e.g. http://horizon:3000; empty: nothing is reported
    horizon_api_key: str = ""  # HIRO's key from Horizon's Admin page
    horizon_public_url: str = ""  # Horizon's board for the "← Horizon" link
    inbox_token: str = ""  # the mail handler's token for POST /inbox; empty: /inbox is off
    demo_mode: bool = False  # Horizon's demo controls (pause, reset) may reach this service
    demo_control_token: str = ""
    read_workers: int = 1  # PDFs read at the same time
    poll_seconds: float = 2  # how often waiting runs and Horizon updates are checked
    max_pdf_mb: float = 25  # the pipeline refuses more
    retry_seconds: tuple[int, ...] = (5, 15, 30, 60)  # waits before resending to Horizon
    # HIPPO, to check an invoice's lines against the policies it stored (GET /api/records,
    # with inbox_token); empty: that check is off. In Docker: http://hippo:8002
    hippo_url: str = ""
    due_warning_days: int = 7  # an invoice not stored and due within this many days gets a warning

    @property
    def horizon_configured(self) -> bool:
        return bool(self.horizon_url and self.horizon_api_key)

    def run_url(self, run_id: str) -> str:
        """The link on the run's card in Horizon."""
        return f"{self.public_url.rstrip('/')}/runs/{run_id}"

    def database(self) -> str:
        """DATABASE_URL with the password filled in (when it has none of its own)."""
        from sqlalchemy.engine import make_url

        url = make_url(self.database_url)
        if not self.database_password or url.password or url.get_backend_name() != "postgresql":
            return self.database_url
        return url.set(password=self.database_password).render_as_string(hide_password=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str]) -> RunServiceSettings:
        values: dict[str, Any] = {}
        if not env.get("DATABASE_PASSWORD") and env.get("HIRO_DB_PASSWORD"):
            values["database_password"] = env["HIRO_DB_PASSWORD"]
        for f in fields(cls):
            raw = env.get(f.name.upper())
            if raw is None or raw == "":
                continue
            default = getattr(cls(), f.name)
            if isinstance(default, bool):
                values[f.name] = raw.strip().lower() == "true"
            elif isinstance(default, tuple):
                values[f.name] = tuple(int(x) for x in raw.split(","))
            else:
                values[f.name] = type(default)(raw)
        return cls(**values)
