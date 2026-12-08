"""python -m runs   (settings from environment variables, see runs/settings.py)"""

import logging
import os

import uvicorn

from .service import create_service
from .settings import RunServiceSettings


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = RunServiceSettings.from_env(os.environ)
    uvicorn.run(create_service(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
