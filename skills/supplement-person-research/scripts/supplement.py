"""Prepare and audit a single private supplement. No network, promotion or model calls."""
import argparse
import csv
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import subprocess
import sys

SKILL = Path(__file__).resolve().parents[1]
PROJECT = SKILL.parents[1]
PLANNER = SKILL.parent / 'plan-person-research'
sys.path.insert(0, str(PROJECT))
sys.path.insert(0, str(PLANNER / 'scripts'))

from export_sources import export_sources, parse_sources
from finmy.dataset import DatasetCatalog, component, search_task, section, table_rows

# Project decision for the existing registry. Applies to both rounds and preparation.
EXCLUDED = {'PERSON-0001', 'PERSON-0005'}
FILES = ('research-plan.md', 'events.csv', 'sources.csv', 'README.md')
RESOURCES = (
    SKILL / 'SKILL.md',
    SKILL / 'assets/supplement-report-template.md',
    SKILL / 'references/launch-template.md',
    PLANNER / 'assets/research-plan-template.md',
    PLANNER / 'scripts/export_sources.py',
)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def fingerprint(data):
    return sha256(data).hexdigest()


def read_csv(data):
    return list(csv.DictReader(io.StringIO(data.decode('utf-8-sig'), newline='')))


def git(dataset, *args):
    return subprocess.check_output(['git', '-C', str(dataset), *args])


def snapshot(dataset, revision, person):
    require(re.fullmatch(r'PERSON-\d{4}', person) and person not in EXCLUDED,
            f'Invalid or excluded person ID: {person}')
    require(re.fullmatch(r'[a-f0-9]{40}', revision), 'Supply the full approved commit ID')
    require(Path(git(dataset, 'rev-parse', '--show-toplevel').decode().strip()) == dataset,
            'Expected the EPG-dataset top level')
    git(dataset, 'merge-base', '--is-ancestor', revision, 'refs/heads/main')

    def blob(relative):
        return git(dataset, 'cat-file', 'blob', f'{revision}:{relative.as_posix()}')

    registry = Path('person-epg/people.csv')
    matches = [row for row in read_csv(blob(registry)) if row['person_id'] == person]
    require(len(matches) == 1, 'Expected one registered person')
    row = matches[0]
    require([r for r in read_csv((dataset / registry).read_bytes()) if r['person_id'] == person] == matches,
            'Registry entry changed since the approved baseline')
    plan = Path(row['research_plan'])
    require(len(plan.parts) == 2 and plan.name == 'research-plan.md', 'Invalid person plan path')
    folder = registry.parent / component(plan.parts[0])
    files = {folder / name: blob(folder / name) for name in FILES}
    for path, data in files.items():
        source = dataset / path
        require(source.resolve() == source and source.read_bytes() == data,
                f'Live file differs from baseline or is redirected: {path}')
    registry_copy = io.StringIO()
    writer = csv.DictWriter(registry_copy, fieldnames=row.keys(), lineterminator='\n')
    writer.writeheader()
    writer.writerow(row)
    files[registry] = registry_copy.getvalue().encode()
    for resource in RESOURCES:
        files[resource.relative_to(PROJECT)] = resource.read_bytes()
    assignment = dict(person_id=person, name=row['name'], coverage=row['coverage'],
                      revision=revision, directory=folder.as_posix(),
                      sha256={str(k): fingerprint(v) for k, v in files.items()})
    files[Path('assignment.json')] = (json.dumps(assignment, ensure_ascii=False, indent=2) + '\n').encode()
    return folder, files


def prepare(work, folder, files, person):
    work.mkdir(parents=True, exist_ok=False, mode=0o700)
    for path, data in files.items():
        target = work / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    export_sources(work / folder / 'research-plan.md', check=True)
    rows = DatasetCatalog(work).events(person)
    for row in rows:
        (work / folder / component(row['storyline_name']) / component(row['event_name'])).mkdir(
            parents=True, exist_ok=True)
    return dict(workspace=str(work), events=len(rows))


