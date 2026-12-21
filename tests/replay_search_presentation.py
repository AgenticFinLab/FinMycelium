"""Synthetic offline base/patch comparison; not the 51-group HTML evaluation.

Run: python tests/replay_search_presentation.py /absolute/path/to/checkout
"""
import json,sys,tempfile,time
from pathlib import Path
repo=Path(sys.argv[1]);sys.path[:0]=[str(repo),str(repo/'tests')]
from test_search_candidate_review import setup,saved
from finmy.search.agent import context_for,SYSTEM_PROMPT,model_context
from finmy.search.inspection import context_passages
from finmy.search.retrieval import cached_candidates,passage_windows
from finmy.search.evidence import record_passages
start=time.monotonic();result={}
with tempfile.TemporaryDirectory() as d:
 state,tools=setup(Path(d),max_read_chars=900)
 for i in range(39): saved(tools,str(i),f'Orion older district {i} funding notice. '*20,read=True)
 body=('The amendment reduces additional capital and equity dilution. '*20)[:832]
 sid=tools.sources.register('https://example.org/latest',title='Orion notice')
 doc=tools.sources.save_raw(sid,body.encode(),'txt',parsed=dict(status='success',blocks=[dict(text='Orion notice',heading_level=1),dict(text=body)]))
 state.data['feedback']=tools.read_source(sid)
 context=context_for(state)
 chars=sum(r['end']-r['start'] for r in context_passages(context) if r['source_id']==sid and r['block']==1)
 result['latest_body']={'target_chars':832,'shown_chars':chars,'coverage':'complete' if chars==832 else 'partial' if chars else 'missing','context_chars':len(SYSTEM_PROMPT)+len(model_context(context)),'limit':state.config.max_model_context_chars}
with tempfile.TemporaryDirectory() as d:
 state,tools=setup(Path(d),max_read_chars=1600)
 head='Orion announced redemption of the preferred investment. '+('The redemption follows regulatory approval. '*29)
 tail='This redemption reduces quarterly earnings by 0.25 per share and includes the final dividend. '+('The dividend is payable in June. '*25)
 sid=tools.sources.register('https://example.org/redemption',title='notice')
 doc=tools.sources.save_raw(sid,(head+tail).encode(),'txt',parsed=dict(status='success',blocks=[dict(text=head+tail)]))
 windows=list(passage_windows(doc,1600));first=windows[0]
 tools.read_source(sid);record_passages(state,[dict(source_id=sid,block=0,start=0,end=first['end'])])
 state.data['sources'][sid]['read_ranges']=[dict(version=doc['version'],block=0,start=0,end=first['end'])]
 candidates=cached_candidates(state,dict(query='cash preference'),unread_only=True)
 shown=any(s['start']==windows[1]['start'] for c in candidates for s in c['spans'])
 result['continuation']={'offered':shown,'target_range':[windows[1]['start'],windows[1]['end']],'candidate_count':len(candidates)}
with tempfile.TemporaryDirectory() as d:
 state,tools=setup(Path(d));state.data['retrieval_plan']['facets']=['regulatory approval']
 for word in ['cash preference','cash election','cash settlement']:
  saved(tools,word.replace(' ','-'),f'Orion {word} discussion contains distinct details.')
 approval,_=saved(tools,'filing','Orion regulatory approval was granted on May 15.')
 candidates=cached_candidates(state,dict(query='cash preference',provider_queries={'a':'cash election','b':'cash settlement'}),unread_only=True)
 result['task_gap']={'offered':approval in {c['source_id'] for c in candidates},'candidate_count':len(candidates),'slots':[c.get('slot') for c in candidates]}
result.update(external_model_calls=0,search_requests=0,tokens=None,elapsed_seconds=round(time.monotonic()-start,6))
print(json.dumps(result,ensure_ascii=False,indent=2))
