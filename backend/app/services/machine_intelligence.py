"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


from __future__ import annotations

import re

from app.services.knowledge_loader import confidence_level

from app.core.measurements import normalize_spec_candidate

POWER_PATTERN = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>kw|kilowatt|kilowatts|hp|horsepower|w|watts)\b",
    re.IGNORECASE,
)

THROUGHPUT_PATTERN = re.compile(
    r"(?P<value>\d+(?:,\d{3})*(?:\.\d+)?)\s*(?P<unit>kg/h|kg/hr|kg per hour|kg/hour|garments/hour|pcs/min|stitches/min|sti/min|rpm)\b",
    re.IGNORECASE,
)

CAPACITY_PATTERN = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>kg|litre|liter|l|spindles|needles|feeders)\b",
    re.IGNORECASE,
)

LIQUOR_RATIO_PATTERN = re.compile(
    r"(?:liquor\s*ratio|bath\s*ratio|water\s*ratio)\D{0,20}(?P<value>\d+(?:\.\d+)?)\s*:\s*(?P<denominator>\d+(?:\.\d+)?)",
    re.IGNORECASE,
)

CYCLE_TIME_PATTERN = re.compile(
    r"(?:cycle\s*time|process\s*time|cycle\s*duration)\D{0,12}(?P<value>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>h|hr|hrs|hour|hours|min|mins|minutes)\b",
    re.IGNORECASE,
)

BATCH_KG_PATTERN = re.compile(
    r"(?:max\s*(?:load|batch|capacity|charge)|batch\s*(?:size|capacity|load)|load\s*size|charging\s*capacity)"
    r"\D{0,12}(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>kg)\b",
    re.IGNORECASE,
)

LINEAR_SPEED_PATTERN = re.compile(
    r"(?:cut(?:ting)?\s*speed|feed\s*speed|spreading\s*speed|line\s*speed|speed)\D{0,12}"
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>m/min|m/min\.|meters/min|metres/min|m/s)\b",
    re.IGNORECASE,
)

WIDTH_PATTERN = re.compile(
    r"(?:working\s*width|fabric\s*width|cutting\s*width|width)\D{0,12}(?P<value>\d+(?:\.\d+)?)\s*"
    r"(?P<unit>m|metre|meter|cm|mm)\b",
    re.IGNORECASE,
)

AREA_THROUGHPUT_PATTERN = re.compile(
    r"(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>m2/h|m2/hr|m2/hour|m²/h|m²/hour|sqm/h|sqm/hour)\b",
    re.IGNORECASE,
)

def _first_matches(pattern: re.Pattern[str], text: str, limit: int = 6) -> list[dict[str, object]]:
    matches: list[dict[str, object]] = []
    # PDF table flattening must not attach the previous row's number to a
    # following standalone unit heading (e.g. die weight 1422 -> kW).
    for line_number, line, match in ((n, line, m) for n, line in enumerate(text.splitlines(), 1) for m in pattern.finditer(line)):
        payload = {key: value for key, value in match.groupdict().items() if value is not None}
        payload["raw"] = match.group(0)
        payload["text_line"] = line_number
        payload["context"] = line[max(0, match.start()-100):match.end()+100]
        matches.append(payload)
        if len(matches) >= limit:
            break
    return matches

def extract_machine_specs(text: str, machine_model_id: str = "", source: str = "uploaded_text") -> dict[str, object]:
    normalized = "\n".join(" ".join(line.split()) for line in text.splitlines())
    power = _first_matches(POWER_PATTERN, normalized)
    throughput = _first_matches(THROUGHPUT_PATTERN, normalized)
    capacity = _first_matches(CAPACITY_PATTERN, normalized)
    liquor_ratio = _first_matches(LIQUOR_RATIO_PATTERN, normalized)
    extracted_fields = {
        "power": power,
        "throughput": throughput,
        "capacity": capacity,
        "liquor_ratio": liquor_ratio,
        "cycle_time": _first_matches(CYCLE_TIME_PATTERN, normalized),
        "batch_load": _first_matches(BATCH_KG_PATTERN, normalized),
        "linear_speed": _first_matches(LINEAR_SPEED_PATTERN, normalized),
        "working_width": _first_matches(WIDTH_PATTERN, normalized),
        "area_throughput": _first_matches(AREA_THROUGHPUT_PATTERN, normalized),
    }
    populated = sum(bool(extracted_fields[key]) for key in ('power','throughput','capacity','liquor_ratio'))
    for field, candidates in extracted_fields.items():
        for candidate in candidates:
            candidate['measurement'] = normalize_spec_candidate(
                candidate, field=field, subject_id=machine_model_id, source=source)
    confidence = 0.25 + min(populated, 4) * 0.12

    return {
        "machine_model_id": machine_model_id,
        "source": source,
        "extracted_fields": extracted_fields,
        "candidate_record_count": sum(len(values) for values in extracted_fields.values()),
        "confidence": confidence_level(confidence),
        "storage_policy": "Extraction candidates are returned for review and should be stored as source records only after approval.",
    }
