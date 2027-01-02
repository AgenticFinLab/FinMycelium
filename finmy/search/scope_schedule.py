"""One acquisition budget per original requirement, independent of path and gain."""

from collections import Counter

from .attempt_ledger import attempts, source_id
from .policy_limits import REQUIREMENT_ACTIONS
from .research_direction import question_driven
from .scope import coverage


def schedule(state, report=None):
    contract = state.data.get('scope_contract', {})
    if contract.get('version') != 2 or not question_driven(state):
        return None
    return Schedule(state, report or coverage(state))


def bind_assignment(state, context, action):
    """Freeze the offered first-pass assignment before committing this reply's evidence."""
    core = context.get('core_scope', {})
    assignment = core.get('schedule', {}).get('assigned_question')
    if (not assignment or not isinstance(action, dict) or action.get('action') not in ('search', 'read_source')
            or 'question' in action or 'question_id' in action):
        return action
    if action['action'] == 'read_source' and isinstance(action.get('source'), str):
        if source_id(state, action) in (state.data.get('feedback') or {}).get('source_ids', []):
            assignment = next((r['question'] for r in core['requirements']
                               if r['scheduling'] == 'read_only'), assignment)
    return dict(action, question=assignment)


class Schedule:
    """A read-only view. The scope, accepted attempts and fact checks own all state."""

    def __init__(self, state, report):
        rows = report['requirements']
        self.originals = {r['question']: r['requirement_id'] for r in rows}
        self.questions = {v: k for k, v in self.originals.items()}
        # A combined fact check cannot transfer a budget between original questions.
        self.names = dict(self.originals)
        for check in state.data.get('fact_checks', []):
            names = {check['question'], *check.get('replaces', [])}
            owners = {self.originals[q] for q in names if q in self.originals}
            if len(owners) == 1:
                for q in names:
                    self.names[q] = next(iter(owners))

        # An attempt is saved before the outer loop appends the executed action.
        # The two logs describe the same operations. Never add their totals.
        recorded = Counter(a['requirement_id'] for _, a in attempts(state) if 'requirement_id' in a)
        history = [a for a in state.data.get('actions', []) if a.get('action') in ('search', 'read_source')]
        self.used = recorded | Counter(self.owner(a) for a in history)
        self.used.pop(None, None)

        deferred = {self.names.get(q) for q in state.data.get('question_deferrals', {})}
        self.status = {}
        for r in sorted(rows, key=lambda r: not r['required']):
            key = r['requirement_id']
            if self.used[key] >= REQUIREMENT_ACTIONS:
                status = 'exhausted'
            elif r['status'] == 'supported':
                status = 'covered'
            elif key in deferred:
                status = 'deferred'
            else:
                status = 'open'
            self.status[key] = status
        opened = [k for k, v in self.status.items() if v == 'open']
        self.untried = [k for k in opened if not self.used[k]]
        self.eligible = self.untried or opened
        self.closed = not opened and 'deferred' not in self.status.values()

        # During the first pass, allow a search to be followed by one read.
        # This exception never overrides coverage, deferral or the hard cap.
        self.follow_up = None
        self.results = set((state.data.get('feedback') or {}).get('source_ids', []))
        if self.untried and self.results and history and history[-1]['action'] == 'search':
            key = self.owner(history[-1])
            if key in opened and self.used[key] == 1:
                self.follow_up = key
                self.results.update(
                    s['url'] for sid, s in state.data['sources'].items() if sid in self.results and s.get('url')
                )

    def owner(self, action):
        if 'requirement_id' in action:
            return action['requirement_id']
        if action.get('question'):
            return self.names.get(action['question'])
        # Older accepted actions sometimes put the exact question in gap/query.
        return self.names.get(action.get('gap')) or self.names.get(action.get('query'))

    def check(self, action):
        key = self.names.get(action.get('question'))
        if not key:
            return 'Set question to an eligible original from core_scope. Put the research intent in query or gap.'
        if self.status[key] == 'deferred' and not self.untried:
            return None  # An explicit alternative must still pass the existing path guard.
        if self.status[key] != 'open':
            return 'This scope question is ' + self.status[key] + '. Choose another eligible question or finish.'
        following = key == self.follow_up and action['action'] == 'read_source' and action.get('source') in self.results
        if key not in self.eligible and not following:
            return 'Choose an untried original question first. Defer a blocked question with a concrete reason.'
        return None

    def project(self, requirements, *, finalizing=False):
        for r in requirements:
            key = self.originals[r['question']]
            status = self.status[key]
            if finalizing and status == 'open':
                status = 'closed'
            elif status == 'open':
                status = 'eligible' if key in self.eligible else 'read_only' if key == self.follow_up else 'wait'
            r.update(actions_used=self.used[key], scheduling=status)
        if finalizing:
            return dict(max_actions=REQUIREMENT_ACTIONS, instruction='Review remaining evidence and finish.')
        return dict(
            assigned_question=self.questions[self.untried[0]] if self.untried else None,
            max_actions=REQUIREMENT_ACTIONS,
            instruction=(
                'For each search/read_source and fallback, copy an eligible original question into question. '
                'An unnamed primary action takes assigned_question if present. '
                'Use query/gap for any narrower intent. Give each untried gap a first chance; read_only permits '
                'one read of a returned source. Defer blocked questions with defer_questions and a reason. '
                'After the first pass, an explicit new path can reopen a deferred question. '
                'If this reply resolves the target, act on another open gap or finish. '
                'Search and read share the hard limit, including recovery. Review any returned evidence normally.'
            ),
        )
