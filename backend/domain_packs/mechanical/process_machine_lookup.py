"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


from __future__ import annotations

from copy import deepcopy

import json

from math import isfinite

from pathlib import Path

import re

CATALOG = json.loads(Path(__file__).with_name("machine_catalog.json").read_text(encoding="utf-8"))

OPERATIONS = CATALOG["operations"]

MACHINES = CATALOG["machines"]

NUMERIC_FIELDS = {"length_mm", "width_mm", "height_mm", "thickness_mm",
                  "turning_diameter_mm", "turning_length_mm", "bend_length_mm",
                  "wire_diameter_mm", "thread_diameter_mm",
                  "x_travel_mm", "y_travel_mm", "z_travel_mm"}

ALIASES = {"turning": "turn", "milling": "mill", "drilling": "drill", "tapping": "tap",
           "laser cutting": "laser_cut", "waterjet cutting": "waterjet",
           "injection molding": "injection_mold", "welding": "weld",
           "sheet bending": "bend", "gear hobbing": "gear_hob", "inspection": "inspect",
           "grinding": "grind", "thread rolling": "thread_roll", "cold heading": "cold_form"}

MATERIAL_FAMILIES = {"metal", "thermoplastic", "elastomer", "composite", "ceramic", "glass", "mixed", "unknown"}

def validate_constraints(values):
    c = dict(values or {})
    if c.keys() - NUMERIC_FIELDS - {"material", "strength_grade"}:
        raise ValueError("Unknown dimensional/material constraint")
    for k, v in c.items():
        if k in NUMERIC_FIELDS:
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not isfinite(v) or v <= 0:
                raise ValueError(f"{k} must be a positive finite number")
        elif not isinstance(v, str) or not v.strip():
            raise ValueError(f"{k} must be nonempty text")
    return c

def _screen(machine, c):
    failures, checked = [], set()
    limits = machine["limits"]
    for field, maximum in limits.items():
        if field in c:
            checked.add(field)
            if c[field] > maximum:
                failures.append(f"{field}={c[field]} exceeds documented {maximum}")
    if "sheet_long_mm" in limits:
        if "length_mm" in c and "width_mm" in c:
            short, long = sorted([c["length_mm"], c["width_mm"]])
            checked.update(["length_mm", "width_mm"])
            if short > limits["sheet_short_mm"] or long > limits["sheet_long_mm"]:
                failures.append("Sheet does not fit the documented XY envelope in either orientation")
    material = c.get("material", "").lower().replace("aluminium", "aluminum")
    if machine["id"] in {"BUHLER-CARAT", "SMS-HYBREX", "SMS-MP3150"} and material:
        # A real machine is still not a candidate for an explicitly incompatible alloy.
        if re.search(r"\b(steel|iron|titanium)\b", material):
            failures.append("Specified alloy is outside this documented nonferrous configuration")
            checked.add("material")
    if machine["id"] == "SACMA-SP28" and c.get("strength_grade") == "12.9":
        checked.add("strength_grade")
        if c.get("thread_diameter_mm", 0) > 8:
            failures.append("Cited grade 12.9 limit is M8")
    return failures, sorted(checked), sorted(set(c) - checked)

def lookup_process(process, *, material_family="unknown", constraints=None):
    if material_family not in MATERIAL_FAMILIES:
        raise ValueError("Unknown material family")
    if not isinstance(process, str) or not process.strip():
        raise ValueError("Process must be nonempty text")
    c = validate_constraints(constraints)
    key = process.strip().lower()
    key = ALIASES.get(key, key)
    candidates, rejected = [], []
    for machine in MACHINES:
        if key not in machine["operations"]:
            continue
        if material_family not in {"unknown", "mixed"} and material_family not in machine["material_families"]:
            rejected.append({"id": machine["id"], "reasons": ["Material family incompatible"]})
            continue
        failures, checked, unchecked = _screen(machine, c)
        if failures:
            rejected.append({"id": machine["id"], "reasons": failures})
        else:
            candidates.append({
                **deepcopy(machine), "existence_status": "documented_existing_equipment",
                "part_suitability": "candidate_configuration_not_fully_sized",
                "checked_constraints": checked, "unchecked_constraints": unchecked,
                "missing_inputs": ["drawing/CAD", "grade/condition", "tooling and fixture",
                                   "production cycle and capacity", "required tolerances"],
                "installed_at_supplier": None,
            })
    return {
        "process_id": key, "process": OPERATIONS.get(key), "material_family": material_family,
        "status": "existing_equipment_candidates" if candidates else "equipment_catalog_gap" if key in OPERATIONS else "unknown_process",
        "candidates": candidates, "rejected_candidates": rejected,
        "catalog_version": CATALOG["version"], "supplier_confirmation_required": False,
        "discovery_queries": [] if candidates or key not in OPERATIONS else [
            f'{OPERATIONS[key]} industrial equipment manufacturer technical datasheet',
        ],
    }

def coverage():
    return {"version": CATALOG["version"], "process_count": len(OPERATIONS),
            "equipment_entries": len(MACHINES),
            "processes_with_equipment": sorted({p for m in MACHINES for p in m["operations"]}),
            "catalog_gaps": sorted(set(OPERATIONS) - {p for m in MACHINES for p in m["operations"]})}
