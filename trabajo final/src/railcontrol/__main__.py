"""``python -m railcontrol`` arranca la API."""

import uvicorn

from railcontrol.config import get_settings


def main() -> None:
    s = get_settings()
    uvicorn.run("railcontrol.api.main:app", host=s.api_host, port=s.api_port)


if __name__ == "__main__":
    main()
