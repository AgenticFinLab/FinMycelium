"""Task-local semantic access; SearchState remains the authoritative memory.

Cache is derived, content-addressed, and isolated by model/preprocessing ID.
Ark is an optional network encoder. Vector matches supply review candidates.
"""
import hashlib
from copy import deepcopy
from importlib.util import find_spec
import json
import os
from pathlib import Path
import time
from .vector_store.base import VectorRecord
from .retrievers.base import RetrievalRecord
from .errors import SearchConfigurationError, EmbeddingUnavailable
from .embedding import ARK_MODEL, ARK_DIMENSIONS

DEFAULT = dict(enabled=False, provider='local_qwen', model=ARK_MODEL, dimensions=ARK_DIMENSIONS,
               model_path='models/Qwen3-Embedding-8B', device='cuda',
               dtype='float16', batch_size=4, max_length=2048, memory=True,
               novelty=True, directions=True, comparison_threshold=.78,
               on_error='lexical')
MEMORY_INSTRUCTION = 'Retrieve relevant previously acquired research memories for this financial event question. Preserve actor, date, quantities, modality and source attribution.'
NOVELTY_INSTRUCTION = 'Retrieve previously learned propositions that may overlap this financial-event evidence or claim. Include related facts with different dates, amounts, actors, plans or actual outcomes for comparison, not merging.'
DIRECTION_INSTRUCTION = 'Retrieve research objectives about the same phase, transaction, person or process of the event; distinguish separate transactions and time periods.'
FIELDS = ('source_id','version','block','start','end')


def validate_options(opts):
    if not isinstance(opts,dict) or set(opts)-set(DEFAULT)-{'timeout'}:
        raise ValueError('Invalid research_direction.embedding options')
    if 'timeout' in opts and (type(opts['timeout']) is not int or opts['timeout'] <= 0):
        raise ValueError('embedding.timeout must be a positive integer')
    if opts.get('provider', DEFAULT['provider']) not in ('local_qwen', 'ark'):
        raise ValueError('embedding.provider must be local_qwen or ark')
    if 'model' in opts and opts['model'] != ARK_MODEL:
        raise ValueError('Supported Ark embedding model: ' + ARK_MODEL)
    if 'dimensions' in opts and (type(opts['dimensions']) is not int or opts['dimensions'] not in (1024, 2048)):
        raise ValueError('Ark embedding dimensions must be 1024 or 2048')
    for k in ('enabled','memory','novelty','directions'):
        if k in opts and type(opts[k]) is not bool: raise ValueError('embedding.'+k+' must be boolean')
    for k in ('model_path','device'):
        if k in opts and (not isinstance(opts[k],str) or not opts[k].strip()): raise ValueError('embedding.'+k+' must be text')
    if opts.get('dtype',DEFAULT['dtype']) not in ('float16','bfloat16','float32'):
        raise ValueError('Invalid embedding dtype')
    if opts.get('on_error',DEFAULT['on_error']) not in ('raise','lexical'):
        raise ValueError('embedding.on_error must be raise or lexical')
    for k,maximum in [('batch_size',64),('max_length',32768)]:
        if k in opts and (type(opts[k]) is not int or not 1<=opts[k]<=maximum): raise ValueError('Invalid embedding.'+k)
    t=opts.get('comparison_threshold',DEFAULT['comparison_threshold'])
    if type(t) not in (int,float) or not 0<t<=1: raise ValueError('Invalid comparison_threshold')


def options(state):
    return {**DEFAULT, **getattr(state.config,'research_direction',{}).get('embedding',{})}


def _embedding_requested(direction):
    return (direction.get('enabled') and direction.get('version') == 'v2'
            and direction.get('embedding', {}).get('enabled', False))


def enabled(state, feature=None):
    rd=getattr(state.config,'research_direction',{})
    o=options(state)
    return bool(_embedding_requested(rd) and
                (feature is None or o[feature]) and not getattr(state,'_semantic_disabled',False))


