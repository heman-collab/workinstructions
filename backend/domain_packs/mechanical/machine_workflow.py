"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


from __future__ import annotations

from collections import defaultdict

from copy import deepcopy

from decimal import Decimal

import hashlib

import json

import re

from .process_machine_lookup import lookup_process, validate_constraints, NUMERIC_FIELDS, coverage

from .capability_planner import VERSION, plan_capabilities, read_requirements

from .description_inference import interpret_description

def normalize(value):
    return " ".join(re.findall(r"[a-z0-9]+", str(value).lower()))

def material_family(material):
    text = normalize(material)
    # Order prevents aluminum oxide -> aluminum and silicone -> silicon.
    patterns = {
        "ceramic": r"\b(alumina|aluminum oxide|aluminium oxide|ceramic|silicon carbide|zirconia|silica)\b",
        "glass": r"\b(glass)\b",
        "elastomer": r"\b(rubber|silicone|pdms|epdm|nbr|fkm|elastomer)\b",
        "thermoplastic": r"\b(thermoplastic|plastic|nylon|polyamide|polyethylene|polypropylene|polycarbonate|pbt|pa66|pa6|pp|pe|pet|peek|ptfe|pom|abs|pvc)\b",
        "composite": r"\b(composite|carbon fiber|carbon fibre|fiberglass|fibreglass|epoxy|mica|g10|fr4)\b",
        "metal": r"\b(steel|stainless|aluminum|aluminium|copper|brass|bronze|titanium|magnesium|cast iron|zinc|6061|6082|7075|ss304)\b",
    }
    # Ignore explicitly described surface coatings when determining bulk material.
    chunks = [s for s in re.split(r"[;|]", str(material)) if not re.search(r"\b(coating|plating|finish)\b", s, re.I)]
    families = set()
    for chunk in chunks:
        value = normalize(chunk)
        matches = {family for family, pattern in patterns.items() if re.search(pattern, value)}
        if "ceramic" in matches:
            matches.discard("metal")
        if "composite" in matches:
            matches.discard("glass")
        if not matches and value:
            matches.add("unknown")
        families.update(matches)
    if "elastomer" in families and families <= {"elastomer", "ceramic"}:
        return "elastomer"  # filled elastomer scenario; grade remains unresolved
    if "composite" in families and families <= {"glass", "composite"}:
        return "composite"
    return next(iter(families)) if len(families) == 1 else "mixed" if families else "unknown"

def infer_routes(description, material, *, force_assembly=False, features=None, stock_form=None, blank_state="unknown"):
    """Compose processes from explicit requirements or reviewable description cues."""
    interpretation = interpret_description(description, material, features=features,
                                          stock_form=stock_form, blank_state=blank_state)
    result = plan_capabilities(material_family(interpretation["effective_material"]),
        features=interpretation["features"], stock_form=interpretation["stock_form"], assembly=force_assembly)
    for route in result["routes"]:
        route["scope"] = "description_inferred_features_only" if interpretation["part_names_used"] else "supplied_features_only"
        for step in route["operation_plan"]:
            step["inference"] = interpretation["feature_evidence"].get(step["feature_id"],
                {"origin":"explicit_feature", "likelihood":"specified_requirement", "probability":None, "condition":None})
    result.update(part_names_used=interpretation["part_names_used"], interpretation=interpretation)
    if interpretation["part_names_used"]:
        result["planning_basis"] = "description_material_stock_hypotheses"
    if blank_state == "finished_part" and features is None and not force_assembly:
        result.update(status="supplied_finished_part", reason="Upstream manufacture outside the selected starting boundary", missing_requirements=[])
    return result

def _constraints(row):
    values = {}
    physical = row.get('measurements')
    if physical is not None:
        from app.core.measurements import normalize_measurement
        for issue in physical['issues']:
            if issue['role'] + '_mm' in NUMERIC_FIELDS:
                raise ValueError(issue['reason'])
        for role, record in physical['normalized'].items():
            key = role + '_mm'
            if key in NUMERIC_FIELDS:
                values[key] = normalize_measurement(record['original'], 'mm')['value']
    for key, value in row.get("raw_fields", {}).items():
        key = normalize(key).replace(" ", "_")
        if key in NUMERIC_FIELDS and value not in (None, ""):
            if physical is not None:
                continue  # Already validated by BOM parsing; never reinterpret raw units.
            if isinstance(value, bool):
                raise ValueError("Boolean dimension")
            values[key] = float(value)
    material = str(row["fields"].get("material", "")).strip()
    if material:
        values["material"] = material
    return validate_constraints(values)

