"""python -m service   (settings from environment variables, see service/settings.py)"""

import logging
import os

import uvicorn

from production import refuse_unsafe
from service.api import create_service
from service.settings import RunServiceSettings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = RunServiceSettings.from_env(os.environ)
    refuse_unsafe(os.environ, demo_mode=settings.demo_mode, database_url=settings.database_url)  # HORIZON_ENV=prod
    uvicorn.run(create_service(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
