"""Offline recovery of a saved budget-exhausted search. No network or model."""
import argparse
from pathlib import Path
from .state import SearchState
from .control import task_lock
from .finalization import emergency_handoff


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run-dir',required=True,type=Path)
    args = parser.parse_args()
    folder = args.run_dir.resolve()
    if folder.parent.name != 'runs' or not (folder/'run.json').is_file():
        parser.error('Expected <task>/runs/<run_id> containing run.json')
    task = folder.parent.parent
    with task_lock(task.parent,task.name):
        state = SearchState(task.parent,task.name,folder.name)
        status, reason = state.data.get('status'),state.data.get('stop_reason')
        if status in ('finished','insufficient') and (folder/'builder_input.json').exists():
            print(folder/'builder_input.json')
            return
        if not (status == 'limit' or reason in ('model_context_limit','finalization_truncated')):
            parser.error('Recovery is for model-budget/context/finalization failures, not active or user-paused tasks')
        emergency_handoff(state, reason or 'model_limit')
        print(folder/'builder_input.json')


if __name__ == '__main__':
    main()
