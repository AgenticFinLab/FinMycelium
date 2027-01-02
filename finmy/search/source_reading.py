"""Read versioned local text. Acquisition, retries and OCR writes stay in SourceStore."""

from .html import navigation_hints


def _ocr_feedback(config, entry, doc):
    ocr_feedback = {}
    if doc.get('ocr'):
        from .pdf_ocr import pending_pages

        diagnostic = doc['ocr']
        for attempt in entry.get('ocr_attempts', {}).values():
            if (
                attempt.get('parent_version') == doc['version']
                and attempt.get('ocr')
                and attempt.get('options') == config.pdf_ocr
            ):
                diagnostic = attempt['ocr']
        pending = pending_pages(dict(blocks=doc['blocks'], ocr=diagnostic), config.pdf_ocr)
        if any(p.get('status') != 'success' for p in diagnostic.get('pages', [])):
            ocr_feedback['pdf_ocr'] = dict(
                pending_pages=pending,
                hint=(
                    'Read this source again to resume only unfinished OCR pages from the cached PDF.'
                    if pending
                    else 'OCR has unresolved pages; inspect diagnostics or adjust OCR settings before retrying.'
                ),
            )
    return ocr_feedback


def read_saved(store, sid, entry, doc, previous_version, *, block, offset, query, reading_mode):
    """Validate the version before recording either query windows or a cursor."""
    ocr_feedback = _ocr_feedback(store.state.config, entry, doc)
    inspected = any(
        r.get('version') == previous_version and r.get('end', 0) > r.get('start', 0)
        for r in entry.get('read_ranges', [])
    )
    if (block or offset or inspected) and doc['version'] != previous_version:
        # Completion may change both block boundaries and offsets. Return a
        # fresh cursor without treating the old location as inspected text.
        return dict(
            source_id=sid,
            version=doc['version'],
            status=doc['status'],
            spans=[],
            kind='source_version_changed',
            operation_deferred=True,
            previous_version=previous_version,
            requested_location=dict(block=block, offset=offset),
            next_location=dict(block=0, offset=0),
            **ocr_feedback,
            progress=dict(
                source_version_changed=True,
                hint='The saved body was expanded into a new version. Unchanged inspected originals '
                'were synchronized by exact page/text matching; ambiguous or changed references '
                'need rechecking. Old cursors are not reusable. Read new text using query or next_location.',
            ),
        )
    if doc['status'] not in {'success', 'partial'}:
        return _parse_failure(store.state.config, sid, entry, doc, ocr_feedback)

    from .adaptive_reading import select_mode

    mode = select_mode(
        store.state.config,
        doc,
        reading_mode,
        query=query,
        location=dict(block=block, offset=offset),
        ranges=entry.get('read_ranges', []),
    )
    if mode != 'full' and query is not None:
        return _query_read(store, sid, entry, doc, query, mode, reading_mode, ocr_feedback)
    return _cursor_read(store.state, sid, entry, doc, block, offset, query, mode, ocr_feedback)


def _parse_failure(config, sid, entry, doc, ocr_feedback):
    acquisition_error = dict(
        stage='parse',
        category=doc['status'],
        retryable=False,
        hint='No usable body acquired. Trace the title, author, quoted lead or an observed '
        'link to an accessible original; changing reading keywords cannot fix this.',
    )
    if doc.get('kind') == 'pdf':
        from .pdf_ocr import PARSER_VERSION, normalize_options

        diagnostics = doc.get('ocr')
        options = normalize_options(getattr(config, 'pdf_ocr', None))
        for attempt in entry.get('ocr_attempts', {}).values():
            if (
                attempt.get('parent_version') == doc['version']
                and attempt.get('ocr')
                and attempt.get('parser_version') == PARSER_VERSION
                and attempt.get('options') == options
            ):
                diagnostics = attempt['ocr']
        if diagnostics:
            acquisition_error['ocr'] = diagnostics
        if doc['status'] == 'empty':
            acquisition_error['hint'] = (
                'No usable PDF text was extracted. For scanned pages, install local Poppler '
                'and Tesseract tools if missing, then read this saved source again. '
                'After an OCR failure, review its diagnostics and change OCR settings before retrying; '
                'changing reading keywords cannot fix extraction.'
            )
    return dict(
        source_id=sid,
        version=doc['version'],
        status=doc['status'],
        spans=[],
        **ocr_feedback,
        acquisition_error=acquisition_error,
        navigation=navigation_hints(doc.get('metadata', {})),
    )


