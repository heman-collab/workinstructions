"""Test 5 scoped extraction; provenance is in FILE_MANIFEST.csv."""


from __future__ import annotations

def confidence_level(confidence: float) -> dict[str, object]:
    score = max(0.0, min(confidence, 1.0))
    percent = score * 100
    if percent >= 95:
        label = "Level 1 - Primary Data"
    elif percent >= 80:
        label = "Level 2 - Supplier Data"
    elif percent >= 70:
        label = "Level 3 - Trade Data"
    elif percent >= 50:
        label = "Level 4 - Industry Average"
    else:
        label = "Level 5 - Fallback Logic"
    return {"label": label, "score": round(score, 2), "percent": round(percent, 1)}
