"""Start JARVIS: `python -m app`. Always binds to 127.0.0.1 (validated in Settings)."""

from __future__ import annotations

import sys

import uvicorn
from pydantic import ValidationError

from . import __version__
from .config import get_settings


def main() -> int:
    try:
        settings = get_settings()
    except ValidationError as exc:
        print("Configuration error (check .env / JARVIS_* variables):", file=sys.stderr)
        for error in exc.errors():
            field = ".".join(str(part) for part in error.get("loc", ()))
            print(f"  - JARVIS_{field.upper()}: {error.get('msg')}", file=sys.stderr)
        return 2

    from .crash import install as install_crash_reports

    install_crash_reports(settings)  # 0.6.1: data/crash/*.json for unhandled errors, fault.log for hard crashes
    print(
        f"JARVIS {__version__} starting on http://{settings.host}:{settings.port} "
        f"(provider={settings.provider}, db={settings.resolved_db_path})",
        flush=True,
    )
    uvicorn.run(
        "app.main:app",
        host=settings.host,
        port=settings.port,
        workers=1,
        reload=False,
        proxy_headers=False,
        server_header=False,
        log_level="info",
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
