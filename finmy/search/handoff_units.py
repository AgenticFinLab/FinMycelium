"""Bounded reading units assembled from a frozen source's original block coordinates."""
from collections import Counter
from dataclasses import dataclass
from itertools import groupby
import re

from .budget import refers_to_previous, tokens
from .evidence import closed_sentences
from .topic import WEAK


# A short chapter may be embedded in a book or a long interview. Measure its
# own rendered paragraphs, including separators, independently of document size.
MAX_UNIT_CHARS = 4096
MAX_BRIDGE_CHARS = 1200
MAX_BRIDGE_BLOCKS = 2
FORMAT_HEADING = re.compile(
    r'(?:(?:full |interview )?transcript|interview|q\s*&\s*a|questions and answers|'
    r'(?:full |original )?(?:text|statement)|正文|全文|声明全文|问答|(?:采访|访谈|对话|文字)实录)', re.I)
TURN = re.compile(
    r'^\s*(?:\[?\d{1,2}:\d{2}(?::\d{2})?\]?\s+)?'
    r'(?P<speaker>[QA](?=\.)|[\w\u2019\x27-]+(?:[ \t]+[\w\u2019\x27-]+){0,3})'
    r'\s*(?:[:：]|(?<=[QA])\.)\s*(?P<speech>\S.*)$', re.S)
TOPIC_CHANGE = re.compile(
    r'^(?:switching (?:topics|gears)|changing the subject|(?:on|turning to) (?:an? )?(?:unrelated|different|separate) '
    r'(?:subject|topic|matter)|(?:next|another) topic\b|换个话题|另一个话题|转到另一个话题)', re.I)
CONNECTIVE = re.compile(
    r'^(?:because|unless|provided (?:that|however)|subject to|in response|as a result|'
    r'only (?:if|after|when)|under (?:this|the) (?:agreement|condition)|'
    r'according to|in reply|the following (?:day|week))\b|^(?:由于|除非|为此|作为回应|前提是|按照这一|随后|次日)', re.I)
ASIDE = re.compile(r'^(?:unrelated\b|off[- ]topic\b|题外|无关(?:事项|主题|业务))', re.I)
GENERIC_WORDS = WEAK | set('his her our him us its said says new other one two year years also'.split())
PLAYER_CLOCK = re.compile(r'\d{1,2}:\d{2}(?::\d{2})?\s*(?:/|\s)\s*\d{1,2}:\d{2}(?::\d{2})?')
CHANNEL = r'(?:phone|tel(?:ephone)?|e-?mail|电话|联系电话|电子邮箱)'
CONTACT_LABEL = rf'(?:(?:\w+[ -]){{0,2}}contacts?|联系人|联系方式|{CHANNEL})\s*[:：]\s*'
CONTACT_VALUE = r'(?:[\w.+%-]+@[\w.-]+\.\w+|\+?\(?\d[\d ().-]{5,}\d)'
# Each field must consist of a value, optionally preceded by a name and a
# labelled channel. A sentence containing a publisher, email or number stays prose.
CONTACT_ROW = re.compile(
    rf'(?:{CONTACT_LABEL}(?:(?:[\w.\x27\u2019-]+\s+){{1,4}}{CHANNEL}\s*[:：]\s*)?'
    rf'{CONTACT_VALUE}[\s,.;；。]*)+', re.I)


@dataclass(frozen=True)
class Unit:
    spans: tuple
    anchor: tuple
    reason: str
    priority: int
    end_anchor: tuple | None = None


def structural_boundary(text):
    text = text.strip()
    turn = TURN.match(text)
    return bool(TOPIC_CHANGE.match(turn['speech'] if turn else text) or PLAYER_CLOCK.fullmatch(text)
                or (len(text) <= 240 and CONTACT_ROW.fullmatch(text)))


def block_runs(sections, blocks):
    # A colon in an isolated document label does not start an interview.
    indexes = enumerate(sorted(sections))
    for _, entries in groupby(indexes, lambda item: (item[1] - item[0], sections[item[1]])):
        prose = []
        for tagged, part in groupby((b for _, b in entries), lambda b: bool(TURN.match(blocks[b]['text']))):
            run = list(part)
            pairs = paired_turns(blocks, run) if tagged else {}
            if pairs:
                if prose:
                    yield prose, {}
                    prose = []
                yield run, pairs
            else:
                prose.extend(run)
        if prose:
            yield prose, {}


