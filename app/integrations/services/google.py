"""Google: Gmail, Google Calendar, Google Drive (0.7.0) through the official REST APIs.

Setup (the owner, once): Google Cloud Console -> create a project -> enable the Gmail / Calendar / Drive APIs ->
OAuth consent screen (External, add yourself as test user) -> Credentials -> "OAuth client ID", type "Desktop app".
Enter the client ID in JARVIS and save the client secret (Google requires it even for desktop apps). Connect each
service; Google shows exactly which access is requested. Read access is separate from sending/creating.

Verification: tested against a local imitation of these APIs only; no real Google account was used.
"""

from __future__ import annotations

import base64
import re
from email.message import EmailMessage
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..base import Action, CallContext, Connector, Params, preview_fields
from ..errors import IntegrationError
from ..oauth import OAuthConfig

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
GMAIL = "https://gmail.googleapis.com/gmail/v1/users/me"
CALENDAR = "https://www.googleapis.com/calendar/v3"
DRIVE = "https://www.googleapis.com/drive/v3"
DRIVE_UPLOAD = "https://www.googleapis.com/upload/drive/v3"
EMAIL = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


class GoogleConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_id: str = Field(default="", max_length=200)
    rate_per_minute: float = Field(default=60, ge=1, le=600)


class GoogleConnector(Connector):
    group = "google"
    auth = "oauth2"
    config_model = GoogleConfig
    scopes: tuple[str, ...] = ()
    setup = ("Google Cloud Console: enable the API, OAuth client ID of type 'Desktop app'; enter the client ID, save "
             "the client secret, then Connect.")

    def oauth_config(self, config: dict[str, Any], secret: Any) -> OAuthConfig | None:
        client_id = (config or {}).get("client_id")
        if not client_id:
            return None
        return OAuthConfig(AUTH_URL, TOKEN_URL, list(self.scopes), client_id, secret("client_secret"),
                           {"access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"})

    def missing(self, config: dict[str, Any], has_secret: Any, connected: bool) -> str | None:
        if not (config or {}).get("client_id"):
            return "enter the OAuth client ID"
        if not has_secret("client_secret"):
            return "save the OAuth client secret"
        return None if connected else "connect the account"


def _header(headers: list[dict[str, str]], name: str) -> str:
    return next((h.get("value", "") for h in headers if h.get("name", "").lower() == name.lower()), "")


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", errors="replace")


def _text_of(part: dict[str, Any]) -> str:
    if part.get("mimeType") == "text/plain" and (part.get("body") or {}).get("data"):
        return _decode(part["body"]["data"])
    texts = [_text_of(p) for p in part.get("parts") or []]
    text = "\n".join(t for t in texts if t)
    if not text and part.get("mimeType") == "text/html" and (part.get("body") or {}).get("data"):
        return re.sub(r"<[^>]+>", " ", _decode(part["body"]["data"]))
    return text


def _attachments(part: dict[str, Any]) -> list[dict[str, Any]]:
    found = []
    if part.get("filename"):
        found.append({"name": part["filename"], "size": (part.get("body") or {}).get("size"),
                      "type": part.get("mimeType")})
    for child in part.get("parts") or []:
        found += _attachments(child)
    return found


class GmailSearch(Params):
    query: str = Field(default="", max_length=300, description="Gmail search, e.g. 'from:prof@uni.de newer_than:7d'")
    max_results: int = Field(default=10, ge=1, le=25)


class GmailRead(Params):
    message_id: str = Field(pattern=r"^[A-Za-z0-9_-]{6,64}$")


class GmailCompose(Params):
    to: list[str] = Field(min_length=1, max_length=20)
    subject: str = Field(max_length=300)
    body: str = Field(max_length=50000)
    cc: list[str] = Field(default_factory=list, max_length=20)
    reply_to_message_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{6,64}$")


def _check_addresses(values: list[str]) -> None:
    for value in values:
        if not re.match(EMAIL, value):
            raise IntegrationError("invalid_params", "not an e-mail address")


