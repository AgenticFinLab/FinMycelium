"""Offline integration regressions for return -> presentation -> decision and navigation."""
from copy import deepcopy
import json

import pytest

from finmy.search.agent import SYSTEM_PROMPT, context_for, model_context, run_agent
from finmy.search.evidence import record_passages, source_pool
from finmy.search.inspection import (accept_presentation, commit_evidence, context_passages,
                                     unpresented_passages, excluded_ranges)
from finmy.search.retrieval import cached_candidates, passage_windows
from finmy.search.state import SearchState
from finmy.search.tools import SearchTools
from test_search_candidate_review import setup, saved, offline


def exclude(state, context):
    accept_presentation(state, context)
    commit_evidence(state, dict(passage_exclusions={r['passage_id']:'Already covered background.'
                                                   for r in context_passages(context)}))


def original(tools, name, blocks):
    sid = tools.sources.register('https://example.org/'+name, title=name)
    doc = tools.sources.save_raw(sid, '\n\n'.join(b['text'] for b in blocks).encode(), 'txt',
                                parsed=dict(status='success',blocks=blocks))
    return sid, doc


def test_latest_returned_body_precedes_title_and_forty_source_shares(tmp_path):
    state, tools = setup(tmp_path, max_read_chars=900)
    for i in range(39):
        saved(tools, str(i), f'Orion older evidence district {i}. '*20, read=True)
    body = ('The amendment reduces additional capital and equity dilution. '*20)[:832]
    sid, doc = original(tools, 'Notice', [dict(text='Orion amendment notice',heading_level=1),dict(text=body)])
    state.data['feedback'] = tools.read_source(sid)
    before = deepcopy(state.data)
    context = context_for(state)
    rows = list(context_passages(context))
    assert rows[0]['source_id']==sid and rows[0]['text']==body
    assert state.data==before  # Building/inspecting a context is not presentation.
    source = next(s for s in context['sources'] if s['source_id']==sid)
    assert source['shown_chars']==0 and source['tool_returned_unpresented_chars']>832
    assert len(SYSTEM_PROMPT)+len(model_context(context))<=state.config.max_model_context_chars
    assert len(state.data['read_sources'])==40 and state.data['usage']==dict(model=0,search=0)


def test_clipped_returned_text_survives_feedback_replacement_and_resume(tmp_path):
    state, tools = setup(tmp_path, max_read_chars=8000, max_model_context_chars=len(SYSTEM_PROMPT)+6500)
    body = ''.join(f'Orion district {i} said "consent" before opening.\n' for i in range(125))
    sid, doc = original(tools, 'Long notice', [dict(text=body)])
    state.data['feedback'] = tools.read_source(sid)
    covered=[]
    for _ in range(12):
        context = context_for(state)
        assert len(SYSTEM_PROMPT)+len(model_context(context))<=state.config.max_model_context_chars
        rows=list(context_passages(context))
        assert rows
        for r in rows:
            assert r['text']==body[r['start']:r['end']]
            assert not any(a<r['end'] and b>r['start'] for a,b in covered)
            covered.append((r['start'],r['end']))
        exclude(state, context)
        state.data['feedback']={'status':'unrelated later operation'}
        state.save()
        expected=context_for(state)
        state=SearchState(tmp_path,'case')
        assert context_for(state)==expected
        if not unpresented_passages(state): break
    assert sum(b-a for a,b in covered)==len(body)
    assert not unpresented_passages(state) and not list(context_passages(context_for(state)))
    assert state.data['usage']==dict(model=0,search=0)
    assert tools.sources.document(sid)==doc


def test_failed_model_does_not_consume_returned_presentation_queue(tmp_path):
    state, tools=setup(tmp_path)
    sid,_=original(tools,'notice',[dict(text='Orion funding saves additional capital.')])
    state.data['feedback']=tools.read_source(sid)
    before=unpresented_passages(state)
    def fail(_): raise RuntimeError('Offline model failure')
    run_agent(state,tools,fail,max_steps=1)
    assert unpresented_passages(state)==before
    assert not state.data['sources'][sid].get('presented_ranges')


def test_title_only_source_exclusion_cannot_discard_unshown_body(tmp_path):
    state,tools=setup(tmp_path)
    sid,doc=original(tools,'Notice',[dict(text='Orion notice',heading_level=1),
                                   dict(text='The amended settlement saves capital and reduces dilution.')])
    state.data['feedback']=tools.read_source(sid)
    span=state.data['feedback']['spans'][0]
    context=dict(sources=[dict(source_id=sid,version=doc['version'],read_evidence=[span])])
    accept_presentation(state,context)
    retained,review=source_pool(state,[],{sid:'Only the title is available.'})
    assert sid in retained and sid not in review['exclusions']
    assert review['partial_exclusions'][sid]['evidence_reviewed'] is False
    commit_evidence(state,dict(passage_exclusions={key:'Title only.' for key in state.data['passage_reviews']}))
    assert any('saves capital' in r['text'] for r in context_passages(context_for(state)))
    assert not state.data.get('priority_passages')  # Never auto-deliver the restored body.


def continuation_case(tmp_path):
    state,tools=setup(tmp_path,max_read_chars=1600)
    head='Orion announced redemption of the preferred investment. '+('The redemption follows regulatory approval. '*29)
    tail='This redemption reduces quarterly earnings by 0.25 per share and includes the final dividend. '+('The dividend is payable in June. '*25)
    body=head+tail
    sid,doc=original(tools,'redemption',[dict(text=body)])
    windows=list(passage_windows(doc,1600))
    first=windows[0]
    tools.read_source(sid,location={'block':0})
    record_passages(state,[dict(source_id=sid,version=doc['version'],block=0,start=0,end=first['end'])])
    # Mark the full first window; the next is NOT selected or treated as read.
    state.data['sources'][sid]['read_ranges']=[dict(version=doc['version'],block=0,start=0,end=first['end'])]
    return state,tools,sid,doc,windows


