"""Search policy thresholds by counted unit.

These are versioned defaults of the existing algorithm. Network, source and
model budgets remain per-run SearchConfig values. Equal numbers in different
groups are intentionally independent.
"""

# Original query reader and direction lifecycle.
QUERY_READ_HISTORY = 2
DIRECTION_DEFERRAL = 4

# Planning and path admission.
MAX_RESEARCH_STEPS = 3
REQUIREMENT_ACTIONS = 8
PATH_STALL = 4
REJECTION_LIMIT = 5

# Operational progress is separate from substantive evidence gain.
NO_PROGRESS_WARNING = 3
NO_PROGRESS_LIMIT = 6
SUBSTANTIVE_STALL = 6
REVIEW_GRACE = 2
REFLECTION_TRIGGER = 3
MAX_REFLECTION_CHARS = 500

# One recovery window per run. Required scope gaps can exceed the case hint.
SOURCE_RECOVERY_CALLS = 6
SOURCE_RECOVERY_CASES = 3
SOURCE_RECOVERY_READS = 3

SOFT_FINALIZATION = {'substantive_stall', 'research_path_stall', 'no_reading_progress'}


def finalization_reserve(config):
    # Reserve one call for small budgets and at most two finish attempts overall.
    return min(2, max(1, config.max_model_calls // 4))
