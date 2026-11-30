"""Neutral validation and fingerprint primitives for work-instruction records."""
from __future__ import annotations

import hashlib
import json
import math
import unicodedata
from typing import Annotated, Any, Iterable, TypeVar

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

SCHEMA_VERSION = "work-instruction-contracts/1"
FINGERPRINT_VERSION = "wi-canonical-json/1"
Text = Annotated[str, StringConstraints(strict=True, min_length=1, pattern=r"\S")]
def _identifier(value: str) -> str:
    if not value or value != value.strip() or any(unicodedata.category(c) in {"Cc", "Cs"} for c in value):
        raise ValueError("Identifiers must be nonblank, unpadded strings without control characters")
    return value


Identifier = Annotated[str, StringConstraints(strict=True, min_length=1), AfterValidator(_identifier)]
Sha256 = Annotated[str, StringConstraints(strict=True, pattern=r"^[0-9a-f]{64}$")]
FiniteNumber = Annotated[float, Field(strict=True, allow_inf_nan=False)]
PositiveInteger = Annotated[int, Field(strict=True, gt=0)]
NonnegativeInteger = Annotated[int, Field(strict=True, ge=0)]
T = TypeVar("T", bound="ContractModel")


def _canonical(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("Non-finite numbers cannot be fingerprinted")
        return 0.0 if value == 0.0 else value
    if isinstance(value, (tuple, list)):
        return [_canonical(item) for item in value]
    if isinstance(value, dict) and all(isinstance(key, str) for key in value):
        return {key: _canonical(item) for key, item in value.items()}
    raise TypeError(f"Unsupported canonical JSON value: {type(value).__name__}")


def canonical_json_bytes(value: Any) -> bytes:
    """Sorted string keys, ordered arrays, UTF-8, no whitespace or NaN/Infinity.

    Finite floats use Python's shortest round-trip JSON representation; -0.0 is
    normalized to 0.0. Integer and floating-point types remain distinct. Strings
    retain their exact Unicode content. A change to these rules needs a new
    fingerprint version. This is a record encoding, not a source-file hash.
    """
    return json.dumps(_canonical(value), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def unique(values: Iterable[str], label: str) -> set[str]:
    items = tuple(values)
    if len(items) != len(set(items)):
        raise ValueError(f"Duplicate {label}")
    return set(items)


class ContractModel(BaseModel):
    """Immutable typed records; tuples prevent mutable nested collection state.

    Inbound data must use model_validate/model_validate_json. As with Pydantic,
    model_construct and unchecked model_copy updates are trusted internal APIs.
    Use validated_replace for changes that must retain validation guarantees.
    """
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True,
                              allow_inf_nan=False, revalidate_instances="always")

    def fingerprint(self) -> str:
        document = {"encoding": FINGERPRINT_VERSION,
                    "contract_type": type(self).__name__,
                    "schema_version": SCHEMA_VERSION,
                    "record": self.model_dump(mode="json")}
        return hashlib.sha256(canonical_json_bytes(document)).hexdigest()

    def validated_replace(self: T, **updates: Any) -> T:
        return type(self).model_validate({**self.model_dump(mode="python"), **updates})