class GmailConnector(GoogleConnector):
    id = "gmail"
    title = "Gmail"
    hosts = ("gmail.googleapis.com", "oauth2.googleapis.com")
    scopes = ("https://www.googleapis.com/auth/gmail.readonly", "https://www.googleapis.com/auth/gmail.compose",
              "https://www.googleapis.com/auth/gmail.send")

    def _raw(self, ctx: CallContext, p: GmailCompose) -> dict[str, Any]:
        _check_addresses(p.to + p.cc)
        msg = EmailMessage()
        msg["To"] = ", ".join(p.to)
        if p.cc:
            msg["Cc"] = ", ".join(p.cc)
        msg["Subject"] = p.subject
        msg.set_content(p.body)
        body: dict[str, Any] = {}
        if p.reply_to_message_id:
            original = ctx.call("GET", f"{GMAIL}/messages/{p.reply_to_message_id}",
                                params={"format": "metadata", "metadataHeaders": ["Message-ID"]})
            ref = _header((original.get("payload") or {}).get("headers") or [], "Message-ID")
            if ref:
                msg["In-Reply-To"] = ref
                msg["References"] = ref
            body["threadId"] = original.get("threadId")
        body["raw"] = base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")
        return body

    def actions(self) -> dict[str, Action]:
        def search(ctx: CallContext, p: GmailSearch) -> dict[str, Any]:
            listing = ctx.call("GET", f"{GMAIL}/messages", params={"q": p.query or None, "maxResults": p.max_results})
            items = []
            for ref in (listing or {}).get("messages", [])[:p.max_results]:
                msg = ctx.call("GET", f"{GMAIL}/messages/{ref['id']}", params={
                    "format": "metadata", "metadataHeaders": ["From", "To", "Subject", "Date"]})
                headers = (msg.get("payload") or {}).get("headers") or []
                items.append({"id": msg.get("id"), "thread": msg.get("threadId"), "from": _header(headers, "From"),
                              "subject": _header(headers, "Subject"), "date": _header(headers, "Date"),
                              "snippet": msg.get("snippet", ""), "unread": "UNREAD" in (msg.get("labelIds") or [])})
            return {"messages": items, "estimated_total": (listing or {}).get("resultSizeEstimate")}

        def read(ctx: CallContext, p: GmailRead) -> dict[str, Any]:
            msg = ctx.call("GET", f"{GMAIL}/messages/{p.message_id}", params={"format": "full"})
            payload = msg.get("payload") or {}
            headers = payload.get("headers") or []
            text = _text_of(payload)
            return {"id": msg.get("id"), "from": _header(headers, "From"), "to": _header(headers, "To"),
                    "cc": _header(headers, "Cc"), "subject": _header(headers, "Subject"),
                    "date": _header(headers, "Date"), "text": text[:30000], "truncated": len(text) > 30000,
                    "attachments": _attachments(payload)}

        def draft(ctx: CallContext, p: GmailCompose) -> dict[str, Any]:
            created = ctx.call("POST", f"{GMAIL}/drafts", json_body={"message": self._raw(ctx, p)})
            return {"draft_id": created.get("id"), "note": "saved as a draft in Gmail - nothing was sent"}

        def send(ctx: CallContext, p: GmailCompose) -> dict[str, Any]:
            sent = ctx.call("POST", f"{GMAIL}/messages/send", json_body=self._raw(ctx, p))
            return {"message_id": sent.get("id"), "sent_to": p.to + p.cc}

        def preview(p: GmailCompose) -> dict[str, Any]:
            return preview_fields(to=", ".join(p.to), cc=", ".join(p.cc), subject=p.subject, body=p.body,
                                  reply_to=p.reply_to_message_id)

        return {
            "search": Action("search", "Search mail (Gmail search syntax); returns sender, subject, date, snippet",
                             "read", GmailSearch, search),
            "read": Action("read", "Read one message (text and attachment names)", "read", GmailRead, read),
            "draft": Action("draft", "Save a draft (nothing is sent)", "write", GmailCompose, draft, preview),
            "send": Action("send", "Send an e-mail (asks first, shows recipients and text)", "send", GmailCompose,
                           send, preview),
        }

    def health(self, ctx: CallContext) -> dict[str, Any]:
        profile = ctx.call("GET", f"{GMAIL}/profile")
        return {"ok": True, "account": profile.get("emailAddress"), "messages": profile.get("messagesTotal")}


class EventList(Params):
    calendar_id: str = Field(default="primary", max_length=200)
    time_min: str | None = Field(default=None, description="ISO 8601, e.g. 2026-12-14T00:00:00+01:00")
    time_max: str | None = None
    query: str = Field(default="", max_length=200)
    max_results: int = Field(default=20, ge=1, le=100)


