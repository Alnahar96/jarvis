"""Built-in connectors (0.7.0)."""

from __future__ import annotations

from ..base import Connector
from ..generic import RestConnector, WebhookConnector
from .devtools import GitHubConnector, N8nConnector
from .enterprise import DataverseConnector, PowerAutomateConnector, SapODataConnector
from .google import CalendarConnector, DriveConnector, GmailConnector
from .microsoft import OneDriveConnector, OutlookConnector, TeamsConnector


def builtin_connectors() -> list[Connector]:
    return [GmailConnector(), CalendarConnector(), DriveConnector(), OutlookConnector(), TeamsConnector(),
            OneDriveConnector(), GitHubConnector(), N8nConnector(), RestConnector(), WebhookConnector(),
            SapODataConnector(), PowerAutomateConnector(), DataverseConnector()]