def strict_embedding_issue(direction, *, check_device=False, env_file=None):
    """Check prerequisites locally, including an optional workbench .env file."""
    embedding = {**DEFAULT, **direction.get('embedding', {})}
    if not _embedding_requested(direction) or embedding['on_error'] != 'raise':
        return None
    if embedding['provider'] == 'ark':
        key = os.environ.get('ARK_API_KEY')
        if key is None and env_file and Path(env_file).is_file():
            from dotenv import dotenv_values
            key = dotenv_values(env_file).get('ARK_API_KEY')
        if not (key or '').strip():
            return '严格语义检索暂不可启动，请配置 ARK_API_KEY 后调用方舟向量模型。'
        return None
    folder = Path(embedding['model_path']).expanduser()
    issues = []
    if not (folder / 'config.json').is_file() or not any(
        p.is_file() for pattern in ('*.safetensors', 'pytorch_model*.bin') for p in folder.rglob(pattern)
    ):
        issues.append(f'模型目录 {folder} 缺少配置或权重')
    packages = ('torch', 'transformers', 'sentence_transformers', 'numpy')
    missing = [name.replace('_', '-') for name in packages if find_spec(name) is None]
    if missing:
        issues.append('缺少依赖 ' + '、'.join(missing))
    if check_device and not issues and embedding['device'].startswith('cuda'):
        try:
            import torch
            device = torch.device(embedding['device'])
            available = torch.cuda.is_available() and (device.index is None or device.index < torch.cuda.device_count())
        except (ImportError, OSError, RuntimeError, ValueError):
            available = False
        if not available:
            issues.append(f"设备 {embedding['device']} 不可用")
    if issues:
        return '严格语义检索暂不可启动，' + '，'.join(issues) + '。可先保存任务。'
    return None


class SemanticSession:
    def __init__(self, provider, cache, index_factory=None):
        if (provider.model_id,provider.dimension)!=(cache.model_id,cache.dimension):
            raise ValueError('Provider/cache identity mismatch')
        self.provider,self.cache=provider,cache
        if index_factory is None:
            from .vector_store.numpy_store import NumPyVectorStore
            index_factory=NumPyVectorStore
        self.index_factory=index_factory
        self.hits=self.misses=0

    def _key(self, text, instruction):
        return hashlib.sha256(json.dumps([self.provider.model_id,instruction,text],ensure_ascii=False).encode()).hexdigest()

    def vectors(self, texts, *, instruction=None):
        texts=list(texts)
        keys=[self._key(t,instruction) for t in texts]
        known={k:self.cache.get(k) for k in dict.fromkeys(keys)}
        missing={k:t for k,t in zip(keys,texts) if known[k] is None}
        self.hits+=sum(known[k] is not None for k in keys); self.misses+=len(missing)
        if missing:
            keys_to_encode = list(missing)
            size = getattr(self.provider, 'request_batch_size', len(missing))
            try:
                for start in range(0, len(keys_to_encode), size):
                    batch = keys_to_encode[start:start + size]
                    inputs = [missing[k] for k in batch]
                    values = (self.provider.embed_documents(inputs) if instruction is None else
                              self.provider.embed_queries(inputs, instruction=instruction))
                    if len(values) != len(batch):
                        raise ValueError('Embedding output count mismatch')
                    self.cache.upsert([VectorRecord(k, v) for k, v in zip(batch, values)])
                    known.update({k: self.cache.get(k) for k in batch})
            finally:
                # A later request can fail after earlier vectors have been paid for.
                self.cache.persist()
        return [known[k] for k in keys]

    def rank_many(self, records, queries, *, instruction=None, top_k=8):
        records=list(records); queries=list(queries)
        if not records: return [[] for _ in queries]
        # The active index only contains CURRENT records; old cached vectors
        # can be reused but cannot cause a stale or deleted record to surface.
        vectors=self.vectors([r.text for r in records])
        index=self.index_factory(self.provider.model_id,self.provider.dimension)
        index.upsert([VectorRecord(r.id,v,r.metadata) for r,v in zip(records,vectors)])
        qvecs=self.vectors(queries,instruction=instruction or MEMORY_INSTRUCTION)
        return [index.search(v,top_k) for v in qvecs]


