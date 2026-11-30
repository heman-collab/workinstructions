"""User-authored draft facts, separate from qualified joint specifications."""
from typing import Literal
from pydantic import Field
from .assembly_contracts import VersionedRecord


class ReviewDeclarations(VersionedRecord):
    schema_version: Literal['review-declarations/1'] = 'review-declarations/1'
    source: str = Field(min_length=1)
    source_quote: str = Field(min_length=1)
    joining_method: Literal['welding']
    weld_type: Literal['fillet']
    nominal_size_inch: float = Field(gt=0)
    # A nominal size is not silently converted to an effective throat or
    # assigned to particular CAD edges. Those remain engineering decisions.
    size_basis: Literal['nominal_unspecified'] = 'nominal_unspecified'
    tooling: Literal[''] = ''
    support: Literal[''] = ''
    safety: Literal[''] = ''
    blank_fields_status: Literal['deferred_by_user'] = 'deferred_by_user'

    @property
    def nominal_size_mm(self):
        return self.nominal_size_inch * 25.4
