"""get_time(timezone?) -> ISO timestamp in an IANA timezone (FR-02)."""

from __future__ import annotations

from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import Field

from .registry import ToolArgs, ToolContext, ToolError

TZ_PATTERN = r"^[A-Za-z][A-Za-z0-9_+\-]*(?:/[A-Za-z0-9_+\-]+){0,2}$"


class GetTimeArgs(ToolArgs):
    timezone: str | None = Field(default=None, max_length=64, pattern=TZ_PATTERN)


def get_time(ctx: ToolContext, args: GetTimeArgs) -> dict[str, Any]:
    tz_name = args.timezone or ctx.settings.timezone
    try:
        tz = ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ToolError("invalid_timezone") from exc
    now_utc = ctx.clock()
    local = now_utc.astimezone(tz)
    return {
        "iso": local.isoformat(timespec="seconds"),
        "timezone": tz_name,
        "local_time": local.strftime("%H:%M"),
        "local_date": local.strftime("%Y-%m-%d"),
        "utc": now_utc.astimezone(ZoneInfo("UTC")).isoformat(timespec="seconds"),
    }
