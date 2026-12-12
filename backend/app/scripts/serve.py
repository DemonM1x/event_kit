import os
from pathlib import Path

import uvicorn

from app.core.config import ConfigError, load_runtime_config


def main() -> None:
    try:
        config = load_runtime_config()
        host = os.environ["UVICORN_HOST"]
        port = int(os.environ["UVICORN_PORT"])
        if not host or not 1 <= port <= 65535:
            raise ValueError
    except (ConfigError, KeyError, ValueError):
        raise SystemExit("Invalid EventKit server configuration") from None
    development = config.environment == "development"
    uvicorn.run(
        "app.main:create_runtime_app",
        factory=True,
        host=host,
        port=port,
        proxy_headers=False,
        access_log=False,
        server_header=False,
        reload=development,
        reload_dirs=[str(Path(__file__).resolve().parents[1])] if development else None,
        log_level=config.backend.log_level.lower(),
    )


if __name__ == "__main__":
    main()
