"""The paying user's approval page and its two calls.

No login: the signed token from the emailed link is the only credential, and the page sends it
in the request body, never in a URL. Opening the page changes nothing (email scanners that
prefetch links are harmless); only pressing Approve or Reject does.
"""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import HTMLResponse

from app.schemas import ApprovalDecisionIn, ApprovalLinkIn, ApprovalLinkView
from app.services import approval_links

router = APIRouter(tags=["approval links"])

PAGE = (Path(__file__).resolve().parents[2] / "web" / "approve.html").read_text(encoding="utf-8")
# The page's one inline script is allowed by its hash; no other script can run on it.
_SCRIPT = PAGE.split("<script>", 1)[1].split("</script>", 1)[0]
SCRIPT_HASH = base64.b64encode(hashlib.sha256(_SCRIPT.encode("utf-8")).digest()).decode("ascii")
PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": (
        f"default-src 'none'; script-src 'sha256-{SCRIPT_HASH}'; style-src 'unsafe-inline'; "
        "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    ),
}
LINK_ERRORS = {401: {"description": "The link is invalid or has expired"},
               409: {"description": "The payment is no longer waiting, or approving it is no longer permitted"}}


@router.get("/approve", include_in_schema=False)
def approve_page() -> HTMLResponse:
    return HTMLResponse(PAGE, headers=PAGE_HEADERS)


@router.post("/v1/approval-links/inspect", response_model=ApprovalLinkView, responses=LINK_ERRORS,
             summary="Show the payment behind an approval link (the paying user)")
def inspect(body: ApprovalLinkIn):
    return approval_links.view(body.token)


@router.post("/v1/approval-links/decide", response_model=ApprovalLinkView, responses=LINK_ERRORS,
             summary="Approve or reject a payment through its approval link (the paying user)",
             description="Runs the same checks as an operator review: the payment must still be waiting, and an "
                         "approval re-checks the agent, its key, the merchant and the current policy first.")
def decide(body: ApprovalDecisionIn):
    return approval_links.decide(body.token, body.approve)
