"""A frozen marked handoff can gain reading context without gaining verified facts."""
from copy import deepcopy

from finmy.search.evidence import record_passages
from finmy.search.handoff import derive_input, prepare_complete_sources
from finmy.search.handoff_context import FIRST_REVISION, GAP, REVISION, revised_manifest
from finmy.search.sources import SourceStore
from finmy.search.state import SearchState, digest


TASK = dict(target_type='person', target_name='Ada Park', query_text='Trace the Hall residency.',
            key_words=['North Hall', 'residency', 'mentorship'],
            research_scope=dict(include='residency, mentorship', exclude='South Hall'),
            catalog=dict(kind='person_event', person_name='Ada Park', event_name='North Hall residency'))


def create(tmp_path, paragraphs, marks=(1,), task=TASK):
    state = SearchState(tmp_path, 'research', task=task)
    store = SourceStore(state)
    sid = store.register('https://example.org/interview')
    doc = store.save_raw(sid, '\n\n'.join(paragraphs).encode(), 'txt')
    store.read(sid)
    spans = [dict(source_id=sid, version=doc['version'], block=b, start=0, end=len(doc['blocks'][b]['text']))
             for b in marks]
    assert record_passages(state, spans)['accepted'] == len(marks)
    return state, sid, doc


def legacy(manifest):
    result = {k:v for k, v in manifest.items() if k not in ('complete_id', 'context_selection')}
    result['complete_id'] = digest(result)
    return result


def test_new_handoffs_extend_core_and_old_replay_stays_fixed(tmp_path):
    text = ['The catalogue was printed in May.', 'Ada Park accepted the North Hall residency.',
            'That allowed her to rehearse after the hall reopened.', 'Other matters',
            'The office relocated to the next street.', 'Notes from the directors',
            'Ada Park explained her plan for mentorship during the residency.']
    state, sid, doc = create(tmp_path, text)
    _, manifest = prepare_complete_sources(state, [sid])
    assert manifest['context_selection']['revision'] == REVISION
    before = deepcopy(state.data)
    old = legacy(manifest)
    original, original_record = derive_input(state, old)
    upgraded = revised_manifest(state, old)
    assert upgraded['parent_complete_id'] == old['complete_id']
    expanded, selection = derive_input(state, manifest)
    assert derive_input(state, upgraded)[0] == expanded
    assert state.data == before and derive_input(state, old) == (original, original_record)
    assert original['samples'][0]['content'].endswith(text[1])
    sample = expanded['samples'][0]['content']
    assert text[1] in sample and text[2] in sample and text[6] in sample
    assert text[4] not in sample and GAP in sample
    row = selection['selected'][0]
    assert row['core_ranges'] == original_record['selected'][0]['ranges']
    for r in row['sample_ranges']:
        assert sample[r['sample_start']:r['sample_end']] == doc['blocks'][r['block']]['text'][r['start']:r['end']]
    decisions = selection['allocation']['context_expansion']['decisions']
    assert any(d.get('anchor', {}).get('block') == 1 and d['block'] == 2 for d in decisions)
    assert any(d['reason'] == 'question_match' and 'mentorship' in d['question'] and d['block'] == 6 for d in decisions)
    assert derive_input(state, manifest) == (expanded, selection)


def test_core_ceiling_and_sentence_safe_budget_fallback(tmp_path):
    text = ['Agenda', 'Ada Park accepted the North Hall residency.',
            'North Hall confirmed the residency schedule. Extra logistical information was recorded in the office.']
    state, sid, _ = create(tmp_path, text)
    _, manifest = prepare_complete_sources(state, [sid])
    _, original = derive_input(state, legacy(manifest))
    size = original['material_chars']
    no_room, sel = derive_input(state, manifest, max_chars=size)
    assert sel['material_chars'] == size and no_room['samples'][0]['content'].endswith(text[1])
    assert any(d['status']=='material_limit' for d in sel['allocation']['context_expansion']['decisions'])
    short = 'North Hall confirmed the residency schedule.'
    low, row = derive_input(state, manifest, max_chars=size + 2 + len(short))
    assert low['samples'][0]['content'].endswith(short)
    assert row['material_chars'] == row['max_material_chars']
    empty, report = derive_input(state, manifest, max_chars=1)
    assert not empty['samples'] and report['gaps']


