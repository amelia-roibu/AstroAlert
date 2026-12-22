from datetime import date, datetime
from pydantic import BaseModel, Field, computed_field
from app.schemas.common import AstronomicalEventBase


class CmeEvent(AstronomicalEventBase):
    start_time: datetime = Field(description="Start time of the CME (UTC)")
    speed_km_s: float | None = Field(default=None, description="Speed from the selected analysis, km/s")
    half_angle_deg: float | None = Field(default=None, description="Half angle from the selected analysis, degrees")
    cme_type: str | None = Field(default=None, description="CME type from the selected analysis (S, C, O, R, ER)")
    analysis_feature_code: str | None = Field(default=None, description="Feature code of the selected analysis")
    analysis_submission_time: datetime | None = Field(default=None, description="Submission time of the selected analysis (UTC)")
    earth_impact: str = Field(description="not_modeled, incomplete, none_or_little, minor_impact, glancing_blow or impact")
    earth_arrival_time: datetime | None = Field(default=None, description="Estimated shock arrival at Earth (UTC)")
    earth_impact_model_completion_time: datetime | None = Field(default=None, description="Completion time of the selected WSA-ENLIL simulation (UTC)")
    earth_impact_simulation_id: int | None = Field(default=None, description="Id of the selected WSA-ENLIL simulation")
    earth_impact_simulation_au: float | None = Field(default=None, description="AU of the selected WSA-ENLIL simulation")
    earth_impact_feature_code: str | None = Field(default=None, description="Feature code of the analysis that holds the selected simulation")

    @computed_field(description="True if an Earth impact is predicted, False if not, null if not modeled or incomplete")
    @property
    def earth_impact_predicted(self) -> bool | None:
        if self.earth_impact in ("not_modeled", "incomplete"):
            return None
        return self.earth_impact != "none_or_little"


class CmeListResponse(BaseModel):
    start_date: date = Field(description="First day of the resolved range (UTC date)")
    end_date: date = Field(description="Last day of the resolved range, inclusive (UTC date)")
    total_events: int = Field(description="CMEs stored for the range, before filters")
    matched_events: int = Field(description="CMEs remaining after filters")
    events: list[CmeEvent]
