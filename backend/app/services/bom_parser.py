"""Structured BOM intake with physical-unit normalization and source evidence."""
from pathlib import Path
from collections import Counter
from decimal import Decimal, InvalidOperation
import csv
import io
import json
import re
import hashlib
from app.services.bom_measurements import normalize_bom_measurements
from app.services.measurement_fallback import apply_measurement_fallback
from app.services.bom_description import parse_description
from app.services.bom_semantics import enrich_descriptions
from app.services.description_model import configured_model

def normalize(text):
    return " ".join(re.findall(r"[a-z0-9]+", str(text).casefold()))

ALIASES = {
    "chemistry": ("chemistry", "cell chemistry", "battery chemistry", "cathode chemistry"),
    "id": ("id", "item id", "component id", "material line id", "part number", "cad part id"),
    "parent_id": ("parent", "parent id", "parent item id"),
    "parent_description": ("parent part", "parent description"),
    "description": ("component", "description", "part", "assembly part", "item description"),
    "material": ("material", "material name", "materials", "material composition", "stated material"),
    "material_id": ("material id",), "quantity": ("qty", "quantity", "qty assembly", "quantity assembly", "qty parent", "quantity parent"),
    "specification": ("specification", "proposed grade or spec", "grade", "spec"),
    "mass_kg": ("mass kg", "weight kg", "total mass kg"),
    "mass_g": ("mass g", "weight g", "total mass g"),
    "mass": ("mass", "weight", "total mass"), "unit": ("unit", "mass unit"),
    "unit_mass_kg": ("unit mass kg",),
    "activities": ("activities", "manufacturing activities", "manufacturing process", "process", "operations"),
    "accounting": ("accounting",),
    "composition_evidence": ("composition evidence", "material evidence"),
    "supplier_confirmation_required": ("supplier confirmation required",),
}

HEADER_MAP = {alias: name for name, aliases in ALIASES.items() for alias in aliases}
QUANTITY_BASES = {"qty assembly": "per_assembly", "quantity assembly": "per_assembly",
                  "qty parent": "per_parent", "quantity parent": "per_parent"}

def number(value):
    if isinstance(value, bool):
        raise ValueError("boolean is not a quantity")
    try:
        result = Decimal(str(value).strip())
    except InvalidOperation as exc:
        raise ValueError("invalid numeric value") from exc
    if not result.is_finite() or result < 0:
        raise ValueError("quantity must be finite and nonnegative")
    return result

