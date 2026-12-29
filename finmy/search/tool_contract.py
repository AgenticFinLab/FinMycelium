"""One argument contract for model proposals and preflight, independent of task policy."""
import json

from jsonschema import Draft202012Validator


TEXT = {'type': 'string', 'pattern': r'\S'}
POSITION = {'type': 'integer', 'minimum': 0}
RECALL_TYPES = ['source', 'fact', 'evidence', 'history', 'direction', 'path', 'gain']
GAP = 'Follow-up search requires gap: state what is missing and why the saved material cannot answer it.'


def arguments(config, kind, *, follow_up=False):
    if kind == 'search':
        return dict(required=['query', 'gap'] if follow_up else ['query'],
                    properties=dict(query=TEXT, gap=TEXT, question=TEXT, provider_queries=dict(
                        type='object', propertyNames=dict(enum=list(config.providers)), additionalProperties=TEXT)))
    if kind == 'read_source':
        fields = dict(source=TEXT, question=TEXT, gap=TEXT, query=TEXT, location=dict(
            type='object', properties=dict(block=POSITION, offset=POSITION), additionalProperties=False))
        rule = {'required': ['source'], 'properties': fields, 'not': {'required': ['query', 'location']}}
        if config is not None and config.adaptive_reading.get('enabled', False):
            fields['reading_mode'] = dict(enum=['auto', 'focused', 'full', 'section'])
            rule['allOf'] = [
                {'if': {'required': ['reading_mode'], 'properties': {'reading_mode': {'const': mode}}},
                 'then': condition}
                for mode, condition in [('section', {'required': ['query']}), ('full', {'not': {'required': ['query']}})]]
        else:
            fields['reading_mode'] = False
        return rule
    if kind == 'recall':
        return {'required': ['type'], 'properties': dict(type=dict(enum=RECALL_TYPES), cursor=TEXT,
                query=dict(TEXT, maxLength=2000), ids=dict(type='array', minItems=1, maxItems=8, items=TEXT)),
                'not': {'required': ['query', 'ids']}}
    raise ValueError('Unknown tool')


def add_contract(state, context, *, compact=False):
    if not context.get('tool_constraints'):
        return  # Finish-only calls and review-size probes have no active tools.
    schema = context['evidence_review']['response_schema']
    for kind in context['allowed_actions']:
        if kind != 'finish':  # Finalization, review and planning own their envelope fields.
            rule = arguments(state.config, kind, follow_up=bool(state.data['usage']['search']))
            if compact:
                rule.pop('properties')  # Preserve required fields and selector constraints.
            schema.setdefault('allOf', []).append(
                {'if': {'properties': {'action': {'const': kind}}}, 'then': rule})


class ArgumentError(ValueError):
    """The model can repair a parameter without abandoning the research path."""


def validate(rule, action):
    kind = action['action']
    error = next(Draft202012Validator(rule).iter_errors(action), None)
    if not error:
        return
    missing = [key for key in rule['required'] if key not in action]
    field = next(iter(error.path), None)
    if kind == 'search' and (field == 'gap' or missing == ['gap']):
        raise ArgumentError(GAP)
    if missing:
        raise ArgumentError(f'Missing fields for {kind}: {", ".join(missing)}')
    if field and rule['properties'].get(field) == TEXT:
        raise ArgumentError(f'{kind} {field} must be nonempty text')
    if field == 'provider_queries':
        raise ArgumentError('Use configured providers and nonempty variants in provider_queries.')
    if kind == 'read_source' and rule['properties']['reading_mode'] is False and 'reading_mode' in action:
        raise ArgumentError('Adaptive reading is disabled. Omit reading_mode.')
    if kind == 'read_source' and not field:
        raise ArgumentError('Use query for section, omit query for full, and choose query OR location.')
    if kind == 'recall' and not field:
        raise ArgumentError('recall accepts ids OR query, not both')
    if error.validator == 'enum':
        raise ArgumentError(f'Choose {kind}.{field} from {", ".join(error.validator_value)}.')
    # Never echo model-provided values (queries, long invalid bodies) into feedback.
    raise ArgumentError(f'Check {kind}.{field} against the {error.validator} rule in response_schema.')


def search_example(config):
    action = dict(action='search', question='optional research question', query='short keywords',
                  gap='Important gap and why saved material cannot answer it', passage_exclusions={})
    if 'baidu' in config.providers:
        action['provider_queries'] = {'baidu': 'short same-question variant'}
    validate(arguments(config, 'search', follow_up=True), action)
    return action


def read_examples():
    rule = arguments(None, 'read_source')
    keyword = dict(action='read_source', question='optional research question', source='runtime ID or public URL',
                   query='passage keywords', fact_checks=[],
                   passage_exclusions={'p-shown': 'Repeated wording already retained, with no added condition.'})
    cursor = dict(action='read_source', source='runtime ID', location=dict(block=0, offset=0), passage_exclusions={})
    for example in (keyword, cursor):
        validate(rule, example)
    return (json.dumps(a, separators=(',', ':')) for a in (keyword, cursor))
