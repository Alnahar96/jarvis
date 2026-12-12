"""Microsoft 365 through Microsoft Graph: Outlook (mail + calendar), Teams, OneDrive (0.7.0).

Setup (the owner, once): Azure portal -> Microsoft Entra ID -> App registrations -> New registration ->
"Accounts in any organizational directory and personal Microsoft accounts" (or your tenant only) -> Authentication
-> add platform "Mobile and desktop applications" with redirect URI http://localhost (JARVIS uses
http://localhost:<port>/oauth/callback) -> allow public client flows. No client secret is needed (PKCE). Enter the
Application (client) ID and the tenant ("common", "consumers", "organizations" or your tenant ID).
Teams chats and channels need a work or school account; personal accounts have very limited Teams Graph access.

Verification: tested against a local imitation of Graph only; no real Microsoft account was used.
"""

from __future__ import annotations

import re
import urllib.parse
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..base import Action, CallContext, Connector, Params, preview_fields
from ..errors import IntegrationError
from ..oauth import OAuthConfig
from .google import EMAIL

GRAPH = "https://graph.microsoft.com/v1.0"


class MicrosoftConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")
    client_id: str = Field(default="", max_length=100)
    tenant: str = Field(default="common", pattern=r"^(common|consumers|organizations|[0-9a-fA-F-]{36}|[a-z0-9.-]+)$")
    rate_per_minute: float = Field(default=60, ge=1, le=600)


class MicrosoftConnector(Connector):
    group = "microsoft"
    auth = "oauth2"
    config_model = MicrosoftConfig
    hosts = ("graph.microsoft.com", "login.microsoftonline.com")
    redirect_host = "localhost"  # Entra public clients register http://localhost (any port)
    scopes: tuple[str, ...] = ()
    setup = ("Entra ID app registration (public client, redirect http://localhost); enter the client ID and tenant, "
             "then Connect.")

    def oauth_config(self, config: dict[str, Any], secret: Any) -> OAuthConfig | None:
        client_id = (config or {}).get("client_id")
        if not client_id:
            return None
        tenant = (config or {}).get("tenant") or "common"
        base = f"https://login.microsoftonline.com/{tenant}/oauth2/v2.0"
        return OAuthConfig(f"{base}/authorize", f"{base}/token", ["offline_access", "User.Read", *self.scopes],
                           client_id, None, {"prompt": "select_account"})

    def missing(self, config: dict[str, Any], has_secret: Any, connected: bool) -> str | None:
        if not (config or {}).get("client_id"):
            return "enter the application (client) ID"
        return None if connected else "connect the account"

    def health(self, ctx: CallContext) -> dict[str, Any]:
        me = ctx.call("GET", f"{GRAPH}/me", params={"$select": "displayName"})
        return {"ok": True, "account": me.get("displayName")}


def _recipients(values: list[str]) -> list[dict[str, Any]]:
    for value in values:
        if not re.match(EMAIL, value):
            raise IntegrationError("invalid_params", "not an e-mail address")
    return [{"emailAddress": {"address": v}} for v in values]


