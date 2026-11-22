"""Feature record: the typed traces of one material, as every source writes them and the engine reads them."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Source(StrEnum):
    """Where a material came from, derived from its item id."""

    organizer = "organizer"
    meta_ad = "meta_ad"
    x_post = "x_post"
    upload = "upload"


class VisualHash(BaseModel):
    """Perceptual hashes of one image or video frame that passed the size and entropy filter."""

    model_config = ConfigDict(extra="allow")

    kind: str = "image"
    source: str | None = None
    phash: str
    dhash: str | None = None


class FeatureRecord(BaseModel):
    """One material's feature record.

    Source-specific payloads (the Ad Library ad, the X post, extraction notes)
    are kept as extra fields so nothing a source wrote is lost; the engine only
    reads the declared fields.
    """

    model_config = ConfigDict(extra="allow")

    id: str = Field(min_length=1)
    parent: str | None = None
    sources: dict[str, list[str] | str | None] = Field(default_factory=dict)
    title: str = ""
    headline: str | None = None
    text: str = ""
    tags: list[str] = Field(default_factory=list)
    timestamps: list[tuple[str, str]] = Field(default_factory=list)
    features: dict[str, list[str]] = Field(default_factory=dict)
    visual_hashes: list[VisualHash] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)

    @field_validator("features", mode="before")
    @classmethod
    def _clean_features(cls, value: dict[str, list[object]] | None) -> dict[str, list[str]]:
        """Values become strings; feature types with no values are dropped."""
        return {
            t: sorted({str(v) for v in vals if v not in (None, "")})
            for t, vals in (value or {}).items()
            if any(v not in (None, "") for v in vals)
        }

    @field_validator("title", "text", mode="before")
    @classmethod
    def _none_as_empty(cls, value: str | None) -> str:
        return value or ""

    @property
    def source(self) -> Source:
        if self.id.startswith("fb_"):
            return Source.meta_ad
        if self.id.startswith("x_"):
            return Source.x_post
        if self.id.startswith("upload__"):
            return Source.upload
        return Source.organizer
