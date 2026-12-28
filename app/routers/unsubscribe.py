# dezabonarea din email, fara login: token-ul semnat din link tine loc de autentificare

import base64
import hashlib
import logging
from collections.abc import Callable
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.database.connection import get_db
from app.mail.sender import EmailConfigurationError
from app.routers.subscriptions import database_error
from app.services.subscriptions import deactivate_from_email
from app.services.unsubscribe import ExpiredUnsubscribeTokenError, InvalidUnsubscribeTokenError, read_token

logger = logging.getLogger(__name__)


class NoEchoRoute(APIRoute):
    # raspunsul 422 implicit ar repeta corpul cererii, deci si token-ul
    def get_route_handler(self) -> Callable:
        handler = super().get_route_handler()

        async def no_echo_handler(request: Request) -> Response:
            try:
                return await handler(request)
            except RequestValidationError:
                raise HTTPException(status_code=422, detail="Invalid request body") from None

        return no_echo_handler


router = APIRouter(tags=["Unsubscribe"], route_class=NoEchoRoute)


class UnsubscribeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    token: Annotated[str, Field(strict=True, max_length=2000, description="The token from the email link")]


class UnsubscribeResponse(BaseModel):
    status: Literal["unsubscribed"] = "unsubscribed"


@router.post("/api/unsubscribe", response_model=UnsubscribeResponse,
             responses={400: {"description": "The token is not valid"},
                        410: {"description": "The token has expired"},
                        422: {"description": "Invalid request body"},
                        503: {"description": "Unsubscribing is not configured"}})
def unsubscribe(data: UnsubscribeRequest, db: Session = Depends(get_db)):
    """Deactivate the subscription named by the signed token from an email. No login is needed.

    Repeating the request, or using the link of a deleted subscription, is harmless and gives the same answer.
    """
    try:
        subscription_id, created_at = read_token(data.token)
    except ExpiredUnsubscribeTokenError:
        raise HTTPException(status_code=410, detail="This unsubscribe link has expired") from None
    except InvalidUnsubscribeTokenError:
        raise HTTPException(status_code=400, detail="This unsubscribe link is not valid") from None
    except EmailConfigurationError as error:
        logger.error("Unsubscribing is not available: %s", error)
        raise HTTPException(status_code=503, detail="Unsubscribing is not available") from None
    try:
        deactivate_from_email(db, subscription_id, created_at)
    except SQLAlchemyError as error:
        raise database_error(error, "Could not deactivate the subscription") from error
    return UnsubscribeResponse()


# pagina minima deschisa implicit de link: merge si fara interfata web, care are una proprie
# deschiderea ei nu schimba nimic: unele programe de email deschid singure linkurile

_STYLE = "body{font-family:sans-serif;max-width:32rem;margin:4rem auto;padding:0 1rem}button{font-size:1rem;padding:.5rem 1rem}"

# hashchange: alt link deschis in acelasi tab schimba doar partea de dupa "#", fara reincarcare,
# iar pagina ar dezactiva abonamentul din primul link
_SCRIPT = """
addEventListener("hashchange", () => location.reload());
const token = new URLSearchParams(location.hash.slice(1)).get("token");
const button = document.getElementById("confirm");
const message = document.getElementById("message");
if (token) {
  button.hidden = false;
  // Firefox keeps the disabled state after a reload
  button.disabled = false;
} else {
  message.textContent = "This link is incomplete. Copy the whole link from the email.";
}
button.addEventListener("click", async () => {
  button.disabled = true;
  try {
    const response = await fetch("/api/unsubscribe", {
      method: "POST",
      headers: {"Content-Type": "application/json"},
      body: JSON.stringify({token}),
    });
    if (response.ok) {
      message.textContent = "You are unsubscribed. This subscription will not send any more emails.";
      button.hidden = true;
      return;
    }
    const permanent = {400: "This unsubscribe link is not valid.", 410: "This unsubscribe link has expired."};
    if (permanent[response.status]) {
      message.textContent = permanent[response.status] + " Log in to manage your subscriptions.";
      button.hidden = true;
      return;
    }
  } catch {}
  message.textContent = "Something went wrong. Please try again later.";
  button.disabled = false;
});
"""

_PAGE = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Unsubscribe - AstroAlert</title>
<style>{_STYLE}</style>
</head>
<body>
<h1>AstroAlert</h1>
<p id="message" role="status">Do you want to stop the emails from this subscription?</p>
<button id="confirm" type="button" hidden>Unsubscribe</button>
<noscript><p>This page needs JavaScript.</p></noscript>
<script>{_SCRIPT}</script>
</body>
</html>
"""


def _source(text: str) -> str:
    # doar exact acest cod inline este permis
    return f"'sha256-{base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()}'"


_HEADERS = {"Content-Security-Policy": f"default-src 'none'; script-src {_source(_SCRIPT)}; style-src {_source(_STYLE)}; "
                                       "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff"}


@router.get("/unsubscribe", response_class=HTMLResponse)
def unsubscribe_page():
    """The page behind the link in the emails. Opening it changes nothing; the button calls `POST /api/unsubscribe`."""
    return HTMLResponse(_PAGE, headers=_HEADERS)