def test_expansion_respects_frozen_exclusions_and_never_promotes_a_check(tmp_path):
    text = ['Ada Park accepted the North Hall residency.', 'That changed the mentorship schedule.',
            'The North Hall coordinator explained the mentorship terms.',
            'South Hall hired a different mentorship director.']
    state, sid, doc = create(tmp_path, text, marks=(0,))
    version = doc['version']
    ref = dict(source_id=sid, version=version, block=1, start=0, end=len(text[1]))
    state.data['passage_reviews'] = {'x':dict(ref, excluded_reason='Unrelated programme.')}
    detail = dict(source_id=sid, version=version, block=2, start=0, end=len(text[2]))
    state.data['fact_checks'] = [dict(question='Who arranged mentorship?', status='supported',
                                      source_ids=[sid], evidence=[detail], detail='A coordinator.')]
    _, manifest = prepare_complete_sources(state, [sid])
    state.data['passage_reviews'] = {}
    result, selection = derive_input(state, manifest)
    content = result['samples'][0]['content']
    assert text[1] not in content and text[3] not in content and text[2] in content
    assert selection['fact_checks'][0]['status'] == 'missing'
    assert selection['delivery_issues'] and selection['selected'][0]['core_ranges'][0]['block'] == 0


def test_discontinuous_core_does_not_look_like_contiguous_source(tmp_path):
    text = ['Ada Park signed the North Hall contract.', 'The building was painted beige.',
            'Ada Park renewed the North Hall contract.']
    state, sid, doc = create(tmp_path, text, marks=(0, 2))
    _, manifest = prepare_complete_sources(state, [sid])
    baseline, old = derive_input(state, legacy(manifest))
    new, rec = derive_input(state, manifest, max_chars=old['material_chars'])
    sample = new['samples'][0]['content']
    assert text[0] + GAP + text[2] in sample
    assert rec['material_chars'] == len(baseline['samples'][0]['content']) == len(sample)


def test_question_match_cannot_introduce_a_source_without_a_delivered_core(tmp_path):
    state, marked, _ = create(tmp_path, ['Ada Park accepted the North Hall residency.'], marks=(0,))
    store = SourceStore(state)
    unmarked = store.register('https://example.org/background')
    store.save_raw(unmarked, b'Ada Park discussed mentorship during her North Hall residency.', 'txt')
    store.read(unmarked)
    _, manifest = prepare_complete_sources(state, [marked, unmarked])
    assert {entry['source_id'] for entry in manifest['selected']} == {marked, unmarked}
    payload, selection = derive_input(state, manifest)
    assert [sample['raw_data_id'] for sample in payload['samples']] == [marked]
    assert [entry['source_id'] for entry in selection['selected']] == [marked]
    assert any(entry['source_id'] == unmarked for entry in selection['omitted'])


def test_marked_summary_opens_only_its_topic_and_keeps_turns_atomic(tmp_path):
    text = ['Ada Park discussed the North Hall residency and the audition.',
            '### Transcript',
            '00:05 Q: Why did Ada Park choose the North Hall residency?',
            '00:15 A: They offered her the rehearsal space she had asked for.',
            '00:35 Q: What did you hear back?',
            '00:42 A: She said she could start on Monday.',
            '01:00 Q: Switching topics, how was the football game?',
            '01:10 A: The home team won the cup.', '### Further reading',
            'Contact the football office to buy season tickets.']
    state, sid, _ = create(tmp_path, text, marks=(0,))
    _, complete = prepare_complete_sources(state, [sid])
    old_body, old = derive_input(state, legacy(complete))
    new, result = derive_input(state, complete)
    sample = new['samples'][0]['content']
    assert '\n\n'.join(text[2:6]) in sample
    assert all(x not in sample for x in text[6:])
    decision = next(d for d in result['allocation']['context_expansion']['decisions'] if d['reason']=='short_dialogue')
    assert [r['block'] for r in decision['ranges']] == [2,3,4,5] and decision['anchor']['block'] == 0
    cost = len(text[2])+len(text[3])+4
    tight, rec = derive_input(state, complete, max_chars=old['material_chars']+cost)
    assert tight['samples'][0]['content'] == old_body['samples'][0]['content']+GAP+'\n\n'.join(text[2:4])
    assert rec['material_chars'] == rec['max_material_chars']
    too_tight, _ = derive_input(state, complete, max_chars=old['material_chars']+len(text[2])+2)
    assert too_tight == old_body


