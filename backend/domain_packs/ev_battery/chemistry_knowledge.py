"""EV-owned battery-chemistry knowledge records; no inference behavior.

The records use the WS3 ``KnowledgeEntity`` envelope and are exposed through
the generic read-only ``KnowledgeRepository`` protocol. They describe known
chemistry families only; this module does not map input signals to chemistry.
"""
from __future__ import annotations

from collections.abc import Iterable

from app.core.knowledge import Evidence, KnowledgeEntity


_DOE_LITHIUM_ION_ASSESSMENT = "https://www.energy.gov/sites/default/files/2023-07/Technology%20Strategy%20Assessment%20-%20Lithium-ion_0.pdf"
_DOE_BATTERY_PROGRESS_REPORT = "https://www.energy.gov/sites/default/files/2018/05/f51/Batteries_FY2017_APR_Final_Part3of3.pdf"
_DOE_CIRCULAR_ECONOMY_REPORT = "https://www.energy.gov/sites/default/files/2023-03/Sustainable%20Manufacturing%20and%20Circular%20Economy%20Report_final.pdf"


def _aliases(*values: str, evidence_id: str) -> tuple[dict[str, str], ...]:
    """Attach provenance to each curated display alias.

    Normalization is governance metadata, not a lookup or decision rule.
    """
    return tuple(
        {"value": value, "normalized": value.casefold().replace("₄", "4").replace("₂", "2"), "evidence_id": evidence_id}
        for value in values
    )


def _family(
    *,
    entity_id: str,
    canonical_name: str,
    aliases: tuple[dict[str, str], ...],
    evidence: tuple[Evidence, ...],
    variants: tuple[dict[str, object], ...] = (),
) -> KnowledgeEntity:
    return KnowledgeEntity(
        entity_type="material",
        entity_id=entity_id,
        domain_id="ev_battery",
        version="1.0.0",
        source="U.S. Department of Energy technical reports",
        evidence=evidence,
        # Source/knowledge confidence only; never a classification confidence.
        confidence=0.85,
        approval_status="pending_scientific_methodology_validation",
        effective_date="2026-09-10",
        attributes={
            "knowledge_kind": "battery_chemistry_family",
            "canonical_name": canonical_name,
            "aliases": aliases,
            "variants": variants,
            "source_type": "government_technical_report",
            "confidence_kind": "source_knowledge",
            "record_scope": "lithium-ion cathode chemistry family",
        },
    )


_DOE_ASSESSMENT_EVIDENCE = Evidence(
    evidence_id="ev-battery-chemistry:doe-oe-0031",
    kind="government_technical_report",
    reference=_DOE_LITHIUM_ION_ASSESSMENT,
    excerpt="DOE lists LFP, LCO, NMC, LMO, and NCA among lithium-ion cathode material classes.",
)
_DOE_FORMULA_EVIDENCE = Evidence(
    evidence_id="ev-battery-chemistry:doe-fy2017-apr",
    kind="government_technical_report",
    reference=_DOE_BATTERY_PROGRESS_REPORT,
    excerpt="DOE identifies LCO, LMO, NMC, NCA, and LFP labels with representative cathode material formulas.",
)
_DOE_NMC_VARIANT_EVIDENCE = Evidence(
    evidence_id="ev-battery-chemistry:doe-circular-economy-2023",
    kind="government_technical_report",
    reference=_DOE_CIRCULAR_ECONOMY_REPORT,
    excerpt="DOE's cited table includes NMC 333, 532, 622, and 811 as NMC variants.",
)


CHEMISTRY_ENTITIES: tuple[KnowledgeEntity, ...] = (
    _family(
        entity_id="ev.battery.chemistry.lfp",
        canonical_name="Lithium Iron Phosphate",
        aliases=_aliases("LFP", "LiFePO4", "LiFePO₄", "Lithium Iron Phosphate", evidence_id=_DOE_FORMULA_EVIDENCE.evidence_id),
        evidence=(_DOE_ASSESSMENT_EVIDENCE, _DOE_FORMULA_EVIDENCE),
    ),
    _family(
        entity_id="ev.battery.chemistry.nmc",
        canonical_name="Lithium Nickel Manganese Cobalt Oxide",
        aliases=_aliases("NMC", "Nickel Manganese Cobalt", "Nickel-Manganese-Cobalt", evidence_id=_DOE_ASSESSMENT_EVIDENCE.evidence_id),
        evidence=(_DOE_ASSESSMENT_EVIDENCE, _DOE_FORMULA_EVIDENCE, _DOE_NMC_VARIANT_EVIDENCE),
        variants=({"variant_id": "811", "label": "NMC 811", "family_id": "ev.battery.chemistry.nmc", "evidence_id": _DOE_NMC_VARIANT_EVIDENCE.evidence_id},),
    ),
    _family(
        entity_id="ev.battery.chemistry.nca",
        canonical_name="Lithium Nickel Cobalt Aluminum Oxide",
        aliases=_aliases("NCA", "Nickel Cobalt Aluminum", "Nickel-Cobalt-Aluminum", evidence_id=_DOE_FORMULA_EVIDENCE.evidence_id),
        evidence=(_DOE_ASSESSMENT_EVIDENCE, _DOE_FORMULA_EVIDENCE),
    ),
    _family(
        entity_id="ev.battery.chemistry.lmo",
        canonical_name="Lithium Manganese Oxide",
        aliases=_aliases("LMO", "LiMn2O4", "Lithium Manganese Oxide", evidence_id=_DOE_FORMULA_EVIDENCE.evidence_id),
        evidence=(_DOE_ASSESSMENT_EVIDENCE, _DOE_FORMULA_EVIDENCE),
    ),
    _family(
        entity_id="ev.battery.chemistry.lco",
        canonical_name="Lithium Cobalt Oxide",
        aliases=_aliases("LCO", "LiCoO2", "Lithium Cobalt Oxide", evidence_id=_DOE_FORMULA_EVIDENCE.evidence_id),
        evidence=(_DOE_ASSESSMENT_EVIDENCE, _DOE_FORMULA_EVIDENCE),
    ),
)


class EVBatteryChemistryKnowledgeRepository:
    """Read-only EV implementation of the generic ``KnowledgeRepository`` contract."""

    def __init__(self, entities: Iterable[KnowledgeEntity] = CHEMISTRY_ENTITIES) -> None:
        records = tuple(entities)
        keys = {(entity.entity_type, entity.entity_id) for entity in records}
        if len(keys) != len(records):
            raise ValueError("duplicate EV battery chemistry canonical entity ID")
        if any(entity.domain_id != "ev_battery" for entity in records):
            raise ValueError("EV chemistry repository may contain only ev_battery entities")
        self._entities = records

    def get(self, *, entity_type: str, entity_id: str) -> KnowledgeEntity | None:
        return next((entity for entity in self._entities if entity.entity_type == entity_type and entity.entity_id == entity_id), None)

    def list(self, *, entity_type: str | None = None) -> list[KnowledgeEntity]:
        return [entity for entity in self._entities if entity_type is None or entity.entity_type == entity_type]

    def provenance(self, *, entity_type: str, entity_id: str) -> tuple[Evidence, ...]:
        entity = self.get(entity_type=entity_type, entity_id=entity_id)
        return entity.evidence if entity else ()


def chemistry_repository() -> EVBatteryChemistryKnowledgeRepository:
    return EVBatteryChemistryKnowledgeRepository()


__all__ = ["CHEMISTRY_ENTITIES", "EVBatteryChemistryKnowledgeRepository", "chemistry_repository"]
