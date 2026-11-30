"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


from app.services.bom_description import parse_description

import re

BLANK_STATES = {"unknown", "raw_stock", "rectangular_blank", "profiled_blank", "finished_part"}

def interpret_description(description, material, *, features=None, stock_form=None, blank_state="unknown"):
    if not isinstance(blank_state, str) or blank_state not in BLANK_STATES:
        raise ValueError("blank_state must be unknown, raw_stock, rectangular_blank, profiled_blank or finished_part")
    text = f"{description} {material}".lower()
    if blank_state == "unknown" and re.search(r"\bprofiled blank\b", text):
        blank_state = "profiled_blank"
    # Preserve the original designation: T6061 must not silently become 6061-T6.
    ambiguities = []
    normalized_material = str(material)
    if re.search(r"\bt6061\b", text):
        ambiguities.append("T6061 interpreted tentatively as alloy 6061; temper is unspecified, not assumed T6")
        normalized_material = re.sub(r"\bt6061\b", "6061", normalized_material, flags=re.I)
    if not str(material).strip():
        # Only recover a material when the description actually states it.
        match = re.search(r"\b(alumini?um|steel|stainless|copper|brass|bronze|nylon|silicone|t?6061)\b", text)
        normalized_material = match.group(0).lower().replace("t6061", "6061") if match else ""
    parsed = parse_description(description, material)
    dimensions = {k:v for k,v in parsed['dimension_constraints_mm'].items()
                  if k in {'length_mm','width_mm','height_mm','thickness_mm'}}
    result = {"features": features, "stock_form": stock_form, "effective_material": normalized_material,
              "description_dimensions": dimensions, "blank_state": blank_state,
              "part_names_used": False, "feature_evidence": {}, "ambiguities": ambiguities,
              "excluded_steps": [], "conditional_considerations": [],
              "probability_basis": "qualitative engineering rules; numeric probabilities are not calibrated"}
    result['description_parse'] = parsed
    result['ambiguities'].extend(parsed['issues'])
    if features is not None:
        # An explicit empty feature array is also authoritative.
        return result
    result["features"] = []
    description_tokens = str(description).lower()
    # Mask explicitly negated attributes before the legacy route-cue rules run.
    for attribute in parsed['attributes']:
        if attribute['polarity']=='negated' and attribute['evidence']['field']=='description':
            start,end=attribute['evidence']['span']
            description_tokens=description_tokens[:start]+' '*(end-start)+description_tokens[end:]
    text = description_tokens + ' ' + str(material).lower()
    if not stock_form:
        for pattern, value in [(r"\bpowder\b", "powder"), (r"\bfoil\b", "foil"), (r"\bliquid\b", "liquid"),
                               (r"\bsheet(?:[ -]metal)?\b", "sheet"), (r"\bplate\b", "plate"),
                               (r"\btub(?:e|ing)\b", "tube"), (r"\bbar(?: stock)?\b", "bar")]:
            if re.search(pattern, text):
                result["stock_form"] = value
                break
    if blank_state == "finished_part":
        result["excluded_steps"] = [{"goal":"part_manufacture", "reason":"Finished part supplied; upstream manufacture is outside this scenario"}]
        return result

    def add(ident, kind, reason, confidence="tentative", condition=None):
        previous = result["features"][-1]["id"] if result["features"] else None
        result["features"].append({"id":ident,"kind":kind,"depends_on":[previous] if previous else []})
        result["feature_evidence"][ident] = {"origin":"description_inference", "reason":reason,
            "likelihood":confidence, "probability":None, "condition":condition}

    if result["stock_form"] in {"sheet", "plate"}:
        if blank_state == "profiled_blank":
            result["excluded_steps"].append({"goal":"planar_profile", "reason":"Final flat outline supplied as a profiled blank; no downstream outline cutting assumed"})
        else:
            add("outline", "planar_profile", "Sheet/plate workpiece may require an outline cut",
                condition="Retain if incoming stock does not already match the required flat outline; blank dimensions/layout refine this")
            add("edges", "edge_condition", "Cut edges may need burr removal",
                condition="Only if the selected cutting process leaves unacceptable burrs")
        if result["stock_form"] == "sheet" and re.search(r"\b(enclosure|cabinet|box|tray|channel|folded|bent|bracket)\b", description_tokens):
            add("formed_shape", "angular_fold", "Description suggests a formed sheet shape",
                "likely", "Assumes a bent-sheet design; separate-panel construction remains an alternative to validate")
    else:
        # Reusable geometric cues may combine; these are not whole-product routes.
        if re.search(r"\b(threaded|bolt|screw)\b", description_tokens):
            add("thread", "external_thread", "Name suggests an external thread; head and other geometry are not established")
        elif re.search(r"\b(shaft|axle|cylindrical|round pin)\b", description_tokens):
            add("round_surface", "external_cylindrical_surface", "Name suggests an external cylindrical surface")
        if result["features"] and not result["stock_form"]:
            result["stock_form"] = "bar"
            result["ambiguities"].append("Bar stock is one candidate starting state, not established feedstock; formed-stock alternatives are not enumerated")
    if re.search(r"\b(pocket|recess)\b", description_tokens):
        add("recess", "pocket", "Description states a pocket/recess")
    if re.search(r"\b(through[ -]hole|perforated)\b", description_tokens):
        add("hole", "through_hole", "Description indicates a through opening; it may instead be integrated into outline cutting")
    if result["features"]:
        add("inspection", "dimensional_acceptance", "Candidate dimensional check after described forming/features", "likely")
        result["part_names_used"] = True
        result["conditional_considerations"] = [
            {"requirement":"joining", "condition":"Only if the construction includes seams or separate pieces; no welding method assumed"},
            {"requirement":"surface_finish", "condition":"Only if a coating or finish is specified"},
        ]
    return result
