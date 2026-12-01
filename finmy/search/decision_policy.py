"""Decision-time admissibility and one model-proposed fallback. No extra LLM call."""
from . import research_path
from .research_direction import source_id, question_driven
from .structural_memory import links

REVIEW_FIELDS = {'priority_passages','fact_checks','passage_exclusions'}
LIMIT = 5


def enabled(state):
    opts=getattr(state.config,'research_direction',{})
    return opts.get('enabled',False) and opts.get('version')=='v2' and opts.get('decision_policy',True)


def v2(state):
    opts=getattr(state.config,'research_direction',{})
    return opts.get('enabled',False) and opts.get('version')=='v2'


def resolve_question(state,action):
    from .memory import fact_memory_id
    qid = action.pop('question_id',None)
    if qid is None:
        return action
    if not isinstance(qid,str):
        raise ValueError('question_id must be text')
    for c in state.data.get('fact_checks',[]):
        names={c['question'],*c.get('replaces',[])}
        if qid in {fact_memory_id(q) for q in names}:
            if action.get('question') and action['question'] not in names:
                raise ValueError('question_id and question disagree')
            action['question']=c['question'];return action
    raise ValueError('question_id must name a current or replaced fact memory ID')


def _check(state, name):
    from .memory import fact_memory_id
    if not isinstance(name, str):
        return None
    for c in state.data.get('fact_checks', []):
        names = [c['question'], *c.get('replaces', [])]
        if name in names or name in {fact_memory_id(q) for q in names}:
            return c
    return None


def _deferral(state, check):
    rows = state.data.get('question_deferrals', {})
    matches = [rows[q] for q in [check['question'], *check.get('replaces', [])] if q in rows]
    return max(matches, key=lambda row: row['call']) if matches else None


def record_deferrals(state, requested):
    """Optional planning decisions; never mutate the factual status or evidence."""
    if not question_driven(state) or requested is None:
        return
    if not isinstance(requested, dict):
        state.trace(dict(action='question_deferral_ignored', reason='Expected question/ID to reason mapping'))
        return
    saved = state.data.setdefault('question_deferrals', {})
    accepted, ignored = [], []
    for key, reason in requested.items():
        c = _check(state, key)
        if c is None or c['status'] == 'supported' or not isinstance(reason, str) or not reason.strip():
            ignored.append(str(key)[:180]); continue
        q = c['question']
        saved[q] = dict(reason=reason.strip()[:300], call=state.data['usage']['model'])
        accepted.append(q)
    state.trace(dict(action='question_deferrals', accepted=accepted, ignored=ignored))
    state.save()


def reopen_question(state, action):
    """A genuinely executed alternative is allowed to revisit a deferred gap."""
    if not question_driven(state):
        return
    c = _check(state, action.get('question'))
    if c is None or not _deferral(state, c):
        return
    saved = state.data['question_deferrals']
    for q in [c['question'], *c.get('replaces', [])]:
        saved.pop(q, None)
    state.trace(dict(action='question_reopened', question=c['question']))
    state.save()


def _question_activity(state, check):
    names = {check['question'], *check.get('replaces', [])}
    history = [a for _, a in research_path.attempts(state) if a.get('question') in names]
    last_gain = max((a['call'] for a in history if a.get('outcome') == 'gain'), default=-1)
    failures = {a['call'] for a in history if a['call'] > last_gain and a.get('outcome') == 'no_gain'}
    failures.update(a['call'] for row in state.data.get('research_path_rejections', {}).values()
                    for a in row.get('attempts', []) if a.get('question') in names and a['call'] > last_gain)
    return len(history), len(failures)


