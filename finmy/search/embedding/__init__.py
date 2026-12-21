"""Hosted embedding preset and usage from the search trace."""

ARK_MODEL = 'doubao-embedding-vision-251215'
ARK_DIMENSIONS = 2048


def usage_summary(batches):
    summary = dict(batches=len(batches), texts=sum(r['count'] for r in batches),
                   seconds=sum(r['duration_seconds'] for r in batches))
    ark = [r for r in batches if r.get('provider') == 'ark']
    if ark:
        tokens = [r['input_tokens'] for r in ark if type(r.get('input_tokens')) is int]
        summary.update(ark_requests=len(ark), ark_succeeded=sum(r.get('status') == 'success' for r in ark),
                       ark_requests_with_usage=len(tokens), ark_reported_input_tokens=sum(tokens) if tokens else None)
    return summary