def session(state):
    if not hasattr(state,'_semantic_session'):
        from .vector_store.numpy_store import NumPyVectorStore
        o=options(state)
        if o['provider'] == 'ark':
            if not state.config.allow_network:
                raise SearchConfigurationError('Enable external calls for this task before using Ark embedding.')
            from .embedding.ark import ArkEmbedding
            timeout = state.config.timeout
            if state.data.get('timeout_policy') == 'separate_v1':
                timeout = o.get('timeout', timeout)
            provider = ArkEmbedding(dimensions=o['dimensions'], timeout=timeout, trace=state.trace)
            settings = dict(provider='ark', model=ARK_MODEL)
        else:
            from .embedding.local import LocalQwenEmbedding
            settings = {k:o[k] for k in ('device','dtype','batch_size','max_length')}
            provider = LocalQwenEmbedding(model_path=o['model_path'], **settings)
        path=state.run_dir/'semantic_memory'/ (provider.model_id.split(':')[-1]+'.npz')
        state._semantic_session=SemanticSession(provider,NumPyVectorStore(provider.model_id,provider.dimension,path))
        state.trace(dict(action='embedding_session',model_id=provider.model_id,dimension=provider.dimension,**settings))
    return state._semantic_session


def handle_error(state, exc):
    # Explicit degradation: never silently label a lexical run as dense.
    strict = options(state)['on_error'] == 'raise'
    state.data['semantic_memory_status']={'mode':'failed' if strict else 'lexical_fallback','error':type(exc).__name__,
                                          'detail':str(exc)[:300]}
    state.trace(dict(action='embedding_failed',**state.data['semantic_memory_status']))
    state.save()
    if strict:
        if isinstance(exc, (SearchConfigurationError, EmbeddingUnavailable)):
            raise exc
        raise RuntimeError('Semantic memory failed: '+str(exc)) from exc
    state._semantic_disabled=True


def measured(state, purpose, operation):
    started=time.monotonic()
    try:
        s=session(state); before=(s.hits,s.misses)
        result=operation(s)
        state.data['semantic_memory_status']={'mode':'dense','model_id':s.provider.model_id}
        state.trace(dict(action='embedding_retrieval',purpose=purpose,duration_seconds=round(time.monotonic()-started,3),
                         cache_hits=s.hits-before[0],encoded=s.misses-before[1]))
        return result
    except Exception as exc:
        handle_error(state,exc)
        return None


def gain_records(state, current=()):
    rows={}
    for entry in state.data.get('substantive_progress',{}).get('history',[]):
        for i,claim in enumerate(entry.get('accepted',[])):
            rows[f'G-{entry["call"]:06d}-{i+1:03d}']=claim
    for i,claim in enumerate(current):
        rows[f'G-{state.data["usage"]["model"]:06d}-{i+1:03d}']=claim
    return rows


def _rank_gains(state, texts, current=()):
    rows=gain_records(state,current)
    records=[RetrievalRecord(k,v['detail']) for k,v in rows.items() if v.get('detail')]
    if not records or not texts: return [[] for _ in texts]
    hits=measured(state,'novelty',lambda s:s.rank_many(records,texts,instruction=NOVELTY_INSTRUCTION,top_k=3))
    if hits is None: return [[] for _ in texts]
    return [[dict(gain_id=h.id,score=round(h.score,5),kind=rows[h.id]['kind'],detail=rows[h.id]['detail'],
                   evidence={k:rows[h.id][k] for k in FIELDS}) for h in group] for group in hits]