def _question_workspace(state, *, finalizing=False):
    from .memory import fact_memory_id
    data = state.data
    rid = data.get('active_research_direction')
    row = data.get('research_directions', {}).get(rid, {})
    attempts = research_path.attempts(state)
    last = attempts[-1][1] if attempts else {}
    intent = last.get('question') or (row.get('questions') or [None])[-1]
    active = _check(state, intent)
    active_q = active['question'] if active else None
    opened, deferred = [], []
    for c in data.get('fact_checks', []):
        if c['status'] == 'supported':
            continue
        n, failures = _question_activity(state, c)
        annotation = _deferral(state, c)
        ref = dict(question_id=fact_memory_id(c['question']), question=c['question'][:180],
                   status=c['status'], attempts=n, no_gain_attempts=failures)
        if annotation:
            deferred.append(dict(ref, reason=annotation['reason']))
        else:
            # An exhausted route is NOT an exhausted question. Demote the
            # stalled question in navigation only; allow a new admissible route.
            ref['needs_alternative'] = failures >= research_path.STALL
            opened.append(ref)
    opened.sort(key=lambda c: (c['needs_alternative'], c['attempts'],
                               c['question_id'] != (fact_memory_id(active_q) if active_q else None)))
    frontier = dict(open_questions=opened, deferred_questions=deferred,
                    deferred_count=len(deferred))
    if not finalizing:
        paths = research_path.workspace(state, limit=None)['paths']
        frontier['paths'] = [dict(path_id=p['path_id'], source_ids=p['source_ids'], query=p['query'],
            status=p['status'], consecutive_no_gain=p['consecutive_no_gain'],
            cumulative_rejections=p.get('cumulative_rejections', 0)) for p in paths
            if rid in p['direction_ids'] or p['status']=='exhausted']
        frontier['instruction'] = (
            'Choose the next action for its expected material contribution to the ORIGINAL task. '
            'question is a research intent; only explicit fact_checks create durable factual gaps. '
            'Keep durable questions source-independent unless the task genuinely requires a particular speaker/document. '
            'For an exhausted path, change the evidentiary route, not just the wording. '
            'If a question is low-value or has no promising route, optionally send defer_questions: '
            '{"exact existing question or Q-ID":"why further work is not worthwhile"} with the next action. '
            'Deferral does not assert absence or resolution. A genuinely new admissible action can reopen it. '
            'Consider other important gaps; finish with honest gaps when further material gain is unlikely. '
            'Directions are navigation metadata, not required action fields.')
    from . import research_gain
    linked = set(links(data, rid)['fact']) if rid else set()
    supported = [dict(question_id=fact_memory_id(c['question']), question=c['question'][:180], status=c['status'])
                 for c in data.get('fact_checks', []) if c['status'] == 'supported'
                 and fact_memory_id(c['question']) in linked]
    goal = dict(question=active_q, direction_id=rid, objective=row.get('label'))
    if intent and not active:
        goal['temporary_intent'] = intent[:180]
    if active:
        goal['question_status'] = active['status']
    if active and _deferral(state, active):
        goal['question_deferred'] = True
    return dict(goal=goal, progress=dict(substantive_gain=research_gain.summary(state),
        operational_progress=data.get('research_progress', {}), supported_questions=supported), frontier=frontier)


def _validate(state,a):
    if not isinstance(a,dict) or a.get('action') not in ('search','read_source'):
        raise ValueError('Research fallback must be a flat search/read_source action')
    a=resolve_question(state,dict(a));kind=a['action']
    common={'action','question','gap','direction_id','direction_label'} | REVIEW_FIELDS
    allowed=common | ({'query','provider_queries'} if kind=='search' else {'source','query','location','reading_mode','block','offset'})
    if set(a)-allowed:
        raise ValueError('Unknown research action fields: '+', '.join(sorted(set(a)-allowed)))
    for k in ('question','gap','direction_label'):
        if k in a and (not isinstance(a[k],str) or not a[k].strip()):
            raise ValueError(k+' must be nonempty text')
    if len(a.get('direction_label','')) > 240:
        raise ValueError('direction_label must be at most 240 characters')
    if 'direction_id' in a and (not isinstance(a['direction_id'],str) or a['direction_id'] not in state.data.get('research_directions',{})):
        raise ValueError('Unknown direction_id')
    if 'query' in a and (not isinstance(a['query'],str) or not a['query'].strip()):
        raise ValueError('query must be nonempty text')
    if kind=='search':
        if not a.get('query') or (state.data['usage']['search'] and not a.get('gap')):
            raise ValueError('Search requires query and follow-up gap')
        if state.data['usage']['search'] >= state.config.max_search_requests:
            raise ValueError('Search request budget exhausted')
        if 'provider_queries' in a and (not isinstance(a['provider_queries'],dict) or any(
                k not in state.config.providers or not isinstance(v,str) or not v.strip() for k,v in a['provider_queries'].items())):
            raise ValueError('Invalid provider_queries')
    else:
        from urllib.parse import urlsplit
        if not isinstance(a.get('source'),str) or not a['source'].strip():
            raise ValueError('Read requires a source ID or URL')
        sid=source_id(state,a)
        if sid not in state.data['sources'] and urlsplit(a['source']).scheme not in ('http','https'):
            raise ValueError('Unknown source ID')
        if sid not in state.data['read_sources'] and len(state.data['read_sources'])>=state.config.max_read_sources:
            raise ValueError('Source reading budget exhausted')
        loc=a.get('location',{})
        if not isinstance(loc,dict):raise ValueError('Invalid cursor')
        loc=dict(loc)
        for k in ('block','offset'):
            if k in a:
                if k in loc and loc[k]!=a[k]:raise ValueError('Conflicting cursor')
                loc[k]=a.pop(k)
        if set(loc)-{'block','offset'} or any(type(v) is not int or v<0 for v in loc.values()):
            raise ValueError('Invalid cursor')
        if loc:
            if a.get('query'):raise ValueError('Choose query OR cursor')
            a['location']=loc
        mode=a.get('reading_mode','auto')
        if mode not in ('auto','focused','full','section') or (mode=='full' and a.get('query')) or (mode=='section' and not a.get('query')):
            raise ValueError('Invalid reading mode/query combination')
        if 'reading_mode' in a and not state.config.adaptive_reading.get('enabled',False):
            raise ValueError('Adaptive reading is disabled')
    return a


