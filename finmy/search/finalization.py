"""Compact finish defaults and a deterministic, mark-only recovery path."""
import json
from .research_gain import covered, enabled, pending_gap, close_pending
from .research_direction import loc


def prepare_finish(state, action):
    """Inherit reviewed source choices; leave the normal finish gate intact."""
    from .review import check_gaps
    if not enabled(state) or action.get('action') != 'finish':
        return action
    if 'source_ids' not in action and 'selections' not in action:
        action['source_ids'] = list(dict.fromkeys(m['source_id'] for m in state.data.get('priority_passages',[])
            if state.data['sources'].get(m['source_id'],{}).get('version') == m['version']))
    if isinstance(action.get('gaps', []), list) and all(isinstance(g,str) for g in action.get('gaps', [])):
        action['gaps'] = check_gaps(state.data.get('fact_checks',[]), action.get('gaps',[]) + pending_gap(state))
    # A deterministic stop is not a model-certified coverage judgment.
    if state.data.get('finalization_trigger') in ('substantive_stall','research_path_stall','no_reading_progress'):
        if action.get('reason') == 'supported':
            action['reason'] = 'low_gain'
    return action


def merge_ranges(marks):
    """Union touching/overlapping kept originals; never join unmarked gaps."""
    rows = []
    for m in sorted(marks,key=loc):
        row = {k:m[k] for k in ('source_id','version','block','start','end')}
        if rows and loc(rows[-1])[:3] == loc(row)[:3] and row['start'] <= rows[-1]['end']:
            rows[-1]['end'] = max(rows[-1]['end'],row['end'])
        else:
            rows.append(row)
    return rows


def validated_marks(state):
    from .evidence import validate_passage
    from .inspection import presented_ranges
    accepted, omitted = [], []
    for raw in state.data.get('priority_passages',[]):
        try:
            mark = validate_passage(state, raw)
            ref = loc(mark)
            shown = [loc(dict(r,source_id=ref[0])) for r in presented_ranges(state,ref[0],ref[1])]
            if not covered(ref, shown):
                raise ValueError('Kept original was not fully presented')
            accepted.append(mark)
        except (ValueError,KeyError,TypeError,IndexError,OSError) as exc:
            omitted.append(dict(mark=raw,reason=str(exc)[:240]))
    return accepted, omitted


