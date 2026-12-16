"""Exercise the two round boundaries with one fictional registry and no external services."""
import importlib.util
from pathlib import Path
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'skills/supplement-person-research/scripts/supplement.py'
spec = importlib.util.spec_from_file_location('supplement', SCRIPT)
tool = importlib.util.module_from_spec(spec)
original_path = sys.path[:]
try:
    spec.loader.exec_module(tool)
finally:
    sys.path[:] = original_path

PID = 'PERSON-9999'
EID = PID + '-E0001'
SID = PID + '-S0001'
REV = 'a' * 40
FOLDER = Path('person-epg/Example')
REGISTRY = '''person_id,name,research_plan,coverage
PERSON-0001,Other,Other/research-plan.md,2000
PERSON-9999,Example,Example/research-plan.md,2000
'''
EVENTS = f'''person_id,storyline_id,storyline_name,event_id,event_name,period,status,owner,epg_path,gantt_path,review_path,notes
{PID},{SID},Work,{EID},Offer,2000,planned,Ada,,,,
'''
ROW = f'| {EID} | {SID} | Offer | 2000 | Appointment | Public-source support | SRC-01 |'
BODY = f'''### {EID} · Offer

**Primary storyline:** {SID} · Work

#### Event overview
An offer was made [SRC-01].

#### Connection to the person
The candidate was named [SRC-01].

#### Research scope
- **Activity period:** 2000
- **Included:** Appointment
- **Excluded and related events:** Later service

#### Further research
- **Questions:** Was there an acceptance?
- **Search leads:** SRC-01.
- **Open issues and decisions:** Date unknown.
'''
PLAN = f'''# Example

## 1. person and research scope
| person_id | {PID} |

## 2. storyline catalog
| storyline_id | Name | Meaning and boundary |
| {SID} | Work | Appointments |

## 3. event master table
| event_id | storyline_id | Event name | Relevant period | Scope overview | Support status | Main sources |
{ROW}

### Directory layout
Work/  # {SID}
  Offer/  # {EID}

## 4. event research descriptions
{BODY}
## 5. Coverage and matters awaiting confirmation
Pending.

## 6. Source index
| Source ID | Original title and link | Publisher and publication date | Actual reading and locator | Supported judgment |
| --- | --- | --- | --- | --- |
| SRC-01 | [Notice](https://example.org/notice) | 2000 | p. 1 | Offer |

## 7. Handoff after confirmation
Pending.
'''
REPORT = f'''Status: complete

## Event coverage
| Event ID | Disposition | Detail |
| {EID} | keep | No acceptance yet. |

## Evidence and changes
Checked notice at p. 1.
## Source checks
| Source ID | Round 2 access | Passage or obstacle |
| --- | --- | --- |
## Coverage and outstanding decisions
The nomination does not establish acceptance.
## Handoff
One open question.
'''


@pytest.fixture
def assignment(tmp_path, monkeypatch):
    dataset = tmp_path / 'dataset'
    directory = dataset / FOLDER
    directory.mkdir(parents=True)
    (directory.parent / 'people.csv').write_text(REGISTRY)
    (directory / 'research-plan.md').write_text(PLAN)
    (directory / 'README.md').write_text('Example')
    (directory / 'events.csv').write_text(EVENTS)
    tool.export_sources(directory / 'research-plan.md')
    baseline = {str(p.relative_to(dataset)): p.read_bytes() for p in dataset.rglob('*') if p.is_file()}

    def read_only_git(root, *args):
        assert root == dataset
        if args == ('rev-parse', '--show-toplevel'):
            return str(root).encode()
        if args == ('merge-base', '--is-ancestor', REV, 'refs/heads/main'):
            return b''
        assert args[:2] == ('cat-file', 'blob') and args[2].startswith(REV + ':')
        return baseline[args[2].split(':', 1)[1]]

    monkeypatch.setattr(tool, 'git', read_only_git)
    batch = tmp_path / 'private'
    args = dataset, REV, batch, PID
    tool.run('prepare', *args)
    work = batch / PID
    (work / 'findings.md').write_text(REPORT)
    return args, work


@pytest.mark.parametrize('person', ['PERSON-0001', 'PERSON-0005', '../PERSON-9999'])
@pytest.mark.parametrize('stage', ['prepare', 'round1', 'round2'])
def test_exclusions_are_checked_before_reading(tmp_path, person, stage):
    with pytest.raises(ValueError, match='excluded'):
        tool.run(stage, tmp_path / 'unavailable', REV, tmp_path / 'private', person)


def test_isolation_and_resume(assignment):
    args, work = assignment
    assert len(tool.DatasetCatalog(work).people()) == 1
    assert not (work / '.git').exists()
    with pytest.raises(FileExistsError):
        tool.run('prepare', *args)
    tool.run('round1', *args)
    (work / 'findings.md').write_text(REPORT + 'Altered.')
    with pytest.raises(ValueError, match='findings'):
        tool.run('round2', *args)