def _record_query_progress(entry, doc, spans, reading):
    from .reading import read_coverage

    ranges = entry.setdefault('read_ranges', [])
    for span in spans:
        record = dict(version=doc['version'], **{k: span[k] for k in ('block', 'start', 'end')})
        if record not in ranges:
            ranges.append(record)
    saved_chars, read_chars = read_coverage(doc, ranges)
    at_end = bool(saved_chars) and read_chars == saved_chars
    previous = entry.get('read_progress', {})
    if (
        'preview_location' not in reading
        and previous.get('version') == doc['version']
        and previous.get('preview_location')
    ):
        reading['preview_location'] = previous['preview_location']
    # Query windows can be disjoint; they do not have a sequential next cursor.
    entry['read_progress'] = dict(
        version=doc['version'], next_location=None, at_end_of_saved_text=at_end, **reading
    )
    return at_end


def _query_read(store, sid, entry, doc, query, mode, reading_mode, ocr_feedback):
    from .reading import targeted_spans

    if store.state.config.retrieval.get('mode', 'topic') != 'topic':
        from .metadata import source_metadata
        from .retrieval import RetrievalSession, read_retrieved

        if not hasattr(store, '_retrieval_session'):
            store._retrieval_session = RetrievalSession(store.state)
        spans, reading = read_retrieved(
            store._retrieval_session,
            doc,
            query,
            store.state.config.max_read_chars,
            entry.get('read_ranges', []),
            source_id=sid,
            metadata=source_metadata(entry, doc),
        )
    else:
        spans, reading = targeted_spans(
            doc,
            query,
            store.state.config.max_read_chars,
            entry.get('read_ranges', []),
            topic_plan=store.state.data.get('retrieval_plan'),
        )
    if store.state.config.adaptive_reading.get('enabled', False):
        from .adaptive_reading import auto_section, section_spans

        if mode == 'section' or (reading_mode == 'auto' and auto_section(doc, spans)):
            spans = section_spans(doc, spans, store.state.config.max_read_chars, entry.get('read_ranges', []))
            mode = 'section'
        reading['adaptive_mode'] = mode
    at_end = _record_query_progress(entry, doc, spans, reading)
    store.state.save()
    for span in spans:
        span['read_location'] = dict(block=span['block'], offset=span['start'])
    return dict(
        source_id=sid,
        version=doc['version'],
        status=doc['status'],
        spans=spans,
        **ocr_feedback,
        next_location=None,
        at_end_of_saved_text=at_end,
        reading=reading,
    )


def _cursor_spans(blocks, block, offset, remaining):
    spans = []
    while block < len(blocks) and remaining:
        text = blocks[block]['text']
        if offset > len(text):
            raise ValueError('Offset exceeds block')
        end = min(len(text), offset + remaining)
        spans.append(
            dict(
                block=block,
                start=offset,
                end=end,
                text=text[offset:end],
                locator={k: v for k, v in blocks[block].items() if k != 'text'},
            )
        )
        remaining -= end - offset
        if end == len(text):
            block, offset = block + 1, 0
        else:
            offset = end
    return spans, block, offset


def _cursor_read(state, sid, entry, doc, block, offset, original_query, mode, ocr_feedback):
    blocks = doc['blocks']
    if block > len(blocks) or (block == len(blocks) and offset):
        raise ValueError('Unknown block')
    if blocks and (block == len(blocks) or (block == len(blocks) - 1 and offset == len(blocks[-1]['text']))):
        raise ValueError('End of saved text: choose an earlier location to reread, another source, or finish')
    requested_location = dict(block=block, offset=offset)
    spans, block, offset = _cursor_spans(blocks, block, offset, state.config.max_read_chars)
    result = dict(
        source_id=sid,
        version=doc['version'],
        status=doc['status'],
        spans=spans,
        **ocr_feedback,
        next_location=dict(block=block, offset=offset) if block < len(blocks) else None,
    )
    ranges = entry.setdefault('read_ranges', [])
    for span in spans:
        record = dict(version=doc['version'], block=span['block'], start=span['start'], end=span['end'])
        if span['end'] > span['start'] and record not in ranges:
            ranges.append(record)
    entry['read_progress'] = dict(
        version=doc['version'],
        last_location=requested_location,
        next_location=result['next_location'],
        at_end_of_saved_text=result['next_location'] is None,
    )
    result['at_end_of_saved_text'] = result['next_location'] is None
    if mode == 'full':
        result['reading'] = dict(
            adaptive_mode='full',
            query=original_query,
            note='Sequential saved-body read. Acquisition status is unchanged; partial is not a complete original.',
        )
        entry['read_progress']['adaptive_mode'] = 'full'
    for span in spans:
        span['read_location'] = dict(block=span['block'], offset=span['start'])
    state.save()
    return result