def report_rows(work, filename, expected):
    path = work / filename
    text = path.read_text(encoding='utf-8-sig')
    require(re.findall(r'^Status: (.+)$', text, re.M) == ['complete'],
            f'{filename}: finish partial work before advancing')
    lines = list(table_rows(section(text, 2, 'Event coverage')))
    require(lines and lines[0][0] == 'Event ID', f'{filename}: use the report template')
    result = {}
    for row in lines[1:]:
        require(len(row) == 3 and row[0] not in result and row[2], f'{filename}: invalid coverage row')
        require(row[1] in ('keep', 'enrich', 'refer', 'add'), f'{filename}: unknown disposition')
        result[row[0]] = row[1]
    require(set(result) == set(expected), f'{filename}: incomplete or extra event IDs')
    for title in ('Evidence and changes', 'Coverage and outstanding decisions', 'Handoff'):
        require(section(text, 2, title), f'{filename}: empty {title}')
    return result


def event_section(plan, eid):
    return section(plan, 3, re.escape(eid) + r'\s*[·—:]\s*.+')


def catalog_table(plan, title, size):
    entries = list(table_rows(section(plan, 2, title)))[1:]
    require(entries and all(len(r) == size for r in entries), f'Invalid table: {title}')
    table = {r[0]: r for r in entries}
    require(len(table) == len(entries), f'Duplicate IDs in {title}')
    return table


def check_template(plan):
    template = (PLANNER / 'assets/research-plan-template.md').read_text(encoding='utf-8')
    titles = re.findall(r'^## (.+)$', template, re.M)
    require(re.findall(r'^## (.+)$', plan, re.M) == titles, 'Preserve the seven template sections')
    for title in (titles[1], titles[2], titles[5]):
        original, candidate = (next(table_rows(section(t, 2, re.escape(title))), None)
                               for t in (template, plan))
        require(candidate == original, f'Preserve table header: {title}')


def check_handoff(old_plan, plan, old_count, added):
    title = r'7\.\s*Handoff after confirmation'
    old, new = (section(text, 2, title) for text in (old_plan, plan))
    # A pending catalog total can go stale. Do not edit confirmations or historical counts.
    total = f'All {old_count} events '
    if (added and old.startswith('Pending confirmation') and not list(table_rows(old))
            and old.count(total) == 1 and re.search(
                re.escape(total) + r'(?:have finalized catalog IDs|are eligible for selection)', old)):
        require(new != old, 'Remove stale event total in pending handoff')
        old = old.replace(total, 'All events ')
    require(new == old, 'Protected section: handoff')


def check_description(desc, eid, sid, name):
    primary = desc.split('#### ', 1)[0].strip()
    require(primary in (f'**Primary storyline:** {sid}{sep}{name}{end}'
                        for sep in (' · ', ' ') for end in ('', '.')),
            f'{eid}: primary storyline mismatch')
    headings = ['Event overview', 'Connection to the person', 'Research scope', 'Further research']
    require(re.findall(r'^#{4,}\s+(.+)$', desc, re.M) == headings,
            f'{eid}: use the four event headings in template order')
    for title in headings[:2]:
        require(section(desc, 4, title), f'{eid}: empty {title}')
    for title, fields in (
        ('Research scope', ('Activity period', 'Included', 'Excluded and related events')),
        ('Further research', ('Questions', 'Search leads', 'Open issues and decisions')),
    ):
        lines = [s.strip() for s in section(desc, 4, title).splitlines() if s.strip()]
        require(len(lines) == len(fields) and all(
            re.fullmatch(r'- \*\*' + label + r'(?::\*\*|\*\*:?)\s+\S.*', line)
            for label, line in zip(fields, lines)),
            f'{eid}: {title} must contain exactly these populated fields in order: {", ".join(fields)}')


def check_main_sources(eid, cell, desc, leads):
    def references(text):
        ids = set(re.findall(r'\bSRC-?\d+\b', text))
        # Older plans use both SRC01–SRC03 and SRC-01–03. Search needs explicit IDs.
        for match in re.finditer(r'\b(SRC-?)(\d+)\s*(?:[–—-]|to|through)\s*(?:SRC-?)?(\d+)\b', text):
            prefix, start, end = match.groups()
            require(0 <= int(end) - int(start) < len(leads),
                    f'{eid}: check source range {match[0]} and cite each ID explicitly in the event')
            ids.update(prefix + str(i).zfill(len(start)) for i in range(int(start), int(end) + 1))
        return ids

    main = references(cell)
    require(main and main <= leads,
            f'{eid}: main source missing from the event handoff {sorted(main - leads)}')
    for title in ('Event overview', 'Connection to the person'):
        missing = references(section(desc, 4, title)) - main
        require(not missing, f'{eid}: Main sources missing citations from {title}: {sorted(missing)}')


