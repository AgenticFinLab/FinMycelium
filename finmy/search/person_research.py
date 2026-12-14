"""Domain guidance for person-event research. Cues suggest originals, never facts."""


# Keep the persisted scope questions stable: their exact wording is part of
# the requirement IDs and of previously issued handoff receipts.
def research_questions(person):
    return [
        f'What exactly did {person} choose, decline, do or say, when and in what role? '
        'Separate joint decisions, authorization, execution and reporting.',
        'For a choice, what information or constraints were known to that person then? '
        'Which options, expectations or reasons did they actually express?',
        'What later evidence confirms, contradicts or changes that account? '
        'Separate the action date, knowledge at the time and later hindsight.',
    ]


QUERY_GUIDANCE = (
    'Use the relevant actor, event and a discriminating phrase in the source language. '
    'For votes try roll calls or minutes (voted for, voted against, abstained). '
    'For allocation or negotiation try letters, filings and counterparty interviews '
    '(weighed, accepted, declined, held firm, changed my mind). Check who else acted. '
    'Treat these as examples only.'
)


# Query-side retrieval only. Keep distinct roles separate. In particular,
# advice, authorization, execution and ownership are not interchangeable.
_CUES = (
    frozenset('decision decisions decide decided deciding choice choices choose chose chosen opted'.split()),
    frozenset('alternatives alternative considered weighed'.split()),
    frozenset('reject rejected declined refused refusal'.split()),
    frozenset('dissent dissented dissenting opposed opposition'.split()),
    frozenset('vote voted votes voting ballot'.split()),
    frozenset('reason reasons reasoning rationale'.split()),
    frozenset('reconsider reconsidered reassess reassessed'.split()),
    frozenset('选择 决策 决定'.split()),
    frozenset('投票 表决'.split()),
    frozenset('反对 异议'.split()),
    frozenset('拒绝 否决'.split()),
    frozenset('理由 原因 动机'.split()),
)


def related_terms(terms):
    """Return query cues without revising the saved question or its status."""
    return set().union(*(group for group in _CUES if group & terms)) - terms
