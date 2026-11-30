"""Explicit source-to-action mappings routed to the common prerequisite owner."""
from .assembly_contracts import RecordReference, VersionedRecord
from .assembly_precedence import ConstraintRule
from .contract_core import ContractModel, Text, unique
from .validation_source_bridge import OriginalSource, assert_context


class RuleMapping(ContractModel):
    source: RecordReference
    catalogue: RecordReference
    subject: Text
    rules: tuple[ConstraintRule,...]
    no_ordering_basis: Text | None = None
    duration_source: RecordReference | None = None


def subjects(source,plan):
    result=source.load()
    if source.owner=='cad_osha':
        return [(c.requirement.requirement_id,c.control.source,c.requirement,
                 tuple(a.as_reference() for a in plan.catalogue.actions if a.record_id==c.requirement.due_action_id))
                for c in result.controls]
    if source.owner=='wi_reviewed_joining':
        if result.validation.as_reference()!=plan.joining_validation:
            raise ValueError('Joining prerequisite source differs from current plan')
        return [(s.original.record_id,s.original.as_reference(),None,
                 tuple(a.as_reference() for a in plan.catalogue.actions if s.original.joint_id in a.joint_ids))
                for s in result.validation.specifications]
    if source.owner=='wi_search_bridge':
        if any(a.action not in {v.as_reference() for v in plan.catalogue.actions} for a in result.snapshot.attempts):
            raise ValueError('Search feedback targets a stale catalogue')
        return [(a.record_id,a.as_reference(),None,(a.action,)) for a in result.snapshot.attempts if a.status!='accepted']
    raise ValueError('Unsupported prerequisite source')


def translate(plan,sources,mappings=()):
    mappings=tuple(RuleMapping.model_validate(m) for m in mappings)
    unique(((m.source,m.subject) for m in mappings),'prerequisite source mappings')
    supplied={(m.source,m.subject):m for m in mappings};seen=set();rules=[];evidence=[]
    for source in sources:
        source=OriginalSource.model_validate(source)
        assert_context(source,plan.catalogue.context)
        evidence.append(source.reference)
        for identity,subject,requirement,affected in subjects(source,plan):
            evidence.append(subject);key=(source.reference,identity);mapping=supplied.get(key)
            if mapping:
                seen.add(key)
                if mapping.catalogue!=plan.catalogue.as_reference():raise ValueError('Stale prerequisite action mapping')
                if not mapping.rules:
                    if not mapping.no_ordering_basis:raise ValueError('Empty rules need an explicit no-ordering declaration')
                    if requirement and requirement.applicability!='not_applicable':
                        raise ValueError('Applicable safety controls cannot be removed as nonrequirements')
                for rule in mapping.rules:
                    if rule.elapsed_seconds is not None:
                        from .planning_feedback_bridge import records
                        from .assembly_measurements import MeasurementObservation, QuantityTarget, ConversionRequest, convert_measurement
                        observation=next((v for v in records(source.load()) if isinstance(v,MeasurementObservation)
                                          and v.as_reference()==mapping.duration_source),None)
                        if observation is None:raise ValueError('Elapsed prerequisite requires an original duration observation')
                        converted=convert_measurement(ConversionRequest(record_id='prerequisite-duration:'+rule.record_id,revision=rule.revision,
                            observation=observation,target=QuantityTarget(quantity_kind='duration',unit='s')))
                        if converted.quantity is None or converted.quantity.normalized.value!=rule.elapsed_seconds:
                            raise ValueError('Elapsed prerequisite differs from original duration')
                    if not {source.reference,subject}<=set(rule.evidence):
                        raise ValueError('Rule omits original source/subject evidence')
                    if requirement:
                        if rule.phase!=requirement.required_for or rule.kind!='mandatory':
                            raise ValueError('Safety requirement phase/mandatory status changed')
                        if requirement.applicability=='insufficient_information' and rule.status!='unresolved':
                            raise ValueError('Unresolved safety applicability cannot become active')
                        if requirement.applicability!='not_applicable' and rule.status=='inactive':
                            raise ValueError('Applicable safety control cannot be deactivated')
                        if affected and (rule.due_action or rule.after) not in affected:
                            raise ValueError('Safety requirement due action changed')
                    rules.append(rule)
                    # Other references must already be bound to the catalogue or source.
                    from .planning_feedback_bridge import records
                    available={v.as_reference() for v in records(source.load()) if isinstance(v,VersionedRecord)}
                    available.update(v for v in records(source.load()) if isinstance(v,RecordReference))
                    available.update(plan.catalogue.context.dependencies);available.add(source.reference)
                    if not set(rule.evidence)<=available:raise ValueError('Rule cites evidence absent from original source')
                    evidence.extend(rule.evidence)
            else:
                inactive=requirement is not None and requirement.applicability=='not_applicable'
                if inactive:continue
                rules.append(ConstraintRule(record_id=source.reference.record_id+':unmapped:'+identity,
                    revision=source.reference.record_sha256,before=None,after=affected[0] if len(affected)==1 else None,
                    status='inactive' if inactive else 'unresolved',phase=requirement.required_for if requirement else 'unresolved',
                    scope_mode='affected_actions' if affected else 'global',affected_actions=affected,
                    evidence=(source.reference,subject),reason='Source requirement needs explicit canonical ordering/condition mapping: '+identity))
    if set(supplied)-seen:raise ValueError('Unknown/stale prerequisite source subject')
    return tuple(rules),tuple(dict.fromkeys(evidence))
