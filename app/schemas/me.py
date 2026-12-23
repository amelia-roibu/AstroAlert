from pydantic import BaseModel, Field


class MeResponse(BaseModel):
    email: str | None = Field(description="Contact email from the token; not verified, may be null")
    roles: list[str] = Field(description="Roles from the token, sorted; empty for an ordinary account without roles")