def test_v1_replays_and_explicit_upgrade_reuses_frozen_exclusions(tmp_path):
    text = ['Ada Park discussed a North Hall residency.',
            '### Q&A', 'Q: How did Ada Park get the North Hall residency?',
            'A: Her mentor made the introduction.', 'Q: What happened afterward?',
            'A: She returned to the hall for a second audition.']
    state, sid, doc = create(tmp_path, text, marks=(0,))
    state.data['handoff_context_revision'] = FIRST_REVISION
    state.data['passage_reviews'] = {'x':dict(source_id=sid, version=doc['version'], block=3,
        start=0, end=len(text[3]), excluded_reason='About a different period.')}
    _, saved = prepare_complete_sources(state,[sid])
    original = derive_input(state,saved)
    assert saved['context_selection']['revision'] == FIRST_REVISION
    state.data['passage_reviews'] = {}
    upgraded = revised_manifest(state,saved)
    assert revised_manifest(state,saved,revision=FIRST_REVISION) == saved
    assert revised_manifest(state,upgraded) == upgraded and upgraded['parent_complete_id'] == saved['complete_id']
    assert upgraded['context_selection']['exclusions'] == saved['context_selection']['exclusions']
    assert derive_input(state,saved) == original
    body,_ = derive_input(state,upgraded)
    assert text[2] not in body['samples'][0]['content'] and text[3] not in body['samples'][0]['content']


def test_long_section_bridges_two_supported_actions_and_stops_at_a_new_topic(tmp_path):
    text = ['Ada Park accepted the North Hall residency on a condition.',
            'That condition depended on finding a rehearsal partner.',
            'Only after the partner signed could rehearsals start.',
            'Ada Park confirmed the residency had begun.',
            'Switching topics, the soccer coach explained the tournament.',
            'Ada Park returned to the North Hall residency.',
            'The offices kept running the shuttle service. '*105]
    state, sid, _ = create(tmp_path, text, marks=(0,3,5))
    _, complete = prepare_complete_sources(state,[sid])
    body, rec = derive_input(state,complete)
    assert '\n\n'.join(text[:4]) in body['samples'][0]['content']
    bridges = [d for d in rec['allocation']['context_expansion']['decisions']
               if d['reason']=='anchored_bridge' and d['status']=='retained']
    assert any(d['anchor']['block']==0 and d['end_anchor']['block']==3 for d in bridges)
    assert text[4] not in body['samples'][0]['content']
    assert not any(d['anchor']['block']==3 and d['end_anchor']['block']==5 for d in bridges)


def test_short_prose_preserves_incidental_text_but_stops_at_structured_footer(tmp_path):
    text = ['Ada Park announced the North Hall residency.',
            'The residency provided rehearsal space and mentorship.',
            'The room had blue walls.',
            'Her first contact helped set the residency dates and arranged the keys.',
            'That mentorship began in April.',
            'Media Contact: press@example.org',
            '### Other news', 'The train depot doubled its parking capacity']
    state, sid, _ = create(tmp_path, text, marks=(0,))
    _, complete = prepare_complete_sources(state, [sid])
    body, rec = derive_input(state, complete)
    assert '\n\n'.join(text[:5]) in body['samples'][0]['content']
    assert all(x not in body['samples'][0]['content'] for x in text[5:])
    assert any(d['reason'] == 'short_passage' and d['status'] == 'retained'
               for d in rec['allocation']['context_expansion']['decisions'])


def test_chinese_family_interview_retains_an_exchange_in_one_parser_block(tmp_path):
    task = dict(target_type='person', target_name='林静', query_text='林静照护家人的安排',
                key_words=['家庭照护', '轮班'], research_scope=dict(include='家庭照护和轮班'),
                catalog=dict(kind='person_event', person_name='林静', event_name='家庭照护'))
    text = ['林静讲述当时的家庭照护安排。', '### 访谈实录',
            '问：林静为什么选择轮班照护？\n答：周一要先去交接钥匙，之后由我接替。',
            '问：当时怎么商量的？\n答：我们坐下来，把日期写在了一张纸上。',
            '### 相关活动', '音乐会将在周六举行。']
    state, sid, _ = create(tmp_path, text, marks=(0,), task=task)
    _, complete = prepare_complete_sources(state, [sid])
    result, sel = derive_input(state, complete)
    assert '\n\n'.join(text[2:4]) in result['samples'][0]['content']
    assert text[-1] not in result['samples'][0]['content']
    assert any(d['reason'] == 'short_dialogue' and d['status'] == 'retained'
               for d in sel['allocation']['context_expansion']['decisions'])