def choose(state,action):
    """Return (selected action, feedback). No acquisition or evidence mutation."""
    primary=dict(action);fallback=primary.pop('fallback_action',None)
    rejected=[]
    options=[('primary',primary)]
    if fallback is not None:
        options.append(('fallback',fallback))
    for which,candidate in options:
        try:
            if which=='fallback' and (not isinstance(candidate,dict) or set(candidate)&(REVIEW_FIELDS|{'fallback_action'})):
                raise ValueError('Fallback cannot contain evidence decisions or another fallback')
            chosen=_validate(state,candidate)
        except ValueError as exc:
            rejected.append(dict(candidate=which,reason=str(exc)));continue
        blocked=research_path.guard(state,chosen)
        if blocked:
            from .research_gain import enabled as gain_enabled
            if gain_enabled(state):
                blocked = research_path.record_rejection(state,chosen,blocked)
            rejected.append(dict(candidate=which,**blocked));continue
        if which=='fallback':
            chosen.update({k:primary[k] for k in REVIEW_FIELDS if k in primary})
        if rejected:
            state.trace(dict(action='research_action_selected',selected=which,rejected=rejected))
        return chosen,None
    count=state.data.get('research_policy_rejections',0)+1
    state.data['research_policy_rejections']=count
    feedback=dict(kind='research_actions_rejected',operation_deferred=True,rejected=rejected,
        consecutive_rejections=count,hint='Do not resubmit the exhausted path. Choose a new admissible action, '
        'or supply a valid alternative in fallback_action. Unresolved questions remain open.')
    if question_driven(state):
        feedback['hint'] = ('Return to the factual gap, not the document-specific query. Choose an independent '
            'evidentiary route or another worthwhile gap; defer an existing low-yield question if appropriate. '
            'A repeated path rejection is not a new lead. Do not invent a fallback or a new fact check.')
    state.trace(dict(action='research_actions_rejected',**{k:v for k,v in feedback.items() if k!='kind'}))
    state.save()
    return None,feedback


def stop(state):
    return enabled(state) and state.data.get('research_policy_rejections',0)>=LIMIT