def paired_turns(blocks, run):
    """Map known Q/A turns to complete exchanges. An empty tuple means an orphan."""
    # A plain-text or PDF parser can put both voices in one paragraph. A full
    # exchange can span several blocks, but a delivered block keeps its offsets.
    turns, turn_blocks = [], []
    for b in run:
        for line in blocks[b]['text'].splitlines():
            turn = TURN.match(line)
            if turn:
                turns.append(turn)
                turn_blocks.append(b)
    speakers = [m['speaker'].casefold() if m else '' for m in turns]
    distinct = set(speakers)
    if '' in distinct:
        return {}
    if len(distinct) < 2:
        declared = distinct & {'q', 'a', 'question', 'answer', '问', '答', '提问', '回答'}
        return dict.fromkeys(run, ()) if declared else {}
    hosts = Counter(s for s, m in zip(speakers, turns)
                    if s not in ('a', 'answer', '答', '回答') and re.search(r'[?？]', m['speech']))
    explicit = {'q', 'question', 'interviewer', 'host', '问', '提问', '主持人', '记者'} & distinct
    if not explicit and not hosts:
        return {}
    host = explicit or {hosts.most_common(1)[0][0]}
    pairs = dict.fromkeys(run, ())
    start = 0
    while start < len(turns):
        if speakers[start] not in host:
            start += 1
            continue
        end = start + 1
        while end < len(turns) and speakers[end] in host:
            end += 1
        answer = end
        while end < len(turns) and speakers[end] not in host:
            end += 1
        if end > answer:
            included = tuple(dict.fromkeys(turn_blocks[start:end]))
            # An exchange cut through the middle of a parser block can expose
            # a dangling question. The complete short dialogue is handled below.
            if ((start and turn_blocks[start - 1] == included[0]) or
                    (end < len(turns) and turn_blocks[end] == included[-1])):
                start = end
                continue
            group = tuple((b, 0, len(blocks[b]['text'])) for b in included)
            if group_size(group) <= MAX_UNIT_CHARS:
                pairs.update(dict.fromkeys(included, group))
        start = end
    if (any(not pair for pair in pairs.values()) and speakers[0] in host and speakers[-1] not in host
            and len(turns) != len(run)):
        whole = tuple((b, 0, len(blocks[b]['text'])) for b in run)
        if group_size(whole) <= MAX_UNIT_CHARS:
            for b, pair in pairs.items():
                if not pair:
                    pairs[b] = whole
    return pairs


def group_size(spans):
    return sum(z - a for _, a, z in spans) + 2 * (len(spans) - 1)


def prose_parts(text):
    """Check unfinished tails and labels too; the parser may omit final punctuation."""
    cursor = 0
    for start, end in closed_sentences(text):
        if text[cursor:start].strip():
            yield cursor, start
        yield start, end
        cursor = end
    if text[cursor:].strip():
        yield cursor, len(text)