def test_long_transcript_admits_its_anchored_exchange_without_the_whole_interview(tmp_path):
    text = ['Ada Park described the North Hall residency.', '### Transcript',
            'Q: What led Ada Park to the North Hall residency?', 'A: The director invited me.',
            'Q: What was the town concert like?', 'A: ' + 'A local band performed. ' * 185]
    state, sid, _ = create(tmp_path, text, marks=(0,))
    _, complete = prepare_complete_sources(state, [sid])
    body, selection = derive_input(state, complete)
    assert '\n\n'.join(text[2:4]) in body['samples'][0]['content']
    assert text[-1] not in body['samples'][0]['content']
    assert any([r['block'] for r in d.get('ranges', [])] == [2, 3] and d['status'] == 'retained'
               for d in selection['allocation']['context_expansion']['decisions'])


def test_location_metadata_does_not_make_prose_or_a_single_time_into_a_footer():
    from finmy.search.handoff_units import structural_boundary
    assert structural_boundary('Contact: +1 (234) 555-0190')
    assert structural_boundary('Media Contact: Ada Park Tel: 555-010-9900 Office Contact: Lin Wu Email: lw@example.org')
    assert structural_boundary('00:00 / 08:42')
    assert not structural_boundary('09:00')
    assert not structural_boundary('She emailed the press office before seeking approval.')
    assert not structural_boundary('Contact: the residency director wrote back and moved the rehearsal to Friday.')
    assert not structural_boundary('Media contact: the company answered via press@example.org')


def test_gap_limits_are_measured_between_the_two_original_locations():
    from finmy.search.handoff_units import readable_units

    for middle, fits in [(['That mattered.', 'It allowed rehearsals.'], True),
                         (['That mattered.'] * 3, False),
                         (['That mattered. ' * 90], False)]:
        lines = ['Ada Park began the residency.', *middle, 'The residency ended in May.']
        blocks = [dict(text=line) for line in lines]
        core = [(i, 0, len(lines[i])) for i in (0, len(lines) - 1)]
        units, _ = readable_units(blocks, dict.fromkeys(range(len(lines)), -1), {0},
                                  {'residency'}, {'park'}, core, [], dict.fromkeys(core))
        assert any(u.reason == 'anchored_bridge' for u in units) == fits


def test_workbench_upgrade_can_be_frozen_as_one_person_builder_input(tmp_path):
    import json
    from finmy.person_epg.input import freeze_search_input, validate_input
    from finmy.search.control import SearchController
    from finmy.search.handoff import assemble_sources

    scope = dict(TASK['research_scope'], include='Residency discussion', period='2020')
    task = dict(TASK, research_scope=scope, scope_confirmation={'scope_sha256': digest(scope)},
                catalog=dict(TASK['catalog'], person_id='P1', storyline_id='S1',
                             storyline_name='Public service', event_id='E1'))
    paragraphs = ['Ada Park discussed the North Hall residency.', '### Transcript',
                  'Q: How did Ada Park find the residency?', 'A: The director invited me.']
    state, sid, doc = create(tmp_path, paragraphs, marks=(0,), task=task)
    from finmy.search.review import record_checks
    ref = dict(source_id=sid, version=doc['version'], block=0, start=0, end=len(paragraphs[0]))
    record_checks(state, [dict(c, status='supported', source_ids=[sid], evidence=[ref],
                              detail='Ada Park discussed the residency in this synthetic transcript.')
                          for c in state.data['fact_checks']], mark_support=True)
    state.data['handoff_context_revision'] = FIRST_REVISION
    original = assemble_sources(state, [sid])
    original_dir = state.run_dir / 'handoffs' / state.data['handoff_revision']
    source = json.loads((original_dir / 'complete_material.json').read_text())
    controller = SearchController(tmp_path)
    successor = controller.reassemble('research', 90000, expand_context=True)
    bundle, _ = freeze_search_input(controller, 'research', confirmed=True)
    assert bundle['samples'] == successor['samples'] and validate_input(bundle)['event_id'] == 'E1'
    assert controller.inspect('research')['complete_material']['parent_complete_id'] == source['complete_id']
    assert json.loads((original_dir / 'builder_input.json').read_text()) == original
    assert paragraphs[-1] in bundle['samples'][0]['content']