def test_related_following_window_gets_slot_coordinates_and_attribution(tmp_path):
    state,tools,sid,doc,windows=continuation_case(tmp_path)
    candidates=cached_candidates(state,dict(query='cash preference'),unread_only=True)
    related=[c for c in candidates if c.get('continuation_of')]
    assert related and related[0]['slot']=='exploration'
    candidate=related[0];ref=candidate['continuation_of']
    assert ref['block']==0 and ref['end']==windows[0]['end']
    assert candidate['spans'][-1]['start']==windows[1]['start']
    for span in candidate['spans']:
        assert span['text']==doc['blocks'][span['block']]['text'][span['start']:span['end']]
    assert len(state.data['priority_passages'])==1


def test_continuation_cannot_revive_excluded_tail_or_prefix(tmp_path):
    state,tools,sid,doc,windows=continuation_case(tmp_path)
    tail=windows[1]
    context=dict(cached_evidence=[dict(source_id=sid,version=doc['version'],spans=[tail])])
    accept_presentation(state,context)
    from finmy.search.inspection import passage_id
    key=passage_id(sid,doc['version'],tail)
    commit_evidence(state,dict(passage_exclusions={key:'Duplicate tail.'}))
    for unread in (True,False):
        candidates=cached_candidates(state,dict(query='quarterly earnings dividend'),unread_only=unread)
        assert not any(s['block']==0 and s['start']<tail['end'] and s['end']>tail['start']
                       for c in candidates for s in c['spans'])
    state.save();resumed=SearchState(tmp_path,'case')
    assert excluded_ranges(resumed,sid,doc['version'])
    assert cached_candidates(resumed,dict(query='quarterly earnings dividend'),unread_only=True)==[]


def test_adjacent_unrelated_paragraph_is_not_a_continuation(tmp_path):
    state,tools=setup(tmp_path)
    sid,doc=original(tools,'report',[dict(text='Orion announced redemption of preferred shares.'),
                                    dict(text='A museum opened an exhibition of ancient pottery.')])
    tools.read_source(sid)
    record_passages(state,[dict(source_id=sid,block=0,start=0,end=len(doc['blocks'][0]['text']))])
    state.data['sources'][sid]['read_ranges']=state.data['sources'][sid]['read_ranges'][:1]
    candidates=cached_candidates(state,dict(query='redemption'),unread_only=True)
    assert not any(c.get('continuation_of') for c in candidates)


def test_current_question_task_gap_and_exploration_each_receive_one_slot(tmp_path):
    state,tools,sid,doc,windows=continuation_case(tmp_path)
    state.config.max_read_chars=4000
    state.data['retrieval_plan']['facets']=['cash preference','regulatory approval']
    cash,_=saved(tools,'interview','Ada Vale explained her cash preference for the Orion investment.')
    approval,_=saved(tools,'filing','Regulatory approval for Orion was granted on 15 May.')
    candidates=cached_candidates(state,dict(query='cash preference'),unread_only=True,max_chars=4000)
    assert {c['slot'] for c in candidates}=={'current','task_gap','exploration'}
    assert {c['source_id'] for c in candidates}=={sid,cash,approval}
    assert len(candidates)==3


def test_gap_rotation_survives_current_question_and_checkpoint(tmp_path):
    state,tools=setup(tmp_path)
    directions=['licensing','dividend','settlement','taxation']
    state.data['retrieval_plan']['facets']=directions
    saved(tools,'cash','Ada Vale described a cash preference for Orion.')
    for q in directions: saved(tools,q,f'The Orion {q} details were disclosed in a filing.')
    offered=set()
    for turn in range(8):
        state.data['usage']['model']=turn
        state.data['actions']=[dict(action='read_source',query='cash preference',source='same-transcript')]*8
        candidates=cached_candidates(state,dict(query='cash preference'),unread_only=True)
        offered.update(c['query'] for c in candidates if c['slot']=='task_gap')
        state.save();resumed=SearchState(tmp_path,'case')
        assert candidates==cached_candidates(resumed,dict(query='cash preference'),unread_only=True)
    assert offered==set(directions)


def test_identical_transcript_hosts_do_not_fill_three_slots(tmp_path):
    state,tools=setup(tmp_path)
    state.data['retrieval_plan']['facets']=['cash preference','regulatory approval']
    text='Ada Vale explained a cash preference for Orion.'
    for i in range(5): saved(tools,'transcript'+str(i),text)
    approval,_=saved(tools,'filing','Regulatory approval was granted for Orion in May.')
    candidates=cached_candidates(state,dict(query='cash preference'),unread_only=True)
    assert sum(any(s['text']==text for s in c['spans']) for c in candidates)==1
    assert any(c['source_id']==approval and c['slot']=='task_gap' for c in candidates)


def test_source_and_text_budgets_and_empty_role_borrowing(tmp_path):
    state,tools=setup(tmp_path,max_read_sources=1,max_read_chars=300)
    sid,_=saved(tools,'read','Orion cash preference was explained.\n\nOrion regulatory approval was granted.')
    state.data['read_sources']=[sid]
    saved(tools,'other','Orion dividend was paid.')
    state.data['retrieval_plan']['facets']=['regulatory approval']
    rows=cached_candidates(state,dict(query='no matching active question'),unread_only=True,max_chars=200)
    assert rows and {c['source_id'] for c in rows}=={sid}
    assert sum(len(s['text']) for c in rows for s in c['spans'])<=200
    assert state.data['usage']==dict(model=0,search=0)