def _prepare_rows(parsed):
    """Group constituent rows by explicit subpart identity, not whole parent mass."""
    grouped, normal = {}, []
    for row in deepcopy(parsed["rows"]):
        raw_keys = {normalize(k) for k in row["raw_fields"]}
        if "material line id" not in raw_keys or not row["parent_id"] or not row["fields"].get("description"):
            normal.append(row)
            continue
        fields = row["fields"]
        recipe = next((v for k, v in row["raw_fields"].items() if normalize(k) == "recipe id"), None)
        key = (row["parent_id"], str(fields["description"]), str(recipe))
        if key not in grouped:
            digest = hashlib.sha256(json.dumps(key).encode()).hexdigest()[:12]
            grouped[key] = {**row, "component_id": row["parent_id"] + ":subpart:" + digest,
                            "fields": {**fields, "material": ""}, "gaps": [],
                            "evidence_reference": [], "constituents": []}
        target = grouped[key]
        # A constituent's geometry cannot silently replace another's requirements.
        engineering = lambda raw: {normalize(k): v for k, v in raw.items()
                                   if normalize(k) in {"features", "stock form"}}
        if engineering(target["raw_fields"]) != engineering(row["raw_fields"]):
            target["gaps"].append("conflicting_engineering_requirements")
        target["fields"]["material"] += ";" + str(fields.get("material", ""))
        target["gaps"].extend(g for g in row["gaps"] if g != "parent_not_in_this_file")
        target["evidence_reference"].append(row["evidence_reference"])
        target["constituents"].append({"id": row["component_id"], "material": fields.get("material"),
                                       "mass_kg": row["stated_mass_kg"]})
    for row in grouped.values():
        masses = [r["mass_kg"] for r in row["constituents"]]
        row["stated_mass_kg"] = str(sum((Decimal(m) for m in masses), Decimal(0))) if all(m is not None for m in masses) else None
    rows = normal + list(grouped.values())
    ids = {r["component_id"] for r in rows}
    parents = {}
    for row in rows:
        parent = row["parent_id"]
        label = row["fields"].get("parent_description")
        if parent and parent not in ids and label:
            if parent in parents and parents[parent]["fields"]["description"] != str(label):
                raise ValueError("Conflicting descriptions for the same parent assembly")
            parents[parent] = {"component_id": parent, "parent_id": "", "fields": {"description": str(label), "material": "mixed"},
                               "raw_fields": {}, "gaps": [], "stated_mass_kg": None,
                               "evidence_reference": [], "virtual_parent": True}
    return rows + list(parents.values())

