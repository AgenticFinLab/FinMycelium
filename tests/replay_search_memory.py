"""Project a frozen real checkpoint with legacy/tiered views, no network/model.

Usage: python -m tests.replay_search_memory /path/to/extracted/eval-.../runs/initial/run.json
Or: PYTHONPATH=. python tests/replay_search_memory.py PATH [--research-view]
"""
import argparse
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path

from finmy.search.agent import SYSTEM_PROMPT, context_for, model_context
from finmy.search.inspection import context_passages, unpresented_passages
from finmy.search.memory import fact_memory_id, recall_memory
from finmy.search.state import SearchState


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('run_json',type=Path)
    parser.add_argument('--research-view',action='store_true',help='Ignore saved finalization trigger in memory only; not a resumed run')
    args = parser.parse_args()
    path = args.run_json.resolve()
    run_id = path.parent.name
    task = path.parent.parent.parent
    state = SearchState(task.parent,task.name,run_id)
    saved = path.read_bytes()
    original = deepcopy(state.data)
    result = {}
    for mode in ('legacy','tiered'):
        state.data = deepcopy(original)
        state.config = replace(state.config,memory_mode=mode)
        if args.research_view:
            state.data.pop('finalization_trigger',None)
        before = deepcopy(state.data)
        queued = unpresented_passages(state)
        ctx = context_for(state)
        rows = list(context_passages(ctx))
        n = len(SYSTEM_PROMPT)+len(model_context(ctx))
        result[mode] = dict(total_context_chars=n,hard_limit=state.config.max_model_context_chars,
            phase=ctx['phase'],finalization_reason=ctx.get('finalization_reason'),
            visible_sources=len(ctx.get('sources',[])),visible_facts=len(ctx.get('fact_checks',[])),
            queued_ranges=len(queued),shown_original_chars=sum(len(r['text']) for r in rows),
            memory={k:v for k,v in ctx.get('memory_view',{}).items() if k!='instruction'})
        assert before==state.data, 'Projection mutated the authoritative state'
        for check in state.data.get('fact_checks',[]):
            page=recall_memory(state,dict(type='fact',ids=[fact_memory_id(check['question'])]))
            row=page['records'][0]
            if 'record' in row:
                assert row['record']==check
            else:
                # Oversized records are verified losslessly by the unit tests.
                assert row['start']==0 and 'next_cursor' in page
        assert path.read_bytes()==saved
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=='__main__':
    main()
