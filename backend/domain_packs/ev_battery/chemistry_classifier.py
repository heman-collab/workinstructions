"""Deterministic EV chemistry classification over EV-1B knowledge records.

This is a domain-local future consumer of the read-only chemistry repository.
It accepts supplied text evidence only; it does not fetch data, infer an
unstated chemistry, alter a Product Twin, or register a runtime domain pack.
"""
from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from typing import Any

from app.core.knowledge import KnowledgeEntity, KnowledgeRepository
from domain_packs.ev_battery.chemistry_knowledge import chemistry_repository


def _normalize(value: str) -> str:
    """Normalize supplied text for deterministic, non-semantic alias matching."""
    return re.sub(r"\s+", " ", value.casefold().replace("₄", "4").replace("₂", "2").replace("-", " ")).strip()


def _contains_alias(*, text: str, alias: str) -> bool:
    # Word boundaries prevent an abbreviation such as LFP from matching inside
    # a longer unrelated token. Formula and phrase aliases are equally literal.
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(_normalize(alias))}(?![a-z0-9])", text))


def _as_texts(evidence: str | Iterable[str]) -> tuple[str, ...]:
    if isinstance(evidence, str):
        return (evidence,)
    return tuple(value for value in evidence if isinstance(value, str))


def _entity_evidence(entity: KnowledgeEntity) -> list[dict[str, str]]:
    return [
        {
            "evidence_id": item.evidence_id,
            "kind": item.kind,
            "reference": item.reference,
            "excerpt": item.excerpt,
        }
        for item in entity.evidence
    ]


def _matches(repository: KnowledgeRepository, texts: tuple[str, ...]) -> list[dict[str, Any]]:
    matches: list[dict[str, Any]] = []
    for entity in repository.list(entity_type="material"):
        if entity.domain_id != "ev_battery" or entity.attributes.get("knowledge_kind") != "battery_chemistry_family":
            continue
        for input_index, original in enumerate(texts):
            normalized = _normalize(original)
            for alias in entity.attributes.get("aliases", ()):
                alias_value = str(alias.get("value", ""))
                if alias_value and _contains_alias(text=normalized, alias=alias_value):
                    matches.append(
                        {
                            "input_index": input_index,
                            "matched_alias": alias_value,
                            "alias_evidence_id": str(alias["evidence_id"]),
                            "entity_id": entity.entity_id,
                            "canonical_name": entity.attributes["canonical_name"],
                            "knowledge_confidence": entity.confidence,
                            "knowledge_evidence": _entity_evidence(entity),
                        }
                    )
                    break
    return matches


def _variant(entity: KnowledgeEntity, texts: tuple[str, ...]) -> dict[str, str] | None:
    normalized = " ".join(_normalize(text) for text in texts)
    for variant in entity.attributes.get("variants", ()):
        label = str(variant.get("label", ""))
        if label and _contains_alias(text=normalized, alias=label):
            return {key: str(value) for key, value in variant.items()}
    return None


def classify_chemistry(
    evidence: str | Iterable[str], *, repository: KnowledgeRepository | None = None
) -> dict[str, Any]:
    """Classify explicit EV chemistry evidence using deterministic agreement.

    ``classification_confidence`` is the proportion of family match records
    that support the selected family. It is a reproducible *result* measure,
    never the source/knowledge confidence carried by the knowledge entity.
    """
    texts = _as_texts(evidence)
    if not texts:
        return {
            "status": "unresolved",
            "classification": None,
            "classification_confidence": None,
            "confidence_method": "uncovered",
            "supporting_evidence": [],
            "unresolved_signals": ["no_text_evidence_supplied"],
            "conflicting_signals": [],
        }

    repository = repository or chemistry_repository()
    matches = _matches(repository, texts)
    by_entity: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for match in matches:
        by_entity[match["entity_id"]].append(match)

    if not matches:
        return {
            "status": "unresolved",
            "classification": None,
            "classification_confidence": None,
            "confidence_method": "uncovered",
            "supporting_evidence": [],
            "unresolved_signals": ["no_supported_chemistry_alias_detected"],
            "conflicting_signals": [],
        }

    if len(by_entity) != 1:
        return {
            "status": "ambiguous",
            "classification": None,
            "classification_confidence": None,
            "confidence_method": "conflict_unresolved",
            "supporting_evidence": matches,
            "unresolved_signals": [],
            "conflicting_signals": sorted(by_entity),
        }

    entity_id, supporting = next(iter(by_entity.items()))
    entity = repository.get(entity_type="material", entity_id=entity_id)
    assert entity is not None  # derived from this repository's list() above
    confidence = round(len(supporting) / len(matches), 4)
    return {
        "status": "classified",
        "classification": {
            "entity_id": entity.entity_id,
            "canonical_name": entity.attributes["canonical_name"],
            "variant": _variant(entity, texts),
            "knowledge_confidence": entity.confidence,
            "knowledge_approval_status": entity.approval_status,
        },
        "classification_confidence": confidence,
        "confidence_method": "deterministic_evidence_agreement",
        "supporting_evidence": supporting,
        "unresolved_signals": [],
        "conflicting_signals": [],
    }


__all__ = ["classify_chemistry"]