def readable_units(blocks, sections, named, topic_terms, name_terms, core, blocked, questions):
    """Use verified anchors once. A selected addition never seeds another unit."""
    units, exchanges, run_ids = [], {}, {}
    by_block = {}
    for anchor in core:
        by_block.setdefault(anchor[0], []).append(anchor)
    rejected_blocks = {r['block'] for r in blocked}
    distinct = topic_terms - GENERIC_WORDS

    def words(text):
        return {w for w in tokens(text) if (w not in name_terms or w in distinct)
                and w not in GENERIC_WORDS and not w.isdigit()}

    def connected(text, cues):
        text = text.strip()
        return (not text or bool(words(text) & cues) or refers_to_previous(text)
                or bool(CONNECTIVE.match(text)))

    for sequence, (run, pairs) in enumerate(block_runs(sections, blocks)):
        run_ids.update(dict.fromkeys(run, sequence))
        spans = tuple((b, 0, len(blocks[b]['text'])) for b in run)
        exchanges.update(pairs)
        anchors = [a for b in run for a in by_block.get(b, ())]
        previous = run[0] - 1
        # A format heading can introduce the original speech below a marked summary.
        # A topical chapter heading begins a different unit, even on a short page.
        format_boundary = (previous >= 0 and sections[run[0]] == previous
                           and FORMAT_HEADING.fullmatch(blocks[previous]['text'].strip(' #:\t：')))
        if format_boundary:
            previous -= 1
        if (not anchors and previous in by_block and previous in run_ids
                and (format_boundary or (pairs and sections.get(previous) == sections[run[0]]))):
            opening = ' '.join(blocks[b]['text'] for b in run[:2])
            anchors = [a for a in by_block[previous]
                       if any(b in named for b in run[:2])
                       and words(opening) & (distinct | words(blocks[previous]['text'][a[1]:a[2]]))]
        if not anchors:
            continue
        anchor = anchors[0]
        compact = group_size(spans) <= MAX_UNIT_CHARS
        cues = distinct | set().union(*(words(blocks[b]['text'][a:z]) for b, a, z in anchors))
        if pairs:
            whole = compact and all(pairs.values()) and not rejected_blocks.intersection(run)
            if whole:
                units.append(Unit(spans, anchor, 'short_dialogue', 1))
            for pair in dict.fromkeys(pairs.values()):
                if not pair:
                    continue
                # In a long interview use the exchange containing the original
                # mark, or the opening exchange introduced by a marked summary.
                at_anchor = any(b in by_block for b, _, _ in pair) or (anchor[0] < run[0] == pair[0][0])
                if whole or at_anchor or (compact and any(words(blocks[b]['text']) & distinct for b, _, _ in pair)):
                    units.append(Unit(pair, anchor, 'question_answer', 2))
        elif compact and not rejected_blocks.intersection(run):
            # Judge the unit as a whole. Some incidental material is useful for
            # orientation. Require a second topical cue and a majority of connected
            # original prose; do not require every sentence to carry a keyword.
            connected_chars = total_chars = 0
            changes_topic = False
            second_cue = len({a[0] for a in anchors}) > 1
            for b in run:
                text = blocks[b]['text']
                for a, z in prose_parts(text):
                    sentence = text[a:z].strip()
                    size = len(sentence)
                    total_chars += size
                    changes_topic |= bool(TOPIC_CHANGE.match(sentence))
                    marked = any(l < z and a < h for _, l, h in by_block.get(b, ()))
                    if marked or connected(sentence, cues):
                        connected_chars += size
                        second_cue |= not marked and bool(words(sentence) & cues)
                    elif ASIDE.match(sentence):
                        # Explicitly unrelated material with no topical connection
                        # ends eligibility for this whole-section proposal.
                        changes_topic = True
            if second_cue and connected_chars * 2 >= total_chars and not changes_topic:
                units.append(Unit(spans, anchor, 'short_passage', 1))

    # Close a bounded gap between consecutive core ranges. Charge only the
    # missing text during allocation. Do not bridge headings, tables or a topic change.
    ordered = sorted(core)
    for left, right in zip(ordered, ordered[1:]):
        first, l, h = left
        last, a, z = right
        if last - first - 1 > MAX_BRIDGE_BLOCKS or first not in run_ids:
            continue
        if run_ids.get(last) != run_ids[first]:
            continue
        spans = tuple((b, l if b == first else 0, z if b == last else len(blocks[b]['text']))
                      for b in range(first, last + 1))
        if group_size(spans) - (h - l) - (z - a) > MAX_BRIDGE_CHARS:
            continue
        lhs, rhs = blocks[first]['text'][l:h], blocks[last]['text'][a:z]
        shared = words(lhs) & words(rhs)
        same_question = questions[left] and questions[left] == questions[right]
        if not (shared or same_question or refers_to_previous(rhs)):
            continue
        cues = distinct | shared | (words(lhs) if same_question else set())
        gap = [blocks[b]['text'][h if b == first else 0 : a if b == last else None]
               for b in range(first, last + 1)]
        directly_connected = [connected(s, cues) for s in gap]

        def joins_neighbour(i):
            return any(0 <= j < len(gap) and directly_connected[j] and words(gap[i]) & words(gap[j])
                       for j in (i - 1, i + 1))

        if (any(not direct and not joins_neighbour(i) for i, direct in enumerate(directly_connected))
                or any(TOPIC_CHANGE.match(s[a:z].strip()) for s in gap for a, z in prose_parts(s))
                or any(b in exchanges for b in range(first, last + 1))):
            continue
        units.append(Unit(spans, left, 'anchored_bridge', 0, right))
    return units, exchanges
