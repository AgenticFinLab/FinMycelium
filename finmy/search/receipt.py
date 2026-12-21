"""Small, source-free receipts for a confirmed Person Event handoff."""
import csv
import io
import json

from .handoff import PRESENTATION_GROUPS, presentation_counts
from .scope import requirements_for, require_ready
from .sources import SourceStore
from .state import digest


def parent_chain(task):
    parent = task.get('supersedes_search')
    return [*task.get('search_ancestors', []), parent] if parent else []


def cumulative_usage(usage, parents):
    # A few historical manual successors did not record parent counters.
    if any('usage' not in p for p in parents):
        return None
    return {k: usage.get(k, 0) + sum(p['usage'][k] for p in parents) for k in ('search', 'model')}


def _spans(entry, sample, document):
    if 'sample_ranges' in entry:
        return entry['sample_ranges']
    text = sample['content']
    if 'block' in entry:
        # Span handoffs end with the inspected original after the source label.
        return [dict(entry, sample_start=len(text) - (entry['end'] - entry['start']), sample_end=len(text))]
    # Older document handoffs did not persist rendered offsets. Locate full
    # ranges in reverse order to exclude URL/title matches in the header.
    ranges = entry.get('ranges')
    if ranges is None:
        ranges = [dict(block=b, start=0, end=len(document['blocks'][b]['text'])) for b in entry['blocks']]
    pos, spans = len(text), []
    for r in reversed(ranges):
        passage = document['blocks'][r['block']]['text'][r['start']:r['end']]
        pos = text.rfind(passage, 0, pos)
        if pos < 0:
            raise ValueError('无法定位旧版检索原文区间')
        spans.append(dict(r, sample_start=pos, sample_end=pos + len(passage)))
    return spans


def locate(state, selection, payload, coverage):
    """Translate inspected source offsets to exact positions in the actual sample."""
    documents = {}
    store = SourceStore(state)
    def position(ref):
        sid, version = key = ref['source_id'], ref['version']
        if key not in documents:
            documents[key] = store.document(sid, version)
        doc = documents[key]
        b, a, z = ref['block'], ref['start'], ref['end']
        text = doc['blocks'][b]['text']
        for entry, sample in zip(selection['selected'], payload['samples'], strict=True):
            if (entry['source_id'], entry['version']) != key or sample['raw_data_id'] != sid:
                continue
            for r in _spans(entry, sample, doc):
                if r['block'] != b or not r['start'] <= a < z <= r['end']:
                    continue
                x = r['sample_start'] + a - r['start']
                y = x + z - a
                if (not 0 <= x < y <= r['sample_end'] <= len(sample['content'])
                        or text[a:z] != sample['content'][x:y]):
                    raise ValueError('核心原文与样本坐标不一致')
                return dict(source_id=sid, version=version, block=b, start=a, end=z,
                            sample_id=sample['sample_id'], sample_start=x, sample_end=y,
                            status=doc['status'], quote_sha256=digest(text[a:z].encode()))
        raise ValueError('核心引证未完整进入对应样本')

    return [dict(requirement_id=r['requirement_id'], question=r['question'], status=r['status'],
                 detail=r['detail'], evidence=[position(ref) for ref in r['evidence']])
            for r in coverage['requirements'] if r['required']]


def make_receipt(state, selection, payload):
    report = require_ready(state, selection, payload)
    if not report or state.data['scope_contract']['version'] != 2:
        return None
    task = state.data['task']
    parents = parent_chain(task)
    counts = presentation_counts(selection)
    return dict(version=1, scope_sha256=report['scope_sha256'],
                **({'presentation': counts} if counts else {}),
                assembly_history=state.data.get('assembly_history', []),
                core=locate(state, selection, payload, report),
                core_questions=task.get('core_questions', []),
                secondary_gaps=[dict(question=r['question'], detail=r['detail'])
                                for r in report['requirements'] if not r['required'] and r['status'] != 'supported'],
                parents=parents, cumulative_usage=cumulative_usage(state.data['usage'], parents))


def verify_receipt(manifest, files):
    """Check shared bytes without a local source archive. Historical receipts stay readable."""
    hands = manifest.get('search_handoffs', [])
    if not any('core_review' in h for h in hands) and 'core_review_sha256' not in manifest:
        return
    try:
        h, = hands
        review = h['core_review']
        if 'presentation' in review:
            counts = review['presentation']
            if not isinstance(counts, dict) or not counts or counts.keys() - set(PRESENTATION_GROUPS):
                raise ValueError
            for row in counts.values():
                if (row.keys() != {'count', 'characters'}
                        or any(type(v) is not int or v < 0 for v in row.values())
                        or row['characters'] < row['count'] or (not row['count'] and row['characters'])):
                    raise ValueError
        payload = json.loads(files['builder-input.json'])
        rows = list(csv.DictReader(io.StringIO(files['sources.csv'].decode('utf-8-sig'))))
        sources = {r['input_sample_id']: r for r in rows}
        samples = {s['sample_id']: s for s in payload['samples']}
        scope = manifest['research_scope']
        task = dict(catalog=manifest['catalog'], research_scope=scope, core_questions=review['core_questions'],
                    scope_confirmation={'scope_sha256': digest(scope)})
        required = [(r['requirement_id'], r['question']) for r in requirements_for(task) if r['required']]
        if (review['version'] != 1 or digest(review) != manifest['core_review_sha256']
                or digest(payload) != manifest['input_sha256'] or scope != h['scope']
                or scope != payload['user_query']['extras']['person_event']['scope']
                or digest(scope) != review['scope_sha256'] or len(required) < 2
                or required != [(r['requirement_id'], r['question']) for r in review['core']]
                or len(samples) != len(payload['samples']) or len(sources) != len(rows)
                or sources.keys() != samples.keys()):
            raise ValueError
        parents = review['parents']
        if (len({h['search_task_id'], *(p['task'] for p in parents)}) != 1 + len(parents)
                or any(type(p['usage'][k]) is not int or p['usage'][k] < 0
                       for p in parents if 'usage' in p for k in ('model', 'search'))
                or cumulative_usage(h['usage'], parents) != review['cumulative_usage']):
            raise ValueError
        for item in review['core']:
            if item['status'] != 'supported' or not item['evidence'] or not item['detail'].strip():
                raise ValueError
            for ref in item['evidence']:
                sid = ref['sample_id']
                row, sample = sources[sid], samples[sid]
                x, y, b, a, z = (ref[k] for k in ('sample_start','sample_end','block','start','end'))
                if (not all(type(n) is int for n in (x,y,b,a,z)) or b < 0 or not 0 <= a < z
                        or not 0 <= x < y <= len(sample['content']) or y-x != z-a
                        or ref['source_id'] != row['source_id'] or sample['raw_data_id'] != row['source_id']
                        or row['search_task_id'] != h['search_task_id']
                        or ref['version'] not in json.loads(row['versions'])
                        or ref['status'] not in row['status'].split(';')
                        or row['content_sha256'] != digest(sample['content'].encode())
                        or ref['quote_sha256'] != digest(sample['content'][x:y].encode())):
                    raise ValueError
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, csv.Error) as exc:
        raise ValueError('检索核心证据、交接来源或累计用量与回执不一致') from exc