def check_tree(layout, rows, names, directory):
    expected = {sid: (sid, story[1]) for sid, story in names.items()}
    expected.update({r['event_id']: (r['storyline_id'], r['event_name']) for r in rows})
    current, paths = None, {}
    for line in layout.splitlines():
        match = re.search(r'/\s*#\s*(PERSON-\d{4}-[SE]\d{4})\s*$', line)
        if not match:
            continue
        key = match[1]
        require(key not in paths, f'{key}: duplicate directory tree entry')
        if '-S' in key:
            current = key
        paths[key] = (current, re.sub(r'^.*?─+ ', '', line[:match.start()]).strip())
    wrong = {k for k in expected.keys() | paths.keys() if expected.get(k) != paths.get(k)}
    require(not wrong, f'Check directory tree names and parents: {sorted(wrong)}')
    actual = {p.name for p in directory.iterdir() if p.is_dir()}
    require(actual == {story[1] for story in names.values()}, 'Unexpected or missing storyline directory')
    for sid, story in names.items():
        root = directory / component(story[1])
        actual = {p.name for p in root.iterdir() if p.is_dir()}
        expected_names = {r['event_name'] for r in rows if r['storyline_id'] == sid}
        require(actual == expected_names, f'{sid}: unexpected or missing event directory')


def check_source_checks(report, old_plan, plan):
    old = {r['source_id']: r for r in parse_sources(old_plan)}
    new = {r['source_id']: r for r in parse_sources(plan)}
    needed = {k for k, row in new.items() if old.get(k) != row}
    rows = list(table_rows(section(report, 2, 'Source checks')))
    require(rows and rows[0] == ['Source ID', 'Round 2 access', 'Passage or obstacle'],
            'Use the Source checks table in the report template')
    checks = {}
    for row in rows[1:]:
        require(len(row) == 3 and row[0] in new and row[0] not in checks and row[2],
                f'Invalid or duplicate source check: {row}')
        require(row[1] in ('reopened', 'first_read', 'lead_only', 'unavailable'),
                f'{row[0]}: unknown second-round access status')
        checks[row[0]] = row[1]
    missing = needed - checks.keys()
    require(not missing, f'Missing round-two source checks: {sorted(missing)}')
    # These are the worker's statements. Only the supervisor can reconcile browser receipts.
    return {k: v for k, v in checks.items() if v != 'reopened'}


def check_candidate(work, folder, files, person, old_rows):
    catalog = DatasetCatalog(work)
    rows = catalog.events(person)
    by_id = {r['event_id']: r for r in rows}
    for eid, old in old_rows.items():
        require(by_id.get(eid) == old, f'{eid}: preserve the existing progress row')
    added = set(by_id) - set(old_rows)
    last = max(int(eid[-4:]) for eid in old_rows)
    require(added == {f'{person}-E{last+i:04d}' for i in range(1, len(added)+1)},
            'New event IDs must follow the previous maximum')
    for eid in added:
        row = by_id[eid]
        require(row['status'] == 'planned' and all(row[k] == '' for k in
                ('owner', 'epg_path', 'gantt_path', 'review_path', 'notes')),
                f'{eid}: new rows must be planned and unassigned')

    relative = folder / 'research-plan.md'
    old_plan = files[relative].decode('utf-8-sig')
    plan = (work / relative).read_text(encoding='utf-8-sig')
    check_template(plan)
    scope = r'1\.\s*person and research scope'
    require(section(plan, 2, scope) == section(old_plan, 2, scope), 'Protected section: person')
    check_handoff(old_plan, plan, len(old_rows), added)
    export_sources(work / relative, check=True)
    sources = {s['source_id']: s['url'] for s in parse_sources(plan)}
    for src in parse_sources(old_plan):
        require(sources.get(src['source_id']) == src['url'], f"Removed or reassigned {src['source_id']}")
    require(set(re.findall(r'\bSRC-?\d+\b', plan)) <= sources.keys(), 'Unindexed source ID')

    stories = r'2\.\s*storyline catalog'
    names = catalog_table(plan, stories, 3)
    for sid, story in catalog_table(old_plan, stories, 3).items():
        require(sid in names and names[sid][1] == story[1], f'Lost or renamed storyline {sid}')
    master = catalog_table(plan, r'3\.\s*event master table', 7)
    layout = section(section(plan, 2, r'3\.\s*event master table'), 3, 'Directory layout')
    check_tree(layout, rows, names, work / folder)
    descriptions = section(plan, 2, r'4\.\s*event research descriptions')
    headings = re.findall(r'^###\s+(\S+?)\s*[·—:]\s*(.+)$', descriptions, re.M)
    require(master.keys() == by_id.keys() and sorted(headings) ==
            sorted((eid, r['event_name']) for eid, r in by_id.items()),
            'Event table, headings and events.csv disagree')
    require(names.keys() == {r['storyline_id'] for r in rows}, 'Storyline catalog mismatch')
    changed = []
    for eid, row in by_id.items():
        sid = row['storyline_id']
        entry = master[eid]
        require(entry[1:4] == [sid, row['event_name'], row['period']] and
                entry[5] == 'Public-source support' and names[sid][1] == row['storyline_name'],
                f'{eid}: check name, period, source support and storyline')
        original = event_section(old_plan, eid) if eid in old_rows else None
        desc = event_section(plan, eid)
        check_description(desc, eid, sid, row['storyline_name'])
        if original is not None:
            require(section(original, 4, 'Research scope') == section(desc, 4, 'Research scope'),
                    f'{eid}: report scope changes separately')
            if original != desc:
                changed.append(eid)
        selection = catalog.select(eid, person)
        leads = {s['id'] for s in selection['source_leads']}
        check_main_sources(eid, entry[6], desc, leads)
        require((work / selection['event_dir']).is_dir(), f'{eid}: event directory missing')
        search_task(selection, period=selection['period'], include=selection['scope_include'],
                    exclude=selection['scope_exclude'])
    return dict(events=len(rows), added=sorted(added), changed_descriptions=changed, sources=len(sources))