class EventCreate(Params):
    calendar_id: str = Field(default="primary", max_length=200)
    summary: str = Field(min_length=1, max_length=300)
    start: str = Field(description="ISO 8601 date-time with offset, or YYYY-MM-DD for all-day")
    end: str
    timezone: str | None = Field(default=None, max_length=60)
    description: str = Field(default="", max_length=8000)
    location: str = Field(default="", max_length=300)
    attendees: list[str] = Field(default_factory=list, max_length=50)


class EventDelete(Params):
    calendar_id: str = Field(default="primary", max_length=200)
    event_id: str = Field(pattern=r"^[A-Za-z0-9_-]{4,200}$")


def _when(value: str, tz: str | None) -> dict[str, str]:
    if re.match(r"^\d{4}-\d{2}-\d{2}$", value):
        return {"date": value}
    out = {"dateTime": value}
    if tz:
        out["timeZone"] = tz
    return out


class CalendarConnector(GoogleConnector):
    id = "google_calendar"
    title = "Google Calendar"
    hosts = ("www.googleapis.com", "oauth2.googleapis.com")
    scopes = ("https://www.googleapis.com/auth/calendar.readonly",
              "https://www.googleapis.com/auth/calendar.events")

    def actions(self) -> dict[str, Action]:
        def list_events(ctx: CallContext, p: EventList) -> dict[str, Any]:
            data = ctx.call("GET", f"{CALENDAR}/calendars/{p.calendar_id}/events", params={
                "timeMin": p.time_min, "timeMax": p.time_max, "q": p.query or None, "maxResults": p.max_results,
                "singleEvents": "true", "orderBy": "startTime"})
            return {"events": [{"id": e.get("id"), "summary": e.get("summary"), "start": e.get("start"),
                                "end": e.get("end"), "location": e.get("location"),
                                "attendees": [a.get("email") for a in e.get("attendees") or []],
                                "description": (e.get("description") or "")[:2000]}
                               for e in (data or {}).get("items", [])]}

        def create(ctx: CallContext, p: EventCreate) -> dict[str, Any]:
            _check_addresses(p.attendees)
            body = {"summary": p.summary, "start": _when(p.start, p.timezone), "end": _when(p.end, p.timezone),
                    "description": p.description or None, "location": p.location or None,
                    "attendees": [{"email": a} for a in p.attendees] or None}
            created = ctx.call("POST", f"{CALENDAR}/calendars/{p.calendar_id}/events",
                               params={"sendUpdates": "all" if p.attendees else "none"},
                               json_body={k: v for k, v in body.items() if v is not None})
            return {"event_id": created.get("id"), "link": created.get("htmlLink"),
                    "invitations_sent_to": p.attendees}

        def delete(ctx: CallContext, p: EventDelete) -> dict[str, Any]:
            ctx.raw("DELETE", f"{CALENDAR}/calendars/{p.calendar_id}/events/{p.event_id}",
                    params={"sendUpdates": "all"})
            return {"deleted": p.event_id}

        def preview_create(p: EventCreate) -> dict[str, Any]:
            return preview_fields(calendar=p.calendar_id, title=p.summary, start=p.start, end=p.end,
                                  timezone=p.timezone, location=p.location, description=p.description,
                                  invitations_will_be_sent_to=", ".join(p.attendees))

        def preview_delete(p: EventDelete) -> dict[str, Any]:
            return preview_fields(calendar=p.calendar_id, delete_event=p.event_id,
                                  note="attendees are told the event is cancelled")

        return {
            "list_events": Action("list_events", "List events in a time range", "read", EventList, list_events),
            "create_event": Action("create_event", "Create an event; attendees get invitations (asks first)", "send",
                                   EventCreate, create, preview_create),
            "delete_event": Action("delete_event", "Delete an event (asks first)", "delete", EventDelete, delete,
                                   preview_delete),
        }

    def health(self, ctx: CallContext) -> dict[str, Any]:
        data = ctx.call("GET", f"{CALENDAR}/users/me/calendarList", params={"maxResults": 5})
        return {"ok": True, "calendars": len((data or {}).get("items", []))}


class DriveSearch(Params):
    name_contains: str = Field(default="", max_length=200)
    mime_type: str | None = Field(default=None, max_length=100)
    max_results: int = Field(default=20, ge=1, le=100)