def emergency_handoff(state, reason):
    """Reuse the existing exact-span assembler, without a model or network.

    Only current, validated, actually shown kept originals are candidates. A
    passage exclusion describes the *unkept remainder*, not withdrawal of a
    committed mark. Never promote cached but unmarked text to evidence.
    """
    from .handoff import assemble
    from .review import delivered_checks, check_gaps
    from .inspection import pending_passages
    from .state import write_json
    if state.data.get('status') in ('finished','insufficient') and (state.run_dir/'builder_input.json').exists():
        return state.data
    if (state.root/'pause_requested').exists() or state.data.get('stop_reason') in ('user_pause','checkpoint','model_idle_timeout','configuration_error'):
        raise ValueError('Do not automatically finalize a paused or configuration-failed run')
    marks, omitted = validated_marks(state)
    # A mark that cannot be resolved can indicate corrupted originals; fail closed
    # on integrity errors rather than silently certify an incomplete archive.
    if any('integrity mismatch' in r['reason'].lower() for r in omitted):
        raise ValueError('Original integrity mismatch; repair the archive before recovery')
    gaps = list(state.data.get('proposed_gap_notes') or [])
    gaps.append('Emergency handoff: '+reason+'; research completeness was not certified.')
    gaps.extend(pending_gap(state))
    for r in pending_passages(state):
        gaps.append(f"Shown but undecided: {r['source_id']} version={r['version']} block={r['block']} chars={r['start']}:{r['end']}.")
    gaps = check_gaps(state.data.get('fact_checks',[]), gaps)
    payload = assemble(state,merge_ranges(marks),gaps=gaps,reason='low_gain')
    selection = json.loads((state.run_dir/'selection.json').read_text(encoding='utf-8'))
    groups = {}
    for r in selection['selected']:
        row = groups.setdefault(r['source_id'],dict(source_id=r['source_id'],version=r['version'],ranges=[]))
        row['ranges'].append({k:r[k] for k in ('block','start','end')})
    checks, issues = delivered_checks(state.data.get('fact_checks',[]), list(groups.values()), state=state)
    selection.update(handoff_mode='emergency',research_complete=False,handoff_reason=reason,
                     review_required=True,priority_passages=marks,priority_omissions=omitted,
                     fact_checks=checks,delivery_issues=issues,gaps=check_gaps(checks,gaps))
    from .redundant_sources import snapshot, source_records
    provenance = snapshot(state)
    if provenance:
        selection['additional_sources'] = source_records(state, provenance, list(groups.values()))
    if selection.get('omitted'):
        selection['gaps'].append('Some kept original ranges exceeded the existing material budget; see omitted.')
    if omitted:
        selection['gaps'].append('Some marked originals failed validation; see priority_omissions.')
    from .scope import annotate
    annotate(state, selection, payload)
    revision = state.run_dir/'handoffs'/state.data['handoff_revision']
    for folder in (state.run_dir,revision):
        write_json(folder/'selection.json',selection)
    # Keep original research fact ledger; delivered checks describe this handoff.
    sufficient = bool(payload['samples'] and selection.get('reason') != 'insufficient')
    state.data.update(status='finished' if sufficient else 'insufficient',
                      stop_reason='low_gain' if sufficient else 'insufficient',
                      termination_trigger=state.data.get('finalization_trigger') or reason,
                      handoff_mode='emergency',research_complete=False,handoff_reason=reason,
                      feedback=dict(kind='emergency_handoff',sample_count=len(payload['samples']),
                                    handoff=str(state.run_dir/'builder_input.json')))
    close_pending(state)
    state.trace(dict(action='emergency_handoff',reason=reason,sample_count=len(payload['samples']),
                     selected_ranges=len(selection['selected']),omitted_marks=len(omitted)))
    state.save()
    write_json(state.run_dir/'checkpoint.json',dict(status=state.data['status'],stop_reason=state.data['stop_reason'],
        termination_trigger=state.data['termination_trigger'],finalization_trigger=state.data.get('finalization_trigger'),
        usage=state.data['usage'],read_sources=state.data['read_sources'],feedback=state.data['feedback'],
        handoff_created=True,review_required=True,handoff_mode='emergency',research_complete=False))
    return state.data


def finish_guidance(task):
    fields = 'action=finish, reason and gaps (operational limits only)'
    if task.get('catalog', {}).get('kind') == 'person_event':
        fields += ', plus person_evidence with status, detail and exact personal fact_checks questions'
    return (f'Return {fields}. Complete required evidence reviews and update unresolved facts in fact_checks. '
            'Omit source_ids to inherit previously kept sources. Send only changed checks and marks.')


def add_finish_contract(state, schema):
    """Constrain model proposals without invalidating legacy actions on resume."""
    if not enabled(state) or state.data['task'].get('catalog', {}).get('kind') != 'person_event':
        return
    person = {
        'type': 'object', 'required': ['status', 'detail', 'questions'], 'additionalProperties': False,
        'properties': {
            'status': {'enum': ['supported', 'limited', 'unattempted']},
            'detail': {'type': 'string', 'minLength': 1},
            'questions': {'type': 'array', 'items': {'type': 'string', 'minLength': 1}},
        },
        'if': {'properties': {'status': {'const': 'supported'}}},
        'then': {'properties': {'questions': {'minItems': 1}}},
    }
    schema['if'] = {'properties': {'action': {'const': 'finish'}}}
    schema['then'] = {'required': ['reason', 'gaps', 'person_evidence'], 'properties': {
        'reason': {'enum': ['supported', 'low_gain', 'insufficient']},
        'gaps': {'type': 'array', 'items': {'type': 'string'}},
        'person_evidence': person,
    }}
