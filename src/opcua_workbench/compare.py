"""Compare two bounded address-space snapshots.

Identity is the namespace **URI** plus the identifier, never the session namespace
index: the same server can hand out different indexes in two sessions. References
are compared only between nodes that both snapshots contain; edges that point
outside a snapshot are counted, never silently dropped.
"""

from __future__ import annotations

from .models import (
    AddressSpace,
    ComparisonConfig,
    ComparisonResult,
    Difference,
    NodeRecord,
)
from .models.comparison import CHANGED, EXTRA_IN_CANDIDATE, MISSING_IN_CANDIDATE, NOT_COMPARABLE

_ATTRIBUTES = ("node_class", "data_type", "value_rank")


def qualified_key(node_id: str, namespace_uri: str) -> str:
    """``<namespace URI>|<identifier>`` identity of one node."""
    text = str(node_id or "")
    identifier = text.split(";", 1)[1] if text.startswith("ns=") and ";" in text else text
    return f"{namespace_uri or 'urn:unknown'}|{identifier}"


def _records(space: AddressSpace) -> dict[str, NodeRecord]:
    return {
        qualified_key(record.node_id, record.namespace_uri or space.namespace_uri_of(record.node_id)): record
        for record in space.nodes.values()
    }


def _roots(space: AddressSpace) -> list[str]:
    return sorted(qualified_key(root, space.namespace_uri_of(root)) for root in space.roots)


def _outgoing(
    space: AddressSpace, records: dict[str, NodeRecord]
) -> tuple[dict[str, set[tuple[str, str]]], int]:
    """Per-source ``(reference type, target key)`` sets plus edges pointing outside."""
    outgoing: dict[str, set[tuple[str, str]]] = {}
    skipped = 0
    for edge in space.edges:
        source_key = qualified_key(edge.source, space.namespace_uri_of(edge.source))
        target_key = qualified_key(edge.target, space.namespace_uri_of(edge.target))
        if source_key not in records or target_key not in records:
            skipped += 1
            continue
        outgoing.setdefault(source_key, set()).add((edge.reference_type, target_key))
    return outgoing, skipped


def _add(
    result: ComparisonResult,
    config: ComparisonConfig,
    kind: str,
    node_key: str,
    *,
    attribute: str = "",
    reference_value: str = "",
    candidate_value: str = "",
    detail: str = "",
) -> None:
    counts = {
        MISSING_IN_CANDIDATE: "missing",
        EXTRA_IN_CANDIDATE: "extra",
        CHANGED: "changed",
        NOT_COMPARABLE: "not_comparable",
    }
    setattr(result, counts[kind], getattr(result, counts[kind]) + 1)
    if len(result.differences) < config.max_differences:
        result.differences.append(
            Difference(
                kind=kind,
                node_key=node_key,
                attribute=attribute,
                reference_value=reference_value,
                candidate_value=candidate_value,
                detail=detail,
            )
        )
    else:
        result.truncated += 1


def _warnings(
    result: ComparisonResult,
    reference: AddressSpace,
    candidate: AddressSpace,
    config: ComparisonConfig,
    reference_skipped: int,
    candidate_skipped: int,
) -> None:
    if reference.endpoint_url and candidate.endpoint_url and reference.endpoint_url != candidate.endpoint_url:
        result.warnings.append(
            "The sides came from different endpoints "
            f"({reference.endpoint_url} and {candidate.endpoint_url}); "
            "a difference may be a device difference or a different server."
        )
    for label, space in (("reference", reference), ("candidate", candidate)):
        if not space.complete:
            reasons = []
            if space.limits_hit:
                reasons.append("node limit reached")
            if space.cancelled:
                reasons.append("cancelled")
            if space.inaccessible:
                reasons.append(f"{len(space.inaccessible)} node(s) unreadable")
            result.warnings.append(
                f"The {label} snapshot is partial ({', '.join(reasons) or 'incomplete'}); "
                "a difference may be caused by the cut."
            )
            result.like_for_like = False
    if _roots(reference) != _roots(candidate):
        result.warnings.append(
            "The sides were downloaded from different start nodes; the comparison is not like-for-like."
        )
        result.like_for_like = False
    if config.compare_values:
        for label, space in (("reference", reference), ("candidate", candidate)):
            if not space.config.include_values:
                result.warnings.append(
                    f"Values were not read in the {label} snapshot; value differences were not compared."
                )
                result.like_for_like = False
    if config.compare_descriptions:
        for label, space in (("reference", reference), ("candidate", candidate)):
            if not space.config.include_description:
                result.warnings.append(
                    f"Descriptions were not read in the {label} snapshot; description differences "
                    "were not compared."
                )
                result.like_for_like = False
    if reference_skipped or candidate_skipped:
        result.warnings.append(
            f"{reference_skipped + candidate_skipped} reference(s) point outside their snapshot and "
            "were not compared."
        )
    for label, space in (("reference", reference), ("candidate", candidate)):
        if space.references_not_included:
            result.warnings.append(
                f"{space.references_not_included} reference(s) in the {label} snapshot were not "
                "followed because of its node/depth budget; the comparison is of the nodes that "
                "were downloaded."
            )