def exact_detail(state, detail, current=()):
    # Exact normalized statement != arbitrary semantic similarity. Preserve
    # digits, negation and punctuation; don't merge facts via this check.
    def norm(t): return ' '.join(t.casefold().split())
    return any(norm(r['detail'])==norm(detail) for r in gain_records(state,current).values())


def comparison_needed(state, detail, current=()):
    if not enabled(state,'novelty'): return []
    hits=_rank_gains(state,[detail],current)[0]
    # Threshold selects review candidates, NOT equivalent facts.
    threshold = options(state)['comparison_threshold']
    selected = [h for h in hits if h['score'] >= threshold][:2]
    # Keep pre-threshold rankings for calibration, not in the model context.
    # A lexical fallback or an empty historical index is not a negative match.
    state.trace(dict(action='semantic_novelty', model_call=state.data['usage']['model'],
        claim=detail, threshold=threshold, matches=hits,
        comparison_triggered=bool(selected), comparison_ids=[h['gain_id'] for h in selected],
        mode='dense' if enabled(state,'novelty') else 'lexical_fallback',
        prior_count=len(gain_records(state,current))))
    return selected


def comparisons_valid(item, matches):
    supplied=item.get('comparison',{})
    # A concise material delta for each requested prior proposition. A model
    # can still misjudge it; the program does not pretend to prove entailment.
    return (isinstance(supplied,dict) and all(isinstance(supplied.get(h['gain_id']),str) and
             bool(supplied[h['gain_id']].strip()) for h in matches))


def _review_view(state, pending):
    guidance=('Complete EVERY offered pending review in this same response using '
              'semantic_reviews: [{"id":"SR-...","verdict":"new|strengthening|redundant|unsupported|unresolved",'
              '"reason":"concrete material difference or reason for rejection"}]. '
              'Use the supplied candidate original to check support; compare with ALL related prior statements. '
              'New or strengthening must add material knowledge or meaningful independent support. '
              'Redundant requires duplicate_of: the G-... ID of a related gain with its original_text shown. '
              'Both originals must support the same proposition; describe the shared fact in reason. '
              'For a redundant verdict only, optionally set whole_span_redundant: true when the representative '
              'original supports ALL task-relevant information and necessary context of the entire candidate '
              'original span, including attribution and conditions, and the candidate adds no independent '
              'evidentiary value. Otherwise omit the field. This annotation affects delivery only. '
              'A similar summary, common topic or matching number alone is insufficient. Distinguish plans vs actual, '
              'dates, actors, quantities, conditions, negation and attribution. If prior original text is missing '
              'or equivalence is uncertain, use unresolved; if candidate original does not support the claim, use unsupported. '
              'If a source-only duplicate proposal actually adds new/context evidence, mark that original via the usual '
              'fact_checks.evidence or priority_passages in this same response. Preserve useful mixed passages. '
              'Do not reread merely to settle these IDs. Submit reviews with normal evidence decisions and next action, '
              'including finish. Omitted IDs remain pending and earn no credit. For newly reviewed originals '
              'continue to use information_gain as usual; related neighbors are comparison cues, not new evidence.')
    from .research_direction import question_driven
    if question_driven(state):
        guidance = guidance.replace('new|strengthening|redundant|unsupported|unresolved',
            'new|strengthening|redundant|unsupported|unresolved|context') + (
            ' A supported, genuinely new detail that does not materially improve the original research task '
            'is context: retain evidence but do not award substantive gain. For new/strengthening explain '
            'the actual task-relevant change, not just how wording differs.')
    view=dict(instruction=guidance,pending=[],pending_total=len(pending),related_knowledge=[],neighbors=[])
    if question_driven(state):
        view['allowed_verdicts'] = ['new','strengthening','redundant','unsupported','unresolved','context']
    return view


