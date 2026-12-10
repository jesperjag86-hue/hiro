"""Looking a policy up in HIPPO (Horizon's policy reader): the policies an employee stored
there, found by policy number (GET /api/records?value=..., with the INBOX_TOKEN that the
apps share). HIRO checks each invoice line against them (invoices/checks/policy.py, check_policy)."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable
from urllib.parse import quote

# policy number -> HIPPO's records for it ([] = not in HIPPO), or None when HIPPO could not be reached
Lookup = Callable[[str], list[dict[str, Any]] | None]


@dataclass(frozen=True)
class HippoClient:
    url: str
    token: str
    timeout: float = 5

    def __call__(self, policy_number: str) -> list[dict[str, Any]] | None:
        request = urllib.request.Request(
            f"{self.url.rstrip('/')}/api/records?value={quote(policy_number)}",
            headers={"Authorization": f"Bearer {self.token}"},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                records = json.loads(response.read()).get("records")
        except (urllib.error.URLError, OSError, ValueError, AttributeError):
            return None
        return records if isinstance(records, list) else None