def test_round_one_and_live_drift(assignment):
    args, work = assignment
    (work / FOLDER / 'research-plan.md').write_text(PLAN + 'Early change')
    with pytest.raises(ValueError, match='Protected'):
        tool.run('round1', *args)
    (args[0] / FOLDER / 'events.csv').write_text(EVENTS.replace('Ada', 'Amy'))
    with pytest.raises(ValueError, match='Live file differs'):
        tool.run('round1', *args)


def test_unchanged_and_added_event(assignment):
    args, work = assignment
    folder = work / FOLDER
    tool.run('round1', *args)
    report = work / 'supplement-report.md'
    report.write_text(REPORT)
    assert tool.run('round2', *args)['added'] == []

    new = PID + '-E0002'

    def second(text):
        return text.replace(EID, new).replace('Offer', 'Other')

    plan = PLAN.replace(ROW, ROW + '\n' + second(ROW)).replace(BODY, BODY + second(BODY))
    plan = plan.replace(f'Offer/  # {EID}', f'Offer/  # {EID}\n  Other/  # {new}')
    (folder / 'research-plan.md').write_text(plan)
    (folder / 'events.csv').write_text(EVENTS + second(EVENTS.splitlines()[1]).replace('Ada', '') + '\n')
    (folder / 'Work/Other').mkdir()
    report.write_text(REPORT.replace('## Evidence', f'| {new} | add | Separate offer. |\n\n## Evidence'))
    assert tool.run('round2', *args)['added'] == [new]
    assert (args[0] / FOLDER / 'research-plan.md').read_text() == PLAN


@pytest.mark.parametrize('filename,old,new,reason', [
    ('events.csv', 'Ada', 'Amy', 'progress row'),
    ('research-plan.md', 'Pending.', 'Confirmed.', 'Protected section'),
    ('research-plan.md', 'Later service', 'Different scope', 'scope changes'),
    ('research-plan.md', 'example.org/notice', 'example.org/replaced', 'reassigned'),
    ('research-plan.md', 'An offer was made', 'Undocumented SRC-02', 'Unindexed'),
    ('research-plan.md', 'Was there an acceptance?', 'When did they decide?', 'Explain changed'),
    ('sources.csv', 'Notice', 'New', 'stale'),
])
def test_protected_changes(assignment, filename, old, new, reason):
    args, work = assignment
    tool.run('round1', *args)
    (work / 'supplement-report.md').write_text(REPORT)
    file = work / FOLDER / filename
    file.write_text(file.read_text().replace(old, new))
    if 'reassigned' in reason:
        tool.export_sources(file)
    with pytest.raises(ValueError, match=reason):
        tool.run('round2', *args)


@pytest.mark.parametrize('claim', ['An offer was made', 'The candidate was named'])
def test_sync_existing_event_main_sources(assignment, claim):
    args, work = assignment
    tool.run('round1', *args)
    plan = work / FOLDER / 'research-plan.md'
    text = PLAN.replace('## 7.', '| SRC-02 | [Reply](https://example.org/reply) | 2000 | p. 2 | Reply |\n\n## 7.')
    text = text.replace('Search leads:** SRC-01.', 'Search leads:** SRC-01, SRC-02.')
    plan.write_text(text)
    tool.export_sources(plan)
    checks = '| SRC-02 | reopened | Page 2 |\n'
    (work / 'supplement-report.md').write_text(
        REPORT.replace('keep', 'enrich').replace('## Coverage', checks + '## Coverage'))
    # A search lead alone does not require a new main source.
    tool.run('round2', *args)
    text = text.replace(claim + ' [SRC-01]', claim + ' [SRC-01, SRC-02]')
    plan.write_text(text)
    with pytest.raises(ValueError, match=EID + '.*Main sources.*SRC-02'):
        tool.run('round2', *args)
    plan.write_text(text.replace(ROW, ROW.replace('SRC-01', 'SRC-01, SRC-02')))
    assert tool.run('round2', *args)['changed_descriptions'] == [EID]


@pytest.mark.parametrize('span', ['SRC-01–SRC-03', 'SRC-01–03', 'SRC-01 through SRC-03'])
def test_check_middle_source_in_range(span):
    desc = BODY.replace('made [SRC-01]', f'made [{span}]')
    leads = {'SRC-01', 'SRC-02', 'SRC-03'}
    with pytest.raises(ValueError, match='Main sources.*SRC-02'):
        tool.check_main_sources(EID, 'SRC-01, SRC-03', desc, leads)
    tool.check_main_sources(EID, 'SRC-01, SRC-02, SRC-03', desc, leads)
    with pytest.raises(ValueError, match='range'):
        tool.check_main_sources(EID, span, desc, leads - {'SRC-02'})


def test_incomplete_report_does_not_lock_first_round(assignment):
    args, work = assignment
    (work / 'findings.md').write_text(REPORT.replace('complete', 'partial'))
    with pytest.raises(ValueError, match='partial'):
        tool.run('round1', *args)
    (work / 'findings.md').write_text(REPORT)
    assert tool.run('round1', *args)['screened'] == 1


