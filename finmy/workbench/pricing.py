"""Reference prices for online text requests. All model rates are per million tokens."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from finmy.model_config import model_name


PRICE_DATE = '2026-12-06'
# Source URLs and scope are also documented in the workbench guide.
ARK = 'https://docs.volcengine.com/docs/ark/model-pricing?lang=zh'
TOKENHUB = 'https://cloud.tencent.com/document/product/1823/130055/'
DEEPSEEK = 'https://api-docs.deepseek.com/quick_start/pricing/'
SEARCH_PRICES = {
    'baidu': ('0.036', 'https://cloud.baidu.com/doc/qianfan/s/nmweljpt3'),
    'bocha': ('0.036', 'https://docs.bocha.cn/pricing'),
}
EXA = 'https://exa.ai/docs/reference/search'
ARK_TEXT_EMBEDDING = 'doubao-embedding-vision-251215'
EMBEDDING_PRICE = Decimal('0.70')
MILLION = 1_000_000
BEIJING = timezone(timedelta(hours=8))
# 2026 official leave periods, used only by the direct DeepSeek tariff.
# https://www.beijing.gov.cn/fuwu/bmfw/sy/jrts/202511/t20251104_4258838.html
HOLIDAYS_2026 = {1: (1, 3), 2: (15, 23), 4: (4, 6), 5: (1, 5),
                 6: (19, 21), 9: (25, 27), 10: (1, 7)}

# Uncached input, cached input, output. A provider prefix is part of every SKU.
FLAT = {
    'ark/kimi-k3-1-pro-261024': (13, 1.3, 68),
    'ark/doubao-seed-2-1-lite-260915': (0.8, 0.16, 2.7),
    'ark/doubao-seed-evolving': (6, 1.2, 30),
    'ark/glm-5-3-flash-260828': (0.8, 0.23, 2.8),
    'ark/glm-5-2-260617': (8, 2, 28),
    'ark/deepseek-v4-pro-ga-260813': (9, 0.30, 27),
    'tokenhub/kimi-k3.1-pro': (13, 1.3, 68),
    'tokenhub/glm-5.3-flash': (0.8, 0.23, 2.8),
    'tokenhub/glm-5.3': (8, 2, 28),
    'tokenhub/hy4': (6, 0.3, 18),
}
OFF_PEAK = {
    'ark/deepseek-v4-1-flash-261017': (1, 0.02, 4),
    'tokenhub/deepseek/deepseek-flash': (1, 0.02, 4),
    'tokenhub/deepseek-v4-pro-202606': (4.5, 0.15, 13.5),
    'deepseek/deepseek-flash': (0.15, 0.003, 0.60),
}
SEED_PRO = 'ark/doubao-seed-2-0-pro-260215'


def timestamp(value):
    try:
        t = datetime.fromisoformat(value)
        return t if t.tzinfo is not None else None
    except (TypeError, ValueError):
        return None


def token_count(value):
    return type(value) is int and value >= 0


def token_usage(usage):
    prompt = usage.get('prompt_tokens', usage.get('input_tokens'))
    output = usage.get('completion_tokens', usage.get('output_tokens'))
    details = usage.get('prompt_tokens_details') or usage.get('input_tokens_details') or {}
    cached = details.get('cached_tokens') if isinstance(details, dict) else None
    if cached is None:
        cached = usage.get('prompt_cache_hit_tokens', usage.get('cached_tokens'))
    return prompt, cached, output


def model_quote(name, usage, started=None, finished=None):
    """Return (currency, minimum, maximum, source, note); gaps never become free."""
    try:
        name = model_name(name)
    except ValueError:
        return None
    provider = name.split('/')[0]
    if name in FLAT:
        rates = FLAT[name]
    elif name in OFF_PEAK:
        rates = OFF_PEAK[name]
    elif name == SEED_PRO:
        rates = None  # Select the tier from this request, never from a task total.
    else:
        return None
    source = {'ark': ARK, 'tokenhub': TOKENHUB, 'deepseek': DEEPSEEK}[provider]
    prompt, cached, output = token_usage(usage)
    if not token_count(prompt) or not token_count(output):
        return None
    if cached is not None and (not token_count(cached) or cached > prompt):
        return None
    if name == SEED_PRO:
        if prompt > 256_000:
            return None
        rates = (3.2, 0.64, 16) if prompt <= 32_000 else (
            (4.8, 0.96, 24) if prompt <= 128_000 else (9.6, 1.92, 48))
    lower = upper = 1
    notes = []
    if name in OFF_PEAK:
        # Ark uses completion time. TokenHub uses arrival; local start approximates it.
        when = finished if provider == 'ark' else started
        if when is None:
            upper = 2
            notes.append('调用时段缺报')
        else:
            local = when.astimezone(BEIJING)
            if local.weekday() < 5 and (9 <= local.hour < 12 or 14 <= local.hour < 18):
                upper = 2
                if provider == 'deepseek' and local.year == 2026:
                    first, last = HOLIDAYS_2026.get(local.month, (0, 0))
                    lower = upper = 1 if first <= local.day <= last else 2
                elif provider == 'deepseek':
                    notes.append('该年节假日日历未收录')
                else:
                    lower = 2
    if name == 'tokenhub/hy4':
        if started is None:
            lower = Decimal('0.5')
            notes.append('调用日期缺报，含限时折扣价差')
        elif started.astimezone(BEIJING).year <= 2026:
            lower = upper = Decimal('0.5')
            notes.append('已计官方限时五折')
    if cached is None and prompt:
        notes.append('缓存命中量缺报')
    uncached_rate, cached_rate, output_rate = (Decimal(str(n)) for n in rates)
    def cost(hit):
        return ((prompt - hit) * uncached_rate + hit * cached_rate + output * output_rate) / MILLION
    low = cost(prompt if cached is None else cached) * lower
    high = cost(0 if cached is None else cached) * upper
    return ('USD' if provider == 'deepseek' else 'CNY', low, high, source, '、'.join(notes))
