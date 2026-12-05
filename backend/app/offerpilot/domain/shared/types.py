"""Shared types across OfferPilot domain."""

from dataclasses import dataclass
from enum import Enum


class SourceKind(str, Enum):
    """Source material type."""

    JD = "jd"
    RESUME = "resume"
    KNOWLEDGE = "knowledge"


@dataclass
class EvidenceRef:
    """Reference to evidence in source materials."""

    source_id: str
    kind: SourceKind
    anchor_id: str
    locator: str
    quote: str


@dataclass
class SourceAnchor:
    """Anchored section in a source document."""

    id: str
    source_id: str
    kind: SourceKind
    locator: str
    text: str


@dataclass
class SourceDocument:
    """Source material document."""

    id: str
    kind: SourceKind
    name: str
    content: str


@dataclass
class SourceCollection:
    """Collection of source materials and anchors."""

    documents: dict[str, SourceDocument]
    anchors: dict[str, SourceAnchor]