def compare_address_spaces(
    reference: AddressSpace,
    candidate: AddressSpace,
    config: ComparisonConfig | None = None,
) -> ComparisonResult:
    """Compare two snapshots; never reads, connects or mutates either side."""
    settings = (config or ComparisonConfig()).normalised()
    result = ComparisonResult(
        reference_endpoint=reference.endpoint_url,
        candidate_endpoint=candidate.endpoint_url,
        reference_roots=list(reference.roots),
        candidate_roots=list(candidate.roots),
        reference_nodes=reference.node_count,
        candidate_nodes=candidate.node_count,
    )
    ref_records = _records(reference)
    cand_records = _records(candidate)
    ref_outgoing, ref_skipped = _outgoing(reference, ref_records)
    cand_outgoing, cand_skipped = _outgoing(candidate, cand_records)
    _warnings(result, reference, candidate, settings, ref_skipped, cand_skipped)

    for key in sorted(set(ref_records) - set(cand_records)):
        _add(result, settings, MISSING_IN_CANDIDATE, key, detail=ref_records[key].node_id)
    for key in sorted(set(cand_records) - set(ref_records)):
        _add(result, settings, EXTRA_IN_CANDIDATE, key, detail=cand_records[key].node_id)

    for key in sorted(set(ref_records) & set(cand_records)):
        ref = ref_records[key]
        cand = cand_records[key]
        for attribute in _ATTRIBUTES:
            ref_value = str(getattr(ref, attribute) or "")
            cand_value = str(getattr(cand, attribute) or "")
            if attribute in ref.unavailable and attribute in cand.unavailable:
                continue
            if attribute in ref.unavailable or attribute in cand.unavailable:
                _add(
                    result,
                    settings,
                    NOT_COMPARABLE,
                    key,
                    attribute=attribute,
                    detail="the attribute was refused by one side",
                )
                continue
            if ref_value != cand_value:
                _add(
                    result,
                    settings,
                    CHANGED,
                    key,
                    attribute=attribute,
                    reference_value=ref_value,
                    candidate_value=cand_value,
                )
        if settings.compare_values and reference.config.include_values and candidate.config.include_values:
            _compare_optional_value(result, settings, key, ref, cand)
        if (
            settings.compare_descriptions
            and reference.config.include_description
            and candidate.config.include_description
        ):
            _compare_optional_text(
                result, settings, key, ref, cand, "description", ref.unavailable, cand.unavailable
            )
        if settings.compare_references:
            _compare_references(
                result,
                settings,
                key,
                ref_outgoing.get(key, set()),
                cand_outgoing.get(key, set()),
            )

    result.differences.sort(key=lambda item: (item.kind, item.node_key, item.attribute))
    return result


def _compare_optional_value(
    result: ComparisonResult,
    config: ComparisonConfig,
    key: str,
    ref: NodeRecord,
    cand: NodeRecord,
) -> None:
    ref_refused = "Value" in ref.unavailable
    cand_refused = "Value" in cand.unavailable
    if ref_refused and cand_refused:
        return
    if ref_refused or cand_refused:
        _add(
            result,
            config,
            NOT_COMPARABLE,
            key,
            attribute="value",
            detail="the value was refused on one side",
        )
        return
    if ref.value_text != cand.value_text:
        _add(
            result,
            config,
            CHANGED,
            key,
            attribute="value",
            reference_value=ref.value_text,
            candidate_value=cand.value_text,
        )


def _compare_optional_text(
    result: ComparisonResult,
    config: ComparisonConfig,
    key: str,
    ref: NodeRecord,
    cand: NodeRecord,
    attribute: str,
    ref_unavailable: dict[str, str],
    cand_unavailable: dict[str, str],
) -> None:
    name = "Description"
    ref_refused = name in ref_unavailable
    cand_refused = name in cand_unavailable
    if ref_refused and cand_refused:
        return
    if ref_refused or cand_refused:
        _add(
            result,
            config,
            NOT_COMPARABLE,
            key,
            attribute=attribute,
            detail="the attribute was refused on one side",
        )
        return
    ref_value = getattr(ref, attribute)
    cand_value = getattr(cand, attribute)
    if ref_value != cand_value:
        _add(
            result,
            config,
            CHANGED,
            key,
            attribute=attribute,
            reference_value=ref_value,
            candidate_value=cand_value,
        )


def _compare_references(
    result: ComparisonResult,
    config: ComparisonConfig,
    key: str,
    reference_edges: set[tuple[str, str]],
    candidate_edges: set[tuple[str, str]],
) -> None:
    for reference_type, target in sorted(reference_edges - candidate_edges):
        _add(
            result,
            config,
            CHANGED,
            key,
            attribute="references",
            reference_value=f"{reference_type} -> {target}",
            detail="only in the reference",
        )
    for reference_type, target in sorted(candidate_edges - reference_edges):
        _add(
            result,
            config,
            CHANGED,
            key,
            attribute="references",
            candidate_value=f"{reference_type} -> {target}",
            detail="only in the candidate",
        )
