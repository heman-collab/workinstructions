"""Check explicit handling selections against the actual tooling owner output."""
def consume_tooling(request, result, current_request):
    from joining_tooling_requirements import tooling_handoff
    handoff=tooling_handoff(result,current_request,'Handling, tooling and fixture context')
    request.context.assert_extension_of(current_request.context)
    combinations={c.as_reference():c for c in current_request.combinations}
    jobs={j.as_reference():j for j in current_request.jobs}
    devices={d.as_reference():d for d in request.devices}
    for selection in request.selections:
        matches=[(job,candidate) for job in result.jobs for candidate in job.candidates
            if combinations[candidate.combination].tool.as_reference()==selection.tool
            and tuple(a.as_reference() for a in combinations[candidate.combination].adapters)==selection.adapters
            and set(request.task.load.occurrence_ids)<=set(jobs[job.job].occurrence_ids)]
        if not matches:
            raise ValueError('Handling selection differs from current tooling owner evidence')
        if selection.tool not in devices:
            raise ValueError('Handling selection lacks its actual device')
        if selection.status=='selected' and not any(job.reviewed_selection is not None
                and job.reviewed_selection.combination==candidate.combination and not job.selection_conflicts
                for job,candidate in matches):
            raise ValueError('Candidate tooling cannot become a reviewed handling selection')
    return handoff