def test_reported_enrichment(assignment):
    args, work = assignment
    tool.run('round1', *args)
    plan = work / FOLDER / 'research-plan.md'
    plan.write_text(PLAN.replace('Was there an acceptance?', 'Who could accept or decline?'))
    (work / 'supplement-report.md').write_text(REPORT.replace('keep', 'enrich'))
    assert tool.run('round2', *args)['changed_descriptions'] == [EID]
    plan.write_text(plan.read_text().replace(f'Offer/  # {EID}', 'Different/'))
    with pytest.raises(ValueError, match='directory tree'):
        tool.run('round2', *args)


@pytest.mark.parametrize('old,new,reason', [
    ('Date unknown.', 'Date unknown.\n- **Supplemental research:** More?', 'Further research'),
    ('Date unknown.', ' ', 'Further research'),
    ('Open issues and decisions', 'Questions', 'Further research'),
    ('- **Search leads:** SRC-01.', '', 'Further research'),
    ('#### Research scope', '#### Context\nNotes.\n#### Research scope', 'four event headings'),
    ('## 5.', '## 4b. Research notes\n## 5.', 'seven template'),
    ('Scope overview', 'Scope', 'table header'),
    (f'{SID} · Work', 'PERSON-9999-S0002 · Work', 'primary storyline'),
    (f'Offer/  # {EID}', f'Offer/  # {EID}\n  Offer/  # {EID}', 'duplicate directory tree'),
])
def test_format_drift(assignment, old, new, reason):
    args, work = assignment
    tool.run('round1', *args)
    (work / FOLDER / 'research-plan.md').write_text(PLAN.replace(old, new))
    (work / 'supplement-report.md').write_text(REPORT.replace('keep', 'enrich'))
    with pytest.raises(ValueError, match=reason):
        tool.run('round2', *args)


def test_existing_punctuation_and_misplaced_event(tmp_path):
    desc = BODY.split('\n', 1)[1].replace(' · ', ' ').replace('Questions:**', 'Questions**:')
    tool.check_description(desc, EID, SID, 'Work')
    tool.check_description(desc.replace('Work', 'Work.').replace('Included:**', 'Included**'), EID, SID, 'Work')
    other = PID + '-S0002'
    layout = f'Work/  # {SID}\nSchool/  # {other}\n  Offer/  # {EID}'
    with pytest.raises(ValueError, match=EID):
        tool.check_tree(layout, tool.read_csv(EVENTS.encode()), {SID: [SID, 'Work'], other: [other, 'School']}, tmp_path)


def test_unlisted_directory(assignment):
    args, work = assignment
    tool.run('round1', *args)
    (work / 'supplement-report.md').write_text(REPORT)
    (work / FOLDER / 'Work/Unlisted').mkdir()
    with pytest.raises(ValueError, match='event directory'):
        tool.run('round2', *args)


def test_only_a_pending_catalog_total_can_be_removed():
    old = PLAN.removesuffix('Pending.\n') + 'Pending confirmation. All 19 events have finalized catalog IDs and prepared directories.'
    fixed = old.replace('All 19 events', 'All events')
    tool.check_handoff(old, fixed, 19, {EID})
    with pytest.raises(ValueError, match='stale'):
        tool.check_handoff(old, old, 19, {EID})
    with pytest.raises(ValueError, match='Protected'):
        tool.check_handoff(old, fixed + ' Confirmed.', 19, {EID})
    with pytest.raises(ValueError, match='Protected'):
        tool.check_handoff(old + '\n| Confirmed event IDs |', fixed + '\n| Confirmed event IDs |', 19, {EID})


def test_new_and_revised_sources_need_explicit_checks(assignment):
    args, work = assignment
    tool.run('round1', *args)
    plan = work / FOLDER / 'research-plan.md'
    plan.write_text(PLAN.replace('p. 1', 'page 1').replace(
        '## 7.', '| SRC-02 | [Reply](https://example.org/reply) | 2000 | Link only | Lead |\n\n## 7.'))
    tool.export_sources(plan)
    report = work / 'supplement-report.md'
    report.write_text(REPORT)
    with pytest.raises(ValueError, match='SRC-01.*SRC-02'):
        tool.run('round2', *args)
    checks = '| SRC-01 | reopened | Page 1 |\n| SRC-02 | unavailable | No accessible text |\n'
    report.write_text(REPORT.replace('## Coverage', checks + '## Coverage'))
    assert tool.run('round2', *args)['source_followup'] == {'SRC-02': 'unavailable'}
    for invalid in (checks * 2, checks.replace('reopened', 'verified'), checks.replace('SRC-02', 'SRC-03')):
        report.write_text(REPORT.replace('## Coverage', invalid + '## Coverage'))
        with pytest.raises(ValueError):
            tool.run('round2', *args)
