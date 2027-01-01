"""Core data contracts for mosdata-health.

These models define the boundary between layers:
- Discovery produces ``Dataset`` (from the catalog API)
- Fetcher produces ``RawResponse`` (from the direct JSON URL)
- Linter produces ``list[LintIssue]``
- Reporter consumes ``HealthCheckResult``
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from mosdata_health.owners import UNKNOWN_OWNER


def _utcnow() -> datetime:
    return datetime.now(UTC)


# ---------------------------------------------------------------------------
# Catalog API contract: GET /api/v2/odata/datasets/{id}
#
# Field names are camelCase. Dates are NOT ISO 8601: they look like "23.10.2026
# 00:00:38" or "04.10.2021". Verified against dataset 62743.
# ---------------------------------------------------------------------------
class Oiv(BaseModel):
    """Responsible authority block (``generalInfo.oiv``)."""

    model_config = ConfigDict(extra="ignore")

    id: int | None = None
    name: str = ""
    nameEn: str = ""


class IdentNumber(BaseModel):
    """Dataset identifier: INN plus a Latin transliteration code (``PTMMS``)."""

    model_config = ConfigDict(extra="ignore")

    inn: str = ""
    identName: str = ""


class Release(BaseModel):
    """One release ("выпуск релиза") of a dataset."""

    model_config = ConfigDict(extra="ignore")

    releaseNum: int
    createDate: str = ""
    openDate: str = ""
    publicationStatus: str = ""
    cntObjects: int | None = None
    versionNum: int | None = None


class ActualData(BaseModel):
    """What is currently published: latest version and release numbers."""

    model_config = ConfigDict(extra="ignore")

    versionNum: int | None = None
    versionOpenDate: str = ""
    releaseNum: int | None = None
    releaseCreateDate: str = ""
    releaseOpenDate: str = ""
    validDate: str = ""


class Attribute(BaseModel):
    """One column of the dataset structure (``version.attributes``)."""

    model_config = ConfigDict(extra="ignore")

    attrId: int | None = None
    techName: str = ""
    name: str = ""
    enName: str = ""
    type: dict[str, object] = {}
    order: int | None = None


class VersionMeta(BaseModel):
    """Structure definition of a dataset version."""

    model_config = ConfigDict(extra="ignore")

    attributes: list[Attribute] = []
    versionNum: int | None = None
    openDate: str = ""
    publicationStatusTagId: str = ""
    publicationCatalogId: int | None = None
    hasGeo: bool = False

    @property
    def tech_names(self) -> list[str]:
        return [a.techName for a in self.attributes if a.techName]


class GeneralInfo(BaseModel):
    """Human-readable dataset description and its owner."""

    model_config = ConfigDict(extra="ignore")

    fullName: str = ""
    fullNameEn: str = ""
    publicationStatusTagId: str = ""
    identNumber: IdentNumber = IdentNumber()
    oiv: Oiv = Oiv()
    thematicCategory: dict[str, object] = {}
    periodUpdate: str = ""
    firstPublicationDate: str = ""
    sefUrl: str = ""


class MosApiResponse(BaseModel):
    """Raw shape of ``GET /api/v2/odata/datasets/{id}``."""

    model_config = ConfigDict(extra="ignore")

    generalInfo: GeneralInfo = GeneralInfo()
    stat: dict[str, object] = {}
    actualData: ActualData = ActualData()
    version: VersionMeta = VersionMeta()
    release: Release | None = None


# ---------------------------------------------------------------------------
# Internal SDK models
# ---------------------------------------------------------------------------
class Dataset(BaseModel):
    """Normalized dataset metadata, ready for fetching and linting."""

    id: str
    title: str
    title_en: str = ""
    owner: str = Field(
        default=UNKNOWN_OWNER, description="Short owner code, or UNKNOWN when unmapped"
    )
    owner_long: str = Field(default="", description="Original long owner name from the API")
    ident_name: str = Field(default="", description="Latin identifier code, e.g. 'PTMMS'")
    json_url: str = Field(
        default="", description="Direct URL of the release archive (ZIP with JSON inside)"
    )
    manifest_url: str = Field(default="", description="URL of the DCAT-like export manifest")
    version: int | None = None
    release_num: int | None = None
    row_count: int | None = None
    columns: list[str] = Field(
        default_factory=list, description="techName of every structure attribute"
    )
    publication_status: str = ""
    format: Literal["json", "csv", "xml", "other"] = "json"
    updated_at: datetime | None = None


class CatalogEntry(BaseModel):
    """One dataset from the full catalog export."""

    id: str
    title: str = ""
    identifier: str = ""
    manifest_url: str = ""


class PayloadScan(BaseModel):
    """Facts about the payload that the lint rules share.

    Computed once per ``RawResponse`` (cached in a private attribute), so a large
    streamed file is parsed a single time no matter how many rules need it.
    """

    parse_error: str | None = None
    is_list: bool = False
    is_empty: bool = False
    row_count: int = 0
    first_row: dict[str, object] | None = None
    columns: set[str] = Field(default_factory=set)


class RawResponse(BaseModel):
    """What we got from the network, before any linting."""

    dataset_id: str
    http_status: int
    content_type: str | None
    content_length: int | None
    response_time_ms: float
    payload: str = Field(
        default="", description="Raw body as text (JSON is parsed lazily by the rules)"
    )
    is_json_content_type: bool
    inner_name: str | None = Field(
        default=None, description="Name of the file inside an archive, when the response was a ZIP"
    )
    payload_path: Path | None = Field(
        default=None,
        description="Temporary file holding the body when it is too large to keep in memory",
    )

    _scan: PayloadScan | None = PrivateAttr(default=None)

    @property
    def body_bytes(self) -> int:
        """Body size: header value when present, otherwise measured locally."""
        if self.content_length is not None:
            return self.content_length
        return len(self.payload.encode("utf-8"))

    def cleanup(self) -> None:
        """Remove the temporary payload file, when the body was streamed to disk."""
        if self.payload_path is not None:
            self.payload_path.unlink(missing_ok=True)


class LintIssue(BaseModel):
    """A single problem found in a dataset response."""

    code: str = Field(pattern=r"^[EWI]\d{3}_[A-Z0-9_]+$")
    severity: Literal["error", "warning", "info"]
    message: str
    json_path: str | None = None  # e.g. "[0].Cells"


class HealthCheckResult(BaseModel):
    """Final verdict for one dataset."""

    dataset: Dataset
    raw: RawResponse
    issues: list[LintIssue] = []
    is_healthy: bool = Field(description="True iff there are no errors (warnings are OK)")
    checked_at: datetime = Field(default_factory=_utcnow)

    def _count(self, severity: str) -> int:
        return sum(1 for i in self.issues if i.severity == severity)

    @property
    def error_count(self) -> int:
        return self._count("error")

    @property
    def warning_count(self) -> int:
        return self._count("warning")

    @property
    def info_count(self) -> int:
        return self._count("info")