def check_plan(work, folder, files, person, old_rows):
    result = check_candidate(work, folder, files, person, old_rows)
    added = set(result['added'])
    statuses = report_rows(work, 'supplement-report.md', old_rows.keys() | added)
    require(added == {k for k, v in statuses.items() if v == 'add'}, 'Report new events with add')
    require(all(statuses[k] != 'keep' for k in result['changed_descriptions']), 'Explain changed descriptions')
    plan = folder / 'research-plan.md'
    result['source_followup'] = check_source_checks(
        (work / 'supplement-report.md').read_text(encoding='utf-8-sig'),
        files[plan].decode('utf-8-sig'), (work / plan).read_text(encoding='utf-8-sig'))
    return result


def run(stage, dataset, revision, root, person):
    dataset, root = dataset.resolve(), root.resolve()
    require(not root.is_relative_to(dataset) and not root.is_relative_to(PROJECT),
            'Use a private batch directory outside both repositories')
    folder, files = snapshot(dataset, revision, person)
    work = root / person
    if stage == 'prepare':
        return prepare(work, folder, files, person)

    require(work.is_dir() and not work.is_symlink() and not any(p.is_symlink() for p in work.rglob('*')),
            'Missing workspace or unexpected symlink')
    mutable = {folder / name for name in FILES if name != 'README.md'} if stage == 'round2' else set()
    for path, data in files.items():
        if path not in mutable:
            require((work / path).read_bytes() == data, f'Protected input changed: {path}')
    old = {r['event_id']: r for r in read_csv(files[folder / 'events.csv'])}
    first = report_rows(work, 'findings.md', old)
    require('add' not in first.values(), 'List new proposals separately in round one')
    # Store the round boundary outside the worker's directory.
    receipt = root / (person + '.round1.sha256')
    stamp = fingerprint((work / 'findings.md').read_bytes()) + '\n'
    if stage == 'round1' and not receipt.exists():
        with receipt.open('x', encoding='ascii') as output:
            output.write(stamp)
    require(receipt.read_text(encoding='ascii') == stamp, 'Missing or changed round-one findings')
    if stage == 'round1':
        return dict(screened=len(first))
    return check_plan(work, folder, files, person, old)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stage', choices=['prepare', 'round1', 'round2'])
    parser.add_argument('--dataset', type=Path, required=True)
    parser.add_argument('--revision', required=True)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--person', required=True)
    args = parser.parse_args()
    try:
        result = run(**vars(args))
    except (OSError, ValueError, KeyError, csv.Error, subprocess.CalledProcessError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
