"""HIRO's database steps, from the same settings as the service (environment variables:
DATABASE_URL, DATABASE_PASSWORD or HIRO_DB_PASSWORD, DOCUMENTS_URL, DOCUMENT_RETENTION_DAYS).

    python -m database upgrade             to the latest revision; then the documents still in
                                           the database move to the document store (DOCUMENTS_URL)
    python -m database retention           remove stored runs' documents after DOCUMENT_RETENTION_DAYS
    python -m database status              the revision the database is at, and the latest
    python -m database upgrade retention   several, in order (the migrate step in Docker)
"""

from __future__ import annotations

import logging
import os
import sys

from integrations.documents import document_store
from service.settings import RunServiceSettings

from . import RunStore, current, head, is_latest, upgrade, engine_for

log = logging.getLogger("hiro.database")


def main(argv: list[str]) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    commands = argv or ["status"]
    unknown = [c for c in commands if c not in ("upgrade", "retention", "status")]
    if unknown:
        print(__doc__, file=sys.stderr)
        return 2
    settings = RunServiceSettings.from_env(os.environ)
    engine = engine_for(settings.database())
    for command in commands:
        if command == "status":
            print(f"at {current(engine) or 'nothing (an empty or pre-Alembic database)'}, latest {head()}")
        elif command == "upgrade":
            ran = upgrade(engine)
            log.info("Upgraded: old steps %s, revisions %s; now at %s", ran["legacy"] or "none",
                     ran["revisions"] or "none", current(engine))
            store = RunStore(settings.database(), documents=document_store(settings.documents_url), migrate=False)
            log.info("Documents moved to the document store: %d", store.move_documents_out())
        elif command == "retention":
            store = RunStore(settings.database(), documents=document_store(settings.documents_url), migrate=False)
            days = settings.document_retention_days
            log.info("Retention (%s): %d documents removed", f"{days} days" if days else "off",
                     store.remove_expired_documents(days))
    return 0 if is_latest(engine) else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