class DriveGetText(Params):
    file_id: str = Field(pattern=r"^[A-Za-z0-9_-]{10,100}$")


class DriveUploadText(Params):
    name: str = Field(min_length=1, max_length=200)
    text: str = Field(max_length=500000)
    folder_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{10,100}$")
    mime_type: str = Field(default="text/plain", pattern=r"^text/[a-z.+-]+$")


GOOGLE_DOC_EXPORT = {"application/vnd.google-apps.document": "text/plain",
                     "application/vnd.google-apps.spreadsheet": "text/csv",
                     "application/vnd.google-apps.presentation": "text/plain"}


class DriveConnector(GoogleConnector):
    id = "google_drive"
    title = "Google Drive"
    hosts = ("www.googleapis.com", "oauth2.googleapis.com")
    scopes = ("https://www.googleapis.com/auth/drive.readonly", "https://www.googleapis.com/auth/drive.file")

    def actions(self) -> dict[str, Action]:
        def search(ctx: CallContext, p: DriveSearch) -> dict[str, Any]:
            q = ["trashed = false"]
            if p.name_contains:
                q.append("name contains '" + p.name_contains.replace("\\", "\\\\").replace("'", "\\'") + "'")
            if p.mime_type:
                q.append("mimeType = '" + p.mime_type.replace("'", "") + "'")
            data = ctx.call("GET", f"{DRIVE}/files", params={
                "q": " and ".join(q), "pageSize": p.max_results,
                "fields": "files(id,name,mimeType,size,modifiedTime,webViewLink)"})
            return {"files": (data or {}).get("files", [])}

        def get_text(ctx: CallContext, p: DriveGetText) -> dict[str, Any]:
            meta = ctx.call("GET", f"{DRIVE}/files/{p.file_id}", params={"fields": "id,name,mimeType,size"})
            mime = meta.get("mimeType", "")
            if mime in GOOGLE_DOC_EXPORT:
                resp = ctx.raw("GET", f"{DRIVE}/files/{p.file_id}/export", params={"mimeType": GOOGLE_DOC_EXPORT[mime]})
            elif mime.startswith("text/") or mime in ("application/json", "text/csv"):
                if int(meta.get("size") or 0) > 2_000_000:
                    raise IntegrationError("too_large", "files above 2 MB are not read here")
                resp = ctx.raw("GET", f"{DRIVE}/files/{p.file_id}", params={"alt": "media"})
            else:
                raise IntegrationError("bad_request", f"{mime} is not text - open it in Drive")
            text = resp.text()
            return {"name": meta.get("name"), "mime_type": mime, "text": text[:100000], "truncated": len(text) > 100000}

        def upload(ctx: CallContext, p: DriveUploadText) -> dict[str, Any]:
            boundary = "jarvis-boundary-7f2c"
            meta: dict[str, Any] = {"name": p.name, "mimeType": p.mime_type}
            if p.folder_id:
                meta["parents"] = [p.folder_id]
            import json as _json

            body = (f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n{_json.dumps(meta)}\r\n"
                    f"--{boundary}\r\nContent-Type: {p.mime_type}; charset=UTF-8\r\n\r\n{p.text}\r\n--{boundary}--")
            created = ctx.call("POST", f"{DRIVE_UPLOAD}/files", params={"uploadType": "multipart",
                                                                        "fields": "id,name,webViewLink"},
                               data=body.encode("utf-8"),
                               headers={"Content-Type": f"multipart/related; boundary={boundary}"})
            return {"file_id": created.get("id"), "name": created.get("name"), "link": created.get("webViewLink")}

        def preview(p: DriveUploadText) -> dict[str, Any]:
            return preview_fields(new_file=p.name, folder=p.folder_id or "My Drive", type=p.mime_type, content=p.text,
                                  note="a new file - existing files are never replaced")

        return {
            "search": Action("search", "Find files by name/type", "read", DriveSearch, search),
            "get_text": Action("get_text", "Read a text file or Google Doc/Sheet/Slides as text", "read", DriveGetText,
                               get_text),
            "upload_text": Action("upload_text", "Create a new text file in Drive (asks first)", "write",
                                  DriveUploadText, upload, preview),
        }

    def health(self, ctx: CallContext) -> dict[str, Any]:
        about = ctx.call("GET", f"{DRIVE}/about", params={"fields": "user(displayName)"})
        return {"ok": True, "account": (about.get("user") or {}).get("displayName")}
