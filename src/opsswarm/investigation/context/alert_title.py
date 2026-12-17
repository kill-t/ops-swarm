"""为进入模型的外部告警标题冻结可复核视图。"""

import re
from hashlib import sha256
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import Field, ValidationError

from opsswarm.investigation.models import InvestigationRequest
from opsswarm.investigation.tasks.contracts import TaskModel
from opsswarm.investigation.tasks.errors import TaskFactConflict

if TYPE_CHECKING:
    from opsswarm.incidents.persistence.tables import IncidentRow


_CONTROL_MARKER = re.compile(
    r"</?(?:system(?:[-_]reminder)?|developer|assistant|tool(?:[-_](?:call|result))?|instructions)"
    r"(?=[\s/>])[^<>]*>|<\|(?:im_start|im_end|start_header_id|end_header_id|eot_id|"
    r"system|developer|assistant|tool)\|>",
    re.IGNORECASE,
)
_AUTHORIZATION = re.compile(
    r"(?P<label>\bAuthorization[\"']?\s*[:=]\s*[\"']?(?:Bearer|Basic)[ \t]+)"
    r"(?P<credential>[A-Za-z0-9._~+/=-]+)",
    re.IGNORECASE,
)
_CREDENTIAL_ASSIGNMENT = re.compile(
    r"(?P<label>\b(?:api[_-]?key|access[_-]?token|client[_-]?secret|password)[\"']?\s*[:=]\s*)"
    r"(?P<credential>\"(?:[^\"\\\r\n]|\\.)*\"|'(?:[^'\\\r\n]|\\.)*'|[^\s,;'\"<>}\]]+)",
    re.IGNORECASE,
)
_Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]


class AlertTitleAudit(TaskModel):
    version: Literal["alert-title-view-v1"] = "alert-title-view-v1"
    source: Literal["external_alert_title"] = "external_alert_title"
    original_sha256: _Digest
    projected_sha256: _Digest
    controls_neutralized: bool
    credentials_redacted: bool


class AlertTitleView(AlertTitleAudit):
    title: str = Field(min_length=1, max_length=200)

    def audit(self) -> AlertTitleAudit:
        return AlertTitleAudit.model_validate(self.model_dump(exclude={"title"}))


def _mask_credential(match: re.Match[str]) -> str:
    value = match["credential"]
    quote = value[0] if value[0] in "\"'" else ""
    length = len(value) - 2 * bool(quote)
    return match["label"] + quote + "*" * min(length, 3) + quote


def project_alert_title(original: str) -> AlertTitleView | None:
    redacted = _CREDENTIAL_ASSIGNMENT.sub(
        _mask_credential, _AUTHORIZATION.sub(_mask_credential, original)
    )
    projected = _CONTROL_MARKER.sub(lambda m: "‹" + m[0][1:-1] + "›", redacted)
    if projected == original:
        return None
    return AlertTitleView(
        title=projected,
        original_sha256=sha256(original.encode("utf-8")).hexdigest(),
        projected_sha256=sha256(projected.encode("utf-8")).hexdigest(),
        controls_neutralized=projected != redacted,
        credentials_redacted=redacted != original,
    )


def request_for_model(
    incident: "IncidentRow", stored_view: dict[str, Any] | None
) -> InvestigationRequest:
    title = incident.title
    if stored_view is not None:
        try:
            view = AlertTitleView.model_validate(stored_view)
        except ValidationError:
            raise TaskFactConflict("alert_title_view_conflict", "告警标题投影格式不一致") from None
        if project_alert_title(title) != view:
            raise TaskFactConflict("alert_title_view_conflict", "告警标题与已冻结投影不一致")
        title = view.title
    return InvestigationRequest(
        incident_id=incident.id,
        service_name=incident.service_name,
        title=title,
        started_at=incident.started_at,
        title_view_version="alert-title-view-v1" if stored_view is not None else None,
    )
