"""Read-only, evidence-scoped EV component material knowledge; no BOM mapping."""
from __future__ import annotations
from collections.abc import Iterable
from app.core.knowledge import Evidence, KnowledgeEntity

_BASICS_URL = "https://www.energy.gov/sites/default/files/2023-09/KORE_PowerEA_Sept%202023%20Appendices.pdf"
_COMPONENTS_URL = "https://cleancities.energy.gov/files/u/news_events/document/921/file/EVs%20and%20Their%20Batteries%20-%20A%20Life%20Cycle%20Perspective%20on%20Environmental%20Impacts.pdf?2d7bbb7af7="
_CHEMISTRY_URL = "https://www.energy.gov/sites/default/files/2023-07/Technology%20Strategy%20Assessment%20-%20Lithium-ion_0.pdf"

_BASICS = Evidence("ev-battery-material:doe-battery-basics", "government_technical_report", _BASICS_URL, "DOE describes lithium-metal-oxide cathodes, graphite-based anodes, electrolyte, and microporous polymer separators.")
_COMPONENTS = Evidence("ev-battery-material:doe-ev-components", "government_technical_report", _COMPONENTS_URL, "DOE illustrates copper and aluminum current collectors alongside cell components.")
_CHEMISTRY = Evidence("ev-battery-material:doe-lithium-ion-assessment", "government_technical_report", _CHEMISTRY_URL, "DOE lists LFP, LCO, NMC, LMO, and NCA lithium-ion cathode classes.")

def _material(entity_id: str, name: str, role_id: str, evidence: tuple[Evidence, ...], chemistry: tuple[str, ...] = ()) -> KnowledgeEntity:
    return KnowledgeEntity(
        entity_type="material", entity_id=entity_id, domain_id="ev_battery", version="1.0.0",
        source="U.S. Department of Energy technical reports", evidence=evidence, confidence=0.8,
        approval_status="pending_scientific_methodology_validation", effective_date="2026-09-10",
        attributes={
            "canonical_name": name, "knowledge_kind": "battery_component_material",
            "relationship": {"relation": "material_for_role", "target_id": role_id, "evidence_id": evidence[0].evidence_id},
            "applies_to_chemistry_family": chemistry,
            "confidence_kind": "source_knowledge",
            "scope": "evidence-scoped material assertion; not quantity, grade, composition, or universal design",
        },
    )

MATERIAL_ENTITIES: tuple[KnowledgeEntity, ...] = (
    _material("ev.battery.material.cathode.lfp", "Lithium Iron Phosphate", "ev.battery.role.cathode_active_material", (_CHEMISTRY,), ("ev.battery.chemistry.lfp",)),
    _material("ev.battery.material.cathode.nmc", "Lithium Nickel Manganese Cobalt Oxide", "ev.battery.role.cathode_active_material", (_CHEMISTRY,), ("ev.battery.chemistry.nmc",)),
    _material("ev.battery.material.cathode.nca", "Lithium Nickel Cobalt Aluminum Oxide", "ev.battery.role.cathode_active_material", (_CHEMISTRY,), ("ev.battery.chemistry.nca",)),
    _material("ev.battery.material.cathode.lmo", "Lithium Manganese Oxide", "ev.battery.role.cathode_active_material", (_CHEMISTRY,), ("ev.battery.chemistry.lmo",)),
    _material("ev.battery.material.cathode.lco", "Lithium Cobalt Oxide", "ev.battery.role.cathode_active_material", (_CHEMISTRY,), ("ev.battery.chemistry.lco",)),
    _material("ev.battery.material.anode.graphite", "Graphite", "ev.battery.role.anode_active_material", (_BASICS,)),
    _material("ev.battery.material.separator.microporous_polymer", "Microporous Polymer Separator", "ev.battery.role.separator", (_BASICS,)),
    _material("ev.battery.material.electrolyte.solution", "Electrolyte Solution", "ev.battery.role.electrolyte", (_BASICS,)),
    _material("ev.battery.material.current_collector.copper", "Copper", "ev.battery.role.current_collector", (_COMPONENTS,)),
    _material("ev.battery.material.current_collector.aluminum", "Aluminum", "ev.battery.role.current_collector", (_COMPONENTS,)),
)

class EVBatteryMaterialKnowledgeRepository:
    def __init__(self, entities: Iterable[KnowledgeEntity] = MATERIAL_ENTITIES) -> None:
        self._entities = tuple(entities)
        if len({entity.entity_id for entity in self._entities}) != len(self._entities):
            raise ValueError("duplicate EV battery material canonical entity ID")
    def get(self, *, entity_type: str, entity_id: str) -> KnowledgeEntity | None:
        return next((entity for entity in self._entities if entity.entity_type == entity_type and entity.entity_id == entity_id), None)
    def list(self, *, entity_type: str | None = None) -> list[KnowledgeEntity]:
        return [entity for entity in self._entities if entity_type is None or entity.entity_type == entity_type]
    def provenance(self, *, entity_type: str, entity_id: str) -> tuple[Evidence, ...]:
        entity = self.get(entity_type=entity_type, entity_id=entity_id)
        return entity.evidence if entity else ()

def material_repository() -> EVBatteryMaterialKnowledgeRepository: return EVBatteryMaterialKnowledgeRepository()
__all__ = ["MATERIAL_ENTITIES", "EVBatteryMaterialKnowledgeRepository", "material_repository"]