def recommend_workflow(parsed, *, product_name="Mechanical product", component_constraints=None):
    rows = _prepare_rows(parsed)
    ids = [r["component_id"] for r in rows]
    if len(set(ids)) != len(ids):
        raise ValueError("Duplicate component IDs")
    overrides = component_constraints or {}
    if set(overrides) - set(ids):
        raise ValueError("Constraint override refers to unknown component")
    children = defaultdict(list)
    parents = {r["component_id"]: r["parent_id"] for r in rows}
    for row in rows:
        if row["parent_id"] in parents:
            children[row["parent_id"]].append(row["component_id"])
    # Validate before connecting assembly dependencies.
    for ident in ids:
        visited, node = set(), ident
        while node in parents:
            if node in visited:
                raise ValueError("Parent cycle in mechanical BOM")
            visited.add(node)
            node = parents[node]
    results, unresolved = [], []
    for row in rows:
        ident, fields = row["component_id"], row["fields"]
        description, material = str(fields.get("description", "")), str(fields.get("material", ""))
        assembly = row.get("virtual_parent", False) or bool(children[ident])
        requirement_error = None
        try:
            features, stock_form = read_requirements(row.get("raw_fields", {}))
            raw = {normalize(k).replace(" ", "_"):v for k,v in row.get("raw_fields", {}).items()}
            specification = raw.get("proposed_grade_or_spec") or raw.get("specification") or raw.get("grade") or ""
            inference_description = description + (" " + str(specification) if specification else "")
            inference = infer_routes(inference_description, material, force_assembly=assembly,
                                     features=features, stock_form=stock_form, blank_state=raw.get("blank_state", "unknown"))
        except ValueError as exc:
            requirement_error = str(exc)
            inference = {"status": "unresolved", "reason": requirement_error, "routes": [],
                         "material_family": material_family(material), "features": [],
                         "stock_form": None, "missing_requirements": ["valid engineering requirements"],
                         "unsupported_features": [], "alternatives_truncated": False}
        fatal_gaps = [g for g in row["gaps"] if g in {"duplicate_component_id", "parent_cycle", "missing_material_and_description", "conflicting_engineering_requirements"}]
        dimension_error = None
        try:
            constraints = _constraints(row)
            constraints.update(validate_constraints(overrides.get(ident)))
            interpretation = inference.get("interpretation", {})
            for key, value in interpretation.get("description_dimensions", {}).items():
                if key in constraints and abs(constraints[key] - value) > 1e-6:
                    raise ValueError(f"Conflicting {key} in structured input and description")
                constraints[key] = value
            validate_constraints(constraints)
        except (TypeError, ValueError) as exc:
            constraints, dimension_error = {}, str(exc)
        if fatal_gaps or dimension_error:
            inference = {**inference, "status": "unresolved", "routes": [],
                         "reason": "Invalid identity, material description, dimensions or conflicting engineering requirements"}
        routes = []
        for route in inference["routes"]:
            steps = []
            local_ids = {p["id"]: f"{ident}:{route['id']}:{i+1}"
                         for i, p in enumerate(route["operation_plan"])}
            for i, plan_step in enumerate(route["operation_plan"]):
                op = plan_step["operation"]
                selection = lookup_process(op, material_family=inference["material_family"], constraints=constraints)
                step_id = f"{ident}:{route['id']}:{i+1}"
                steps.append({
                    "step_id": step_id, **selection,
                    "requires": [local_ids[d] for d in plan_step["requires"]],
                    "feature_id": plan_step["feature_id"], "goal": plan_step["goal"],
                    "inference": plan_step["inference"],
                    "condition": plan_step["inference"].get("condition") or "Candidate requires tooling and feature-interaction validation",
                    "energy_kwh": None,
                })
            routes.append({**route, "steps": steps, "route_status": "proposed_not_historical",
                           "missing_equipment_processes": [s["process_id"] for s in steps if not s["candidates"]]})
        record = {
            "component_id": ident, "parent_id": row["parent_id"], "description": description,
            "material": material, "material_family": inference["material_family"],
            "stock_form": inference["stock_form"], "features": inference["features"],
            "missing_requirements": inference["missing_requirements"],
            "unsupported_features": inference["unsupported_features"],
            "alternatives_truncated": inference["alternatives_truncated"],
            "part_names_used": inference.get("part_names_used", False), "requirement_error": requirement_error,
            "interpretation": inference.get("interpretation"), "machine_constraints": constraints,
            "quantity_as_stated": fields.get("quantity"), "retained_mass_kg": row["stated_mass_kg"],
            "source_references": row["evidence_reference"], "constituents": row.get("constituents", []),
            "status": inference["status"], "reason": inference["reason"], "routes": routes,
            "assembly_requires": children[ident], "selected_route": None,
            "gaps": sorted(set(row["gaps"])), "dimension_error": dimension_error,
            "bom_activity_fields_used": False, "supplier_confirmation_required": False,
        }
        results.append(record)
        if not routes and inference["status"] != "supplied_finished_part":
            unresolved.append({"component_id": ident, "description": description, "reason": record["reason"],
                               "needed": inference["missing_requirements"], "unsupported_features": inference["unsupported_features"]})
    leaves = [r for r in results if not children[r["component_id"]]]
    known_masses = [Decimal(r["retained_mass_kg"]) for r in leaves if r["retained_mass_kg"] is not None]
    steps = [s for r in results for route in r["routes"] for s in route["steps"]]
    return {
        "version": VERSION, "product_name": product_name, "source_file": parsed["source_file"],
        "source_sha256": parsed["source_sha256"], "components": results, "unresolved": unresolved,
        "final_assembly": {"requires": [r["component_id"] for r in results if not r["parent_id"] or r["parent_id"] not in parents],
                           "status": "proposed_assembly_dependency", "energy_kwh": None},
        "summary": {
            "source_rows": len(parsed["rows"]), "component_records": len(results),
            "components_with_routes": sum(bool(r["routes"]) for r in results),
            "unresolved_components": len(unresolved),
            "route_alternatives": sum(len(r["routes"]) for r in results),
            "distinct_equipment_candidates": len({m["id"] for s in steps for m in s["candidates"]}),
            "known_leaf_mass_subtotal_kg": str(sum(known_masses, Decimal(0))),
            "leaf_mass_complete": len(known_masses) == len(leaves),
        },
        "catalog_coverage": coverage(), "supplier_confirmation_required": False,
        "limitations": [
            "Family-independent architecture; capability knowledge and geometric inputs are not exhaustive.",
            "Equipment existence is documented; dimensional/process suitability can remain conditional.",
            "Alternative routes are mutually exclusive; never sum their operations or energies.",
            "Quantities preserve source semantics; per-parent multiplication and gross stock/yield are not inferred.",
            "No fitted ML model, actual supplier history or complete energy calculation is asserted.",
        ],
    }
