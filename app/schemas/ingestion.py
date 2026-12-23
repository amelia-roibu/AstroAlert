from datetime import datetime
from pydantic import BaseModel, ConfigDict, Field
from app.models.ingestion import RunStatus


class IngestionRunSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    # text simplu: tabela poate contine si o sursa care nu mai exista
    source: str
    status: RunStatus
    requested_at: datetime = Field(description="When the run was requested (UTC)")
    started_at: datetime | None = Field(description="When the import started (UTC); null until the worker takes the request")
    finished_at: datetime | None = Field(description="When the import ended (UTC); null until then")
    records_fetched: int | None
    records_inserted: int | None
    records_updated: int | None = Field(description="Existing events whose values really changed")
    error_type: str | None = Field(description="Cause of a failed run")


class IngestionRunDetails(IngestionRunSummary):
    error_message: str | None = Field(description="Error text of a failed run, at most 500 characters")


class IngestionRunListResponse(BaseModel):
    total_runs: int = Field(description="Runs matching the filters, before paging")
    limit: int
    offset: int
    runs: list[IngestionRunSummary] = Field(description="Newest first")
