"""Comparison configuration, differences and their honest summary.

A comparison over two bounded snapshots is only like-for-like when both sides came
from the same roots and read the same facts. ``like_for_like`` and ``warnings``
carry that judgement so a GUI or a report cannot present a scope mismatch as a
device difference.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import defaults

MISSING_IN_CANDIDATE = "missing_in_candidate"
EXTRA_IN_CANDIDATE = "extra_in_candidate"
CHANGED = "changed"
NOT_COMPARABLE = "not_comparable"

COMPARISON_KINDS = (MISSING_IN_CANDIDATE, EXTRA_IN_CANDIDATE, CHANGED, NOT_COMPARABLE)

KIND_LABELS = {
    MISSING_IN_CANDIDATE: "Only in reference",
    EXTRA_IN_CANDIDATE: "Only in candidate",
    CHANGED: "Changed",
    NOT_COMPARABLE: "Not comparable",
}


@dataclass(slots=True)
class ComparisonConfig:
    """What the comparison should read from the two snapshots."""

    compare_values: bool = True
    compare_descriptions: bool = defaults.DEFAULT_COMPARE_DESCRIPTIONS
    compare_references: bool = True
    max_differences: int = defaults.DEFAULT_COMPARISON_MAX_DIFFERENCES

    def normalised(self) -> ComparisonConfig:
        return ComparisonConfig(
            compare_values=bool(self.compare_values),
            compare_descriptions=bool(self.compare_descriptions),
            compare_references=bool(self.compare_references),
            max_differences=max(
                1, min(int(self.max_differences), defaults.MAX_COMPARISON_MAX_DIFFERENCES)
            ),
        )

    def describe(self) -> str:
        parts = ["values" if self.compare_values else "no values"]
        parts.append("descriptions" if self.compare_descriptions else "no descriptions")
        parts.append("references" if self.compare_references else "no references")
        return ", ".join(parts)


@dataclass(slots=True)
class Difference:
    """One row of the comparison."""

    kind: str
    node_key: str
    attribute: str = ""
    reference_value: str = ""
    candidate_value: str = ""
    detail: str = ""

    @property
    def label(self) -> str:
        return KIND_LABELS.get(self.kind, self.kind)


@dataclass(slots=True)
class ComparisonResult:
    """Differences plus the evidence needed to judge them."""

    differences: list[Difference] = field(default_factory=list)
    missing: int = 0
    extra: int = 0
    changed: int = 0
    not_comparable: int = 0
    truncated: int = 0
    warnings: list[str] = field(default_factory=list)
    reference_endpoint: str = ""
    candidate_endpoint: str = ""
    reference_roots: list[str] = field(default_factory=list)
    candidate_roots: list[str] = field(default_factory=list)
    reference_nodes: int = 0
    candidate_nodes: int = 0
    like_for_like: bool = True

    @property
    def total_differences(self) -> int:
        return self.missing + self.extra + self.changed + self.not_comparable

    def has_differences(self) -> bool:
        return self.total_differences > 0

    def summary_text(self) -> str:
        parts = [
            f"{self.missing} only in reference",
            f"{self.extra} only in candidate",
            f"{self.changed} changed",
            f"{self.not_comparable} not comparable",
        ]
        text = ", ".join(parts)
        if self.truncated:
            text += f"; {self.truncated} more row(s) not listed"
        text += " · like-for-like" if self.like_for_like else " · NOT like-for-like"
        return text