def parse_bom(path, *, description_model=None, use_configured_model=True):
    """Parse structured CSV/TSV, JSON or XLSX; no OCR or LLM header guessing."""
    path = Path(path)
    with path.open('rb') as stream:
        file_hash = hashlib.file_digest(stream, 'sha256').hexdigest()
    extension = path.suffix.lower()
    raw_rows = []
    worksheet_context = []
    if extension in (".csv", ".tsv"):
        text = path.read_text(encoding="utf-8-sig")
        try:
            delimiter = csv.Sniffer().sniff(text[:8192], delimiters=",\t;").delimiter
        except csv.Error:
            delimiter = "\t" if extension == ".tsv" else ","
        reader = csv.reader(io.StringIO(text), delimiter=delimiter)
        headers = next(reader, [])
        if len(headers) != len(set(headers)):
            raise ValueError("Duplicate BOM headers")
        for line, values in enumerate(reader, 2):
            if not any(values):
                continue
            if len(values) != len(headers):
                raise ValueError(f"Malformed BOM row {line}: column count mismatch")
            raw_rows.append((f"row:{line}", dict(zip(headers, values))))
    elif extension == ".json":
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        rows = data.get("components") if isinstance(data, dict) else data
        if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
            raise ValueError("JSON BOM must be an array or a components array")
        raw_rows = [(f"components:{i}", row) for i, row in enumerate(rows)]
    elif extension == ".xlsx":
        from openpyxl import load_workbook
        book = load_workbook(path, read_only=False, data_only=False)
        try:
            for sheet in book:
                from openpyxl.utils.cell import range_boundaries
                bounds = range_boundaries(sheet.auto_filter.ref) if sheet.auto_filter.ref else None
                headers = None
                notes = []
                for line, cells in enumerate(sheet.iter_rows(values_only=True), 1):
                    if bounds and not bounds[1] <= line <= bounds[3]:
                        if any(v is not None for v in cells):
                            notes.append({"row": line, "cells": list(cells)})
                        continue
                    selected = cells[bounds[0]-1:bounds[2]] if bounds else cells
                    if headers is None:
                        recognized = {HEADER_MAP.get(normalize(v)) for v in selected if v is not None} - {None}
                        # A data cell named "Part" is not sufficient to declare a table.
                        if len(recognized) >= 2 and recognized.intersection({"description", "material", "material_id"}):
                            headers = [str(v) if v is not None else f"column_{i}" for i, v in enumerate(selected)]
                            if len(headers) != len(set(headers)):
                                raise ValueError("Duplicate XLSX BOM headers")
                        elif any(v is not None for v in cells):
                            notes.append({"row": line, "cells": list(cells)})
                        continue
                    if any(v is not None for v in selected):
                        raw_rows.append((f"sheet:{sheet.title}:row:{line}", dict(zip(headers, selected))))
                worksheet_context.append({"sheet": sheet.title, "table_range": sheet.auto_filter.ref,
                    "parsed_as_bom": headers is not None, "non_bom_rows": notes})
        finally:
            book.close()
    else:
        raise ValueError("Supported BOM formats: CSV, TSV, JSON, XLSX. Scanned PDF/OCR is not trained.")
    rows = []
    for reference, raw in raw_rows:
        # Preserve date-like spreadsheet cells as text in the evidence snapshot.
        raw = json.loads(json.dumps(raw, default=str))
        fields, gaps = {}, []
        for key, value in raw.items():
            canonical = HEADER_MAP.get(normalize(key))
            if not canonical or value is None or value == "":
                continue
            if canonical in fields and str(fields[canonical]) != str(value) and canonical not in {'mass','mass_kg','mass_g','unit_mass_kg','quantity'}:
                raise ValueError(f"Ambiguous {canonical} columns at {reference}")
            if isinstance(value, str) and value.startswith("="):
                gaps.append(f"unevaluated_formula:{canonical}")
                continue
            fields[canonical] = value
        if not any(k in fields for k in ("description", "material", "material_id")):
            gaps.append("missing_material_and_description")
        if normalize(fields.get("material", "")) in {"unspecified", "unspecified in step", "not specified", "unknown", "tbd", "n a"}:
            gaps.append("unresolved_material")
        physical = normalize_bom_measurements(raw, f"sha256:{file_hash}:{reference}")
        physical = apply_measurement_fallback(raw, physical, f"sha256:{file_hash}:{reference}")
        gaps.extend(physical['gaps'])
        count = physical['normalized'].get('quantity')
        if count and count['quantity_kind'] == 'count':
            fields['quantity'] = format(Decimal(str(count['value'])), 'f')
        basis_columns = {key: QUANTITY_BASES[normalize(key)] for key, value in raw.items()
                         if normalize(key) in QUANTITY_BASES and value is not None and value != ""}
        declared_basis = next(iter(basis_columns.values())) if len(set(basis_columns.values())) == 1 else "unresolved"
        if len(set(basis_columns.values())) > 1:
            gaps.append("conflicting_quantity_bases")
        # Raw values remain in raw_fields; downstream calculations use normalized measurements.
        rows.append({"component_id": str(fields.get("id", reference)),
                     "parent_id": str(fields.get("parent_id", "")),
                     "fields": fields, "raw_fields": raw,
                     "stated_mass_kg": physical['stated_mass_kg'],
                     "evidence_reference": f"sha256:{file_hash}:{reference}", "gaps": sorted(set(gaps)),
                     "measurements": physical,
                     "quantity_basis": {"basis": declared_basis, "columns": basis_columns},
                     "description_interpretation": parse_description(
                         fields.get('description',''), fields.get('material',''), fields.get('specification',''),
                         parent_description=fields.get('parent_description',''), parent_id=fields.get('parent_id',''),
                         reference=f"sha256:{file_hash}:{reference}")})
    if not rows:
        raise ValueError("No structured BOM rows found")
    counts = Counter(r["component_id"] for r in rows)
    parents = {r["component_id"]: r["parent_id"] for r in rows}
    for row in rows:
        if counts[row["component_id"]] > 1:
            row["gaps"].append("duplicate_component_id")
        if row["parent_id"] and row["parent_id"] not in parents:
            row["gaps"].append("parent_not_in_this_file")
        seen, node = set(), row["component_id"]
        while node in parents and node not in seen:
            seen.add(node)
            node = parents[node]
        if node in seen:
            row["gaps"].append("parent_cycle")
    return enrich_descriptions({"source_file": path.name, "source_sha256": file_hash, "rows": rows,
                                "worksheet_context": json.loads(json.dumps(worksheet_context, default=str))},
                               model=description_model if description_model is not None else configured_model() if use_configured_model else None)