def view(state):
    from .memory import fact_memory_id
    data=state.data
    checks={fact_memory_id(c['question']):c for c in data.get('fact_checks',[])}
    active=data.get('active_research_direction')
    rows=[]
    directions=data.get('research_directions',{})
    paths=research_path.workspace(state,limit=10)
    for rid in sorted(directions,key=lambda k:(k!=active,len(directions[k]['attempts']),k))[:8]:
        r=directions[rid];associated=links(data,rid)
        # Questions remain independent, including planned vs completed and
        # speaker-specific requirements. No automatic fact merge or verification.
        qs=[dict(question_id=i,question=checks[i]['question'][:160],status=checks[i]['status'],
                 detail=checks[i].get('detail','')[:130]) for i in associated['fact'] if i in checks]
        qs.sort(key=lambda q:q['status']=='supported')
        rows.append(dict(direction_id=rid,objective=r['label'],attempts=len(r['attempts']),
            questions=qs[:4],question_count=len(qs),evidence_ids=associated['evidence'][:4],
            recent_intent=(r.get('questions') or [''])[-1][:140],
            paths=[p['path_id'] for p in paths['paths'] if rid in p['direction_ids']]))
    # Offer grounded alternatives from existing candidate metadata and unresolved
    # checks, not benchmark questions or program-invented web queries.
    from .research_path import focus
    attempted={a.get('source_id') for _,a in research_path.attempts(state)}
    available=[]
    open_checks=[(i,c) for i,c in checks.items() if c['status']!='supported']
    open_checks.sort(key=lambda x:(x[0] in links(data,active)['fact'],x[0]))
    for qid,c in open_checks[:6]:
        q=focus(c['question'])
        candidates=[]
        for sid,entry in data['sources'].items():
            if sid in attempted or entry.get('status')=='fetch_failed':
                continue
            clues=' '.join([entry.get('title') or '', *[str(d.get(k) or '') for d in entry.get('discoveries',[])[-2:] for k in ('snippet','summary','query')]])
            overlap=len(q & focus(clues))
            if overlap>=min(2,len(q)) and overlap:
                candidates.append((overlap,sid))
        available.append(dict(question_id=qid,question=c['question'][:160],
            untried_source_ids=[sid for _,sid in sorted(candidates,key=lambda x:(-x[0],x[1]))[:2]],
            note='Candidate leads only; verify relevance and evidence independently.'))
    return dict(active=active,directions=rows,total_directions=len(directions),**paths,
        alternative_questions=available,
        consecutive_rejections=data.get('research_policy_rejections',0),
        instruction=('Keep objective separate from each atomic question and source path. Reuse direction_id; '
            'question_id identifies an existing fact check (or provide question text). A supported transaction fact '
            'does not answer a speaker-specific explanation. Exhausted paths apply across direction IDs; '
            'continue via a new source, unread position or materially new matching query. '
            'Do not repeatedly rephrase an exhausted path. Review originals normally; recall direction for complete attempt history.'
            + (' Give one optional flat fallback_action (search/read_source with its own fields, no evidence decisions) '
               'alongside the ordinary top-level action. Only one action executes.' if enabled(state) else '')))


def workspace_view(state, *, finalizing=False):
    """Three-part working view; the complete state remains in the registries."""
    if question_driven(state):
        return _question_workspace(state, finalizing=finalizing)
    from . import research_gain
    from .memory import fact_memory_id
    data = state.data
    rid = data.get('active_research_direction')
    directions = data.get('research_directions',{})
    row = directions.get(rid,{})
    linked = set(links(data,rid)['fact']) if rid else set()
    checks = data.get('fact_checks',[])
    ordered = sorted(checks,key=lambda c:(fact_memory_id(c['question']) not in linked,
                                          c['status']=='supported'))
    # Compact references are navigation hints, not another fact database.
    def ref(c):
        return dict(question_id=fact_memory_id(c['question']), question=c['question'][:180],status=c['status'])
    opened = [ref(c) for c in ordered if c['status']!='supported']
    supported = [ref(c) for c in ordered if c['status']=='supported' and fact_memory_id(c['question']) in linked]
    gain = research_gain.summary(state)
    progress = dict(substantive_gain=gain, operational_progress=data.get('research_progress',{}),
                    supported_questions=supported)
    frontier = dict(open_questions=opened)
    if not finalizing:
        paths = research_path.workspace(state,limit=None)['paths']
        frontier['paths'] = [dict(path_id=p['path_id'],source_ids=p['source_ids'],query=p['query'],
             status=p['status'],consecutive_no_gain=p['consecutive_no_gain'],
             cumulative_rejections=p.get('cumulative_rejections',0)) for p in paths
             if rid in p['direction_ids'] or p['status']=='exhausted']
        frontier['other_directions'] = [dict(direction_id=k,objective=v['label'])
                                      for k,v in directions.items() if k!=rid]
    return dict(goal=dict(direction_id=rid,objective=row.get('label'),
                          question=(row.get('questions') or [None])[-1]),
                progress=progress,frontier=frontier)
