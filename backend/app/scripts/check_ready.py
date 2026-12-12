import os
from urllib.error import URLError
from urllib.request import urlopen


def main() -> None:
    try:
        port = int(os.environ["UVICORN_PORT"])
        with urlopen(f"http://127.0.0.1:{port}/health/ready") as response:
            if response.status != 200:
                raise SystemExit(1)
    except (KeyError, ValueError, URLError):
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()