def _strip_html(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


class MailSearch(Params):
    query: str = Field(default="", max_length=300, description="words to search for (Outlook search)")
    folder: str = Field(default="inbox", pattern=r"^[A-Za-z0-9_-]{1,40}$")
    max_results: int = Field(default=10, ge=1, le=25)


class MailRead(Params):
    message_id: str = Field(pattern=r"^[A-Za-z0-9_=+/-]{10,300}$")


class MailSend(Params):
    to: list[str] = Field(min_length=1, max_length=20)
    subject: str = Field(max_length=300)
    body: str = Field(max_length=50000)
    cc: list[str] = Field(default_factory=list, max_length=20)


class CalendarView(Params):
    start: str = Field(description="ISO 8601 start, e.g. 2026-12-14T00:00:00")
    end: str
    max_results: int = Field(default=25, ge=1, le=100)


class EventCreate(Params):
    subject: str = Field(min_length=1, max_length=300)
    start: str = Field(description="ISO 8601 local date-time, e.g. 2026-12-14T10:00:00")
    end: str
    timezone: str = Field(default="W. Europe Standard Time", max_length=60)
    body: str = Field(default="", max_length=8000)
    location: str = Field(default="", max_length=300)
    attendees: list[str] = Field(default_factory=list, max_length=50)
    online_meeting: bool = False


class OutlookConnector(MicrosoftConnector):
    id = "outlook"
    title = "Outlook (mail and calendar)"
    scopes = ("Mail.Read", "Mail.Send", "Calendars.ReadWrite")

    def actions(self) -> dict[str, Action]:
        def search(ctx: CallContext, p: MailSearch) -> dict[str, Any]:
            params: dict[str, Any] = {"$top": p.max_results,
                                      "$select": "id,subject,from,receivedDateTime,bodyPreview,isRead"}
            headers = {}
            if p.query:
                params["$search"] = '"' + p.query.replace('"', "") + '"'
                headers["ConsistencyLevel"] = "eventual"
            else:
                params["$orderby"] = "receivedDateTime desc"
            data = ctx.call("GET", f"{GRAPH}/me/mailFolders/{p.folder}/messages", params=params, headers=headers)
            return {"messages": [{"id": m.get("id"), "subject": m.get("subject"),
                                  "from": ((m.get("from") or {}).get("emailAddress") or {}).get("address"),
                                  "date": m.get("receivedDateTime"), "snippet": m.get("bodyPreview"),
                                  "unread": not m.get("isRead")} for m in (data or {}).get("value", [])]}

        def read(ctx: CallContext, p: MailRead) -> dict[str, Any]:
            m = ctx.call("GET", f"{GRAPH}/me/messages/{urllib.parse.quote(p.message_id, safe='')}", params={
                "$select": "subject,from,toRecipients,ccRecipients,receivedDateTime,body,hasAttachments"})
            body = m.get("body") or {}
            text = body.get("content", "") if body.get("contentType") == "text" else _strip_html(body.get("content", ""))
            return {"subject": m.get("subject"),
                    "from": ((m.get("from") or {}).get("emailAddress") or {}).get("address"),
                    "to": [r["emailAddress"]["address"] for r in m.get("toRecipients") or []],
                    "date": m.get("receivedDateTime"), "text": text[:30000], "has_attachments": m.get("hasAttachments")}

        def send(ctx: CallContext, p: MailSend) -> dict[str, Any]:
            ctx.raw("POST", f"{GRAPH}/me/sendMail", json_body={"message": {
                "subject": p.subject, "body": {"contentType": "Text", "content": p.body},
                "toRecipients": _recipients(p.to), "ccRecipients": _recipients(p.cc)}, "saveToSentItems": True})
            return {"sent_to": p.to + p.cc}

        def calendar(ctx: CallContext, p: CalendarView) -> dict[str, Any]:
            data = ctx.call("GET", f"{GRAPH}/me/calendarView", params={
                "startDateTime": p.start, "endDateTime": p.end, "$top": p.max_results, "$orderby": "start/dateTime",
                "$select": "id,subject,start,end,location,attendees,bodyPreview"})
            return {"events": [{"id": e.get("id"), "subject": e.get("subject"), "start": e.get("start"),
                                "end": e.get("end"), "location": (e.get("location") or {}).get("displayName"),
                                "attendees": [a["emailAddress"]["address"] for a in e.get("attendees") or []],
                                "preview": e.get("bodyPreview")} for e in (data or {}).get("value", [])]}

        def create_event(ctx: CallContext, p: EventCreate) -> dict[str, Any]:
            body = {"subject": p.subject, "start": {"dateTime": p.start, "timeZone": p.timezone},
                    "end": {"dateTime": p.end, "timeZone": p.timezone},
                    "body": {"contentType": "Text", "content": p.body},
                    "location": {"displayName": p.location} if p.location else None,
                    "attendees": [{**r, "type": "required"} for r in _recipients(p.attendees)],
                    "isOnlineMeeting": p.online_meeting or None}
            created = ctx.call("POST", f"{GRAPH}/me/events", json_body={k: v for k, v in body.items() if v is not None})
            return {"event_id": created.get("id"), "link": created.get("webLink"), "invitations_sent_to": p.attendees}

        def preview_mail(p: MailSend) -> dict[str, Any]:
            return preview_fields(to=", ".join(p.to), cc=", ".join(p.cc), subject=p.subject, body=p.body)

        def preview_event(p: EventCreate) -> dict[str, Any]:
            return preview_fields(title=p.subject, start=f"{p.start} ({p.timezone})", end=p.end, location=p.location,
                                  body=p.body, invitations_will_be_sent_to=", ".join(p.attendees),
                                  online_meeting=p.online_meeting or None)

        return {
            "mail_search": Action("mail_search", "Search or list mail in a folder", "read", MailSearch, search),
            "mail_read": Action("mail_read", "Read one message", "read", MailRead, read),
            "mail_send": Action("mail_send", "Send an e-mail (asks first)", "send", MailSend, send, preview_mail),
            "calendar_view": Action("calendar_view", "Events between two times", "read", CalendarView, calendar),
            "create_event": Action("create_event", "Create an event; attendees are invited (asks first)", "send",
                                   EventCreate, create_event, preview_event),
        }


class ChatList(Params):
    max_results: int = Field(default=20, ge=1, le=50)


class ChatMessages(Params):
    chat_id: str = Field(pattern=r"^[A-Za-z0-9:@._-]{5,200}$")
    max_results: int = Field(default=20, ge=1, le=50)


class ChatSend(Params):
    chat_id: str = Field(pattern=r"^[A-Za-z0-9:@._-]{5,200}$")
    text: str = Field(min_length=1, max_length=20000)


class ChannelList(Params):
    team_id: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")


class ChannelSend(Params):
    team_id: str = Field(pattern=r"^[0-9a-fA-F-]{36}$")
    channel_id: str = Field(pattern=r"^[A-Za-z0-9:@._-]{5,200}$")
    text: str = Field(min_length=1, max_length=20000)


class NoParams(Params):
    pass


def _messages(data: dict[str, Any]) -> list[dict[str, Any]]:
    out = []
    for m in (data or {}).get("value", []):
        user = ((m.get("from") or {}).get("user") or {}).get("displayName")
        out.append({"id": m.get("id"), "from": user, "time": m.get("createdDateTime"),
                    "text": _strip_html((m.get("body") or {}).get("content", ""))[:4000]})
    return out


class TeamsConnector(MicrosoftConnector):
    id = "teams"
    title = "Microsoft Teams"
    scopes = ("Chat.Read", "ChatMessage.Send", "Team.ReadBasic.All", "Channel.ReadBasic.All",
              "ChannelMessage.Read.All", "ChannelMessage.Send")

    def actions(self) -> dict[str, Action]:
        def chats(ctx: CallContext, p: ChatList) -> dict[str, Any]:
            data = ctx.call("GET", f"{GRAPH}/me/chats", params={"$top": p.max_results, "$expand": "members"})
            return {"chats": [{"id": c.get("id"), "topic": c.get("topic"), "type": c.get("chatType"),
                               "members": [m.get("displayName") for m in c.get("members") or []][:10]}
                              for c in (data or {}).get("value", [])]}

        def chat_messages(ctx: CallContext, p: ChatMessages) -> dict[str, Any]:
            return {"messages": _messages(ctx.call("GET", f"{GRAPH}/me/chats/{p.chat_id}/messages",
                                                   params={"$top": p.max_results}))}

        def teams(ctx: CallContext, p: NoParams) -> dict[str, Any]:
            data = ctx.call("GET", f"{GRAPH}/me/joinedTeams")
            return {"teams": [{"id": t.get("id"), "name": t.get("displayName")} for t in (data or {}).get("value", [])]}

        def channels(ctx: CallContext, p: ChannelList) -> dict[str, Any]:
            data = ctx.call("GET", f"{GRAPH}/teams/{p.team_id}/channels")
            return {"channels": [{"id": c.get("id"), "name": c.get("displayName")}
                                 for c in (data or {}).get("value", [])]}

        def send_chat(ctx: CallContext, p: ChatSend) -> dict[str, Any]:
            sent = ctx.call("POST", f"{GRAPH}/chats/{p.chat_id}/messages", json_body={"body": {"content": p.text}})
            return {"message_id": sent.get("id")}

        def send_channel(ctx: CallContext, p: ChannelSend) -> dict[str, Any]:
            sent = ctx.call("POST", f"{GRAPH}/teams/{p.team_id}/channels/{p.channel_id}/messages",
                            json_body={"body": {"content": p.text}})
            return {"message_id": sent.get("id")}

        return {
            "list_chats": Action("list_chats", "Your chats", "read", ChatList, chats),
            "chat_messages": Action("chat_messages", "Recent messages of a chat", "read", ChatMessages, chat_messages),
            "list_teams": Action("list_teams", "Teams you belong to", "read", NoParams, teams),
            "list_channels": Action("list_channels", "Channels of a team", "read", ChannelList, channels),
            "send_chat_message": Action("send_chat_message", "Post in a chat (asks first)", "send", ChatSend,
                                        send_chat, lambda p: preview_fields(chat=p.chat_id, message=p.text)),
            "send_channel_message": Action("send_channel_message", "Post in a channel (asks first)", "send",
                                           ChannelSend, send_channel,
                                           lambda p: preview_fields(team=p.team_id, channel=p.channel_id,
                                                                    message=p.text)),
        }


class FileSearch(Params):
    query: str = Field(min_length=1, max_length=200)
    max_results: int = Field(default=20, ge=1, le=100)


class FileText(Params):
    item_id: str = Field(pattern=r"^[A-Za-z0-9!._-]{5,200}$")


class FileUpload(Params):
    path: str = Field(min_length=1, max_length=300, description="folder/name.txt inside OneDrive")
    text: str = Field(max_length=4_000_000)


class OneDriveConnector(MicrosoftConnector):
    id = "onedrive"
    title = "OneDrive"
    scopes = ("Files.ReadWrite",)
    redirect_hosts = ("*.sharepoint.com", "*.1drv.com", "*.livefilestore.com", "onedrive.live.com")

    def actions(self) -> dict[str, Action]:
        def search(ctx: CallContext, p: FileSearch) -> dict[str, Any]:
            q = p.query.replace("'", "''")
            data = ctx.call("GET", f"{GRAPH}/me/drive/root/search(q='{urllib.parse.quote(q)}')",
                            params={"$top": p.max_results, "$select": "id,name,size,lastModifiedDateTime,webUrl,file"})
            return {"files": [{"id": f.get("id"), "name": f.get("name"), "size": f.get("size"),
                               "modified": f.get("lastModifiedDateTime"), "link": f.get("webUrl"),
                               "type": (f.get("file") or {}).get("mimeType")} for f in (data or {}).get("value", [])]}

        def get_text(ctx: CallContext, p: FileText) -> dict[str, Any]:
            meta = ctx.call("GET", f"{GRAPH}/me/drive/items/{p.item_id}", params={"$select": "name,size,file"})
            mime = (meta.get("file") or {}).get("mimeType", "")
            if not (mime.startswith("text/") or mime in ("application/json",)) or int(meta.get("size") or 0) > 2_000_000:
                raise IntegrationError("bad_request", "only text files up to 2 MB are read here")
            text = ctx.raw("GET", f"{GRAPH}/me/drive/items/{p.item_id}/content").text()
            return {"name": meta.get("name"), "text": text[:100000], "truncated": len(text) > 100000}

        def upload(ctx: CallContext, p: FileUpload) -> dict[str, Any]:
            path = p.path.strip("/")
            if ".." in path.split("/") or "\\" in path:
                raise IntegrationError("invalid_params", "path")
            created = ctx.call("PUT", f"{GRAPH}/me/drive/root:/{urllib.parse.quote(path)}:/content",
                               params={"@microsoft.graph.conflictBehavior": "fail"},
                               data=p.text.encode("utf-8"), headers={"Content-Type": "text/plain; charset=utf-8"})
            return {"item_id": created.get("id"), "link": created.get("webUrl")}

        return {
            "search": Action("search", "Find files", "read", FileSearch, search),
            "get_text": Action("get_text", "Read a text file", "read", FileText, get_text),
            "upload_text": Action("upload_text", "Create a new text file (never replaces one; asks first)", "write",
                                  FileUpload, upload, lambda p: preview_fields(new_file=p.path, content=p.text)),
        }