def _pending_rows(state, pending, unavailable):
    from . import research_gain

    def full_text(mark):
        ref = research_gain.loc(mark)
        text = research_gain._text(state, ref)
        if not text or len(text) < ref[-1] - ref[-2]:
            raise ValueError('Incomplete original')
        return text

    for p in pending:
        try:
            original = full_text(p['claim'])
            related=[]
            for h in p['related']:
                # Prior summaries are not truth; include their located originals
                # when available. Never fabricate missing source text.
                row=dict(h)
                try:
                    row['original_text'] = full_text(h['evidence'])
                except (ValueError,KeyError,TypeError,IndexError,OSError):
                    row.pop('original_text', None)
                    row['original_unavailable']=True
                related.append(row)
            row=dict(id=p['id'],claim=p['claim'],related=related,original_text=original)
        except (ValueError,KeyError,TypeError,IndexError,OSError):
            unavailable.add(p['id'])
            continue
        yield row


def _options(row):
    # Never truncate the candidate. A summary alone cannot certify a duplicate.
    if any('original_text' in h for h in row['related']):
        yield row, False
        row = dict(row, prior_originals_omitted_for_budget=True,
                   related=[{k:v for k,v in h.items() if k!='original_text'} for h in row['related']])
    yield row, True


def _single_size(context, view, row, serialize):
    """Count the actual instruction, escaped originals, IDs and schema together."""
    probe = dict(context, semantic_gain_review=dict(view, pending=[row]))
    _review_obligation(probe, serialize, 0, float('inf'))
    return len(serialize(probe))


def review_reserve(state, context, serialize, limit):
    """Reserve one feasible offer before expanding optional memory. No ranking."""
    from .research_gain import pending_reviews
    pending = pending_reviews(state)
    if not pending or limit <= 0:
        return 0
    from .inspection import review_context
    probe = dict(memory_view={}, allowed_actions=context.get('allowed_actions', []))
    review_context(state, probe, serialize, 0)
    before = len(serialize(probe))
    view = _review_view(state, pending)
    for row in _pending_rows(state, pending, set()):
        for option, _ in _options(row):
            cost = _single_size(probe, view, option, serialize) - before
            if cost <= limit:
                return cost
    return 0


def _add_neighbors(state, spans, active, recall, view, add):
    """Rank the optional query and original passages together, in that order."""
    focus = [active] if active.strip() and recall else []
    texts = focus + [r['text'] for r in spans]
    hits = _rank_gains(state, texts) if texts else []
    if focus and hits:
        for hit in hits[0]:
            add('related_knowledge', hit)
    seen = {hit['gain_id'] for hit in view['related_knowledge']}
    for span, group in zip(spans, hits[len(focus):]):
        for hit in group[:2]:
            if hit['gain_id'] in seen:
                continue
            if add('neighbors', dict(original={k: span[k] for k in FIELDS}, **hit)):
                seen.add(hit['gain_id'])


