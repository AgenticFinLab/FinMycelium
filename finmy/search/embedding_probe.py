"""Offline smoke test and optional historical novelty candidate diagnostic."""
import argparse
import json
from pathlib import Path
from .embedding.local import LocalQwenEmbedding
from .vector_store.numpy_store import NumPyVectorStore
from .semantic_memory import SemanticSession, NOVELTY_INSTRUCTION
from .retrievers.base import RetrievalRecord


DEFAULT_THRESHOLDS = (.50, .55, .60, .65, .70, .75, .78, .80, .85, .90)



def calibrate(session, pairs, thresholds=DEFAULT_THRESHOLDS):
    """Pairwise comparison-candidate diagnostic; labels are human judgments.

    Both redundant and related-but-distinct propositions should be recalled.
    Only unrelated pairs are negatives. This is not a fact-equivalence test,
    nor a measurement of top-K recall on a whole research trajectory.
    """
    if not isinstance(pairs, list) or not pairs:
        raise ValueError('Expected a nonempty list of labeled pairs')
    allowed = {'redundant', 'related_distinct', 'unrelated'}
    seen = set()
    rows = []
    for pair in pairs:
        if (not isinstance(pair, dict) or pair.get('label') not in allowed or
                not all(isinstance(pair.get(k), str) and pair[k].strip() for k in ('id', 'prior', 'candidate'))):
            raise ValueError('Each pair needs id, prior, candidate and a valid label')
        if pair['id'] in seen:
            raise ValueError('Duplicate calibration pair ID')
        seen.add(pair['id'])
        hits = session.rank_many([RetrievalRecord(pair['id'], pair['prior'])],
                                 [pair['candidate']], instruction=NOVELTY_INSTRUCTION, top_k=1)
        # Match the live controller's five-decimal score convention.
        score = round(hits[0][0].score, 5)
        rows.append(dict(pair, score=score))
    summary = []
    for t in thresholds:
        if not 0 < t <= 1:
            raise ValueError('Threshold must be in (0, 1]')
        tp = fp = fn = tn = 0
        for r in rows:
            want = r['label'] != 'unrelated'
            selected = r['score'] >= t
            tp += int(want and selected)
            fp += int(not want and selected)
            fn += int(want and not selected)
            tn += int(not want and not selected)
        summary.append(dict(threshold=t, tp=tp, fp=fp, fn=fn, tn=tn,
                            comparison_recall=tp/(tp+fn) if tp+fn else None,
                            comparison_precision=tp/(tp+fp) if tp+fp else None,
                            missed_ids=[r['id'] for r in rows if r['label'] != 'unrelated' and r['score'] < t]))
    return dict(pairs=rows, thresholds=summary,
                note='Pairwise candidate selection only; related_distinct must be compared, never merged. Small diagnostic set, not a calibrated production threshold.')

def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--model-path',default='models/Qwen3-Embedding-8B')
    p.add_argument('--device',default='cuda');p.add_argument('--dtype',default='float16')
    p.add_argument('--batch-size',type=int,default=4);p.add_argument('--max-length',type=int,default=2048)
    p.add_argument('--run-json',type=Path);p.add_argument('--call',type=int)
    p.add_argument('--pairs-json',type=Path,help='Offline labeled comparison pairs; no search state is changed')
    p.add_argument('--thresholds',type=float,nargs='+',default=DEFAULT_THRESHOLDS)
    a=p.parse_args(argv)
    if a.pairs_json and (a.run_json or a.call is not None):
        p.error('--pairs-json is independent of --run-json/--call')
    if a.call is not None and not a.run_json:
        p.error('--call requires --run-json')
    provider=LocalQwenEmbedding(a.model_path,device=a.device,dtype=a.dtype,batch_size=a.batch_size,max_length=a.max_length)
    session=SemanticSession(provider,NumPyVectorStore(provider.model_id,provider.dimension))
    if a.pairs_json:
        pairs=json.loads(a.pairs_json.read_text(encoding='utf-8'))
        result=calibrate(session,pairs,a.thresholds)
        print(json.dumps(dict(model_id=provider.model_id,dimension=provider.dimension,**result),ensure_ascii=False,indent=2))
    elif a.run_json:
        data=json.loads(a.run_json.read_text(encoding='utf-8'))
        records=[]; out=[]
        for row in data['substantive_progress']['history']:
            claims=row.get('accepted',[])
            for i,claim in enumerate(claims):
                # Earlier accepted claims in the same call are visible at runtime.
                if a.call is None or row['call']==a.call:
                    group=session.rank_many(records,[claim['detail']],instruction=NOVELTY_INSTRUCTION,top_k=3)[0]
                    lookup={r.id:r.text for r in records}
                    out.append(dict(call=row['call'],gain_id=f'G-{row["call"]:06d}-{i+1:03d}',
                        claim=claim['detail'],matches=[dict(id=h.id,score=round(h.score,5),detail=lookup[h.id]) for h in group]))
                records.append(RetrievalRecord(f'G-{row["call"]:06d}-{i+1:03d}',claim['detail']))
            if a.call is not None and row['call']>=a.call:break
        print(json.dumps(dict(model_id=provider.model_id,dimension=provider.dimension,comparisons=out),ensure_ascii=False,indent=2))
    else:
        rows=[RetrievalRecord('a','The firm received 100 shares after the transaction.'),RetrievalRecord('b','The firm planned to issue 100 shares.'),RetrievalRecord('c','The building opened in 2001.')]
        hits=session.rank_many(rows,['The company actually received one hundred shares.'],instruction=NOVELTY_INSTRUCTION,top_k=3)
        print(json.dumps(dict(model_id=provider.model_id,dimension=provider.dimension,hits=[dict(id=h.id,score=h.score) for h in hits[0]]),indent=2))

if __name__=='__main__': main()