def enrich_context(state, context, serialize, system_chars):
    """Project pending comparisons before optional neighbors, without marking evidence."""
    from . import research_gain
    novelty=enabled(state,'novelty')
    research=context.get('phase')=='research'
    recall=enabled(state,'memory') and research
    resetting=research and bool(context.get('context_reset'))
    pending=research_gain.pending_reviews(state)
    if not (pending or research and not resetting and (novelty or recall)):
        return context
    from .inspection import context_passages
    from .memory import WORKING_TARGET, _active_query
    view = _review_view(state, pending)
    base_size=system_chars+len(serialize(context))
    context['semantic_gain_review']=view
    hard = state.config.max_model_context_chars
    cap=min(hard, max(WORKING_TARGET,base_size+2048))
    def add(key,row):
        view[key].append(row)
        if system_chars+len(serialize(context))>cap:
            view[key].pop(); return False
        return True
    unavailable = set()
    for row in _pending_rows(state, pending, unavailable):
        for option, essential in _options(row):
            if not view['pending'] and 'memory_view' in context:
                # Mandatory input may itself exceed the soft target. Only one
                # complete offer can extend it, never beyond the hard ceiling.
                need = system_chars + _single_size(context, view, option, serialize)
                if need > hard or (not essential and need > cap):
                    continue
                cap = max(cap, need)
            if add('pending',option):
                break
    if pending and getattr(state, '_memory_before', None) is not None:
        state._memory_before['review_unavailable'] = unavailable
    view['pending_unshown']=len(pending)-len(view['pending'])
    if not research or resetting:
        # The reset suppresses optional similarity recall, not pending decisions.
        return _review_obligation(context, serialize, system_chars, cap)
    originals = list(context_passages(context)) if novelty else []
    spans = list({tuple(r.get(k) for k in FIELDS): r for r in originals if r.get('text')}.values())[:12]
    active, _ = _active_query(state)
    _add_neighbors(state, spans, active, recall, view, add)
    return _review_obligation(context, serialize, system_chars, cap)


def offered_review_ids(context):
    return tuple(p['id'] for p in context.get('semantic_gain_review',{}).get('pending',[]))


def offered_duplicate_targets(context):
    """Only actual prior originals visible in the final offer qualify."""
    return {p['id']: tuple(h['gain_id'] for h in p.get('related', [])
                          if h.get('original_text') and not h.get('original_unavailable'))
            for p in context.get('semantic_gain_review', {}).get('pending', [])
            if p.get('original_text')}


def _review_obligation(context, serialize, system_chars, cap):
    # Attach to the existing evidence-review schema rather than a new action.
    # Charge its metadata to the same budget and remove optional neighbors first.
    view=context['semantic_gain_review']
    original=context.get('evidence_review')
    while True:
        ids=offered_review_ids(context)
        if not ids:
            # No verdict is due. Keep optional recall cues without the adjudication protocol.
            if not (view['pending_total'] or view['neighbors'] or view['related_knowledge']):
                context.pop('semantic_gain_review')
                if original is not None:
                    context['evidence_review'] = original
                return context
            view.pop('allowed_verdicts', None)
            view['instruction'] = 'Neighbors are comparison cues, not new evidence. No semantic_reviews due.'
        if original is not None and ids:
            review=deepcopy(original)
            review['required_semantic_review_ids']=list(ids)
            schema=review.get('response_schema')
            if isinstance(schema,dict):
                schema.setdefault('properties',{})['semantic_reviews']={'type':'array','items':{
                    'type':'object','required':['id','verdict','reason'],
                    'properties':{'id':{'enum':list(ids)}, 'verdict':{'enum':view.get('allowed_verdicts',['new','strengthening','redundant','unsupported','unresolved'])}, 'reason':{'type':'string'}, 'duplicate_of':{'type':'string'}, 'whole_span_redundant':{'type':'boolean'}}}}
                if 'semantic_reviews' not in schema.setdefault('required',[]):
                    schema['required'].append('semantic_reviews')
            context['evidence_review']=review
        elif original is not None:
            context['evidence_review']=original
        view['pending_unshown']=view['pending_total']-len(ids)
        if system_chars+len(serialize(context))<=cap:
            return context
        for key in ('neighbors','related_knowledge','pending'):
            if view[key]:
                view[key].pop()
                break
        else:
            context.pop('semantic_gain_review',None)
            if original is not None:
                context['evidence_review']=original
            return context


def related_directions(state, query, rows):
    if not enabled(state,'directions') or not query or not rows: return []
    docs=[RetrievalRecord(k, r['label']+'\n'+'\n'.join(r.get('questions',[])[-4:])) for k,r in rows.items()]
    hits=measured(state,'directions',lambda s:s.rank_many(docs,[query],instruction=DIRECTION_INSTRUCTION,top_k=3))
    return [(h.id,h.score) for h in hits[0]] if hits else []
