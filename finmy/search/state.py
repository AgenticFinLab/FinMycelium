"""Small, persisted search tasks. One writer per task directory."""
from dataclasses import asdict, dataclass, field, fields
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re


DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / 'configs' / 'search.yml'


def now():
    return datetime.now(timezone.utc).isoformat()


def digest(value):
    return hashlib.sha256(value if isinstance(value, bytes) else json.dumps(
        value, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def search_fingerprint():
    directory = Path(__file__).resolve().parent
    return digest({p.relative_to(directory).as_posix():digest(p.read_bytes())
                   for p in directory.rglob('*.py') if not p.name.startswith('eval')})


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + '.tmp')
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding='utf-8')
    temp.replace(path)


@dataclass
class SearchConfig:
    providers: list = field(default_factory=lambda: ['baidu', 'bocha', 'exa'])
    max_results: int | dict = field(default_factory=lambda: {'baidu': 3, 'bocha': 3, 'exa': 5})
    max_search_requests: int = 24
    max_read_sources: int = 40
    max_model_calls: int = 80
    max_read_chars: int = 16000
    max_builder_material_chars: int = 90000
    include_domains: list = field(default_factory=list)
    exclude_domains: list = field(default_factory=list)
    publication_start: str | None = None
    publication_end: str | None = None
    baidu_rewrite: bool = False
    allow_network: bool = False
    timeout: int = 120
    search_timeout: int = 15
    provider_backoff: bool = False
    max_download_bytes: int = 20000000
    max_model_context_chars: int = 240000
    lm_name: str | None = 'ark/deepseek-v4-1-flash-261017'
    retrieval: dict = field(default_factory=lambda: {'mode': 'bm25'})
    generation_config: dict = field(default_factory=lambda: {'max_tokens':8192})
    # Legacy reproduces the previous context projection for paired experiments.
    memory_mode: str = 'tiered'
    # Library callers and old checkpoints retain their previous behavior. The
    # repository search profile enables both; explicit overrides enable ablation.
    research_direction: dict = field(default_factory=lambda: {'enabled': False})
    adaptive_reading: dict = field(default_factory=lambda: {'enabled': False, 'short_document_max_chars': 6000})
    pdf_ocr: dict = field(default_factory=dict)

    def __post_init__(self):
        from .pdf_ocr import normalize_options
        self.pdf_ocr = normalize_options(self.pdf_ocr)
        from .retrieval import validate_options
        validate_options(self.retrieval)
        if self.memory_mode not in ('legacy', 'tiered'):
            raise ValueError('memory_mode must be legacy or tiered')
        for name, allowed in (('research_direction', {'enabled','version','decision_policy','source_family','hybrid_memory','substantive_gain','embedding','question_driven','context_reset'}),
                              ('adaptive_reading', {'enabled', 'short_document_max_chars'})):
            value = getattr(self, name)
            if not isinstance(value, dict) or set(value) - allowed or type(value.get('enabled', False)) is not bool:
                raise ValueError('Invalid ' + name + ' options')
        if self.research_direction.get('version','v1') not in ('v1','v2'):
            raise ValueError('research_direction.version must be v1 or v2')
        for key in ('decision_policy','source_family','hybrid_memory','substantive_gain','question_driven'):
            if key in self.research_direction and type(self.research_direction[key]) is not bool:
                raise ValueError('research_direction.' + key + ' must be boolean')
        if self.research_direction.get('context_reset', 'off') not in ('off', 'reset', 'reflexion'):
            raise ValueError('research_direction.context_reset must be off, reset or reflexion')
        from .semantic_memory import validate_options as validate_embedding_options
        embedding = self.research_direction.get('embedding', {})
        validate_embedding_options(embedding)
        if embedding.get('provider') == 'ark':
            from .embedding import ARK_MODEL, ARK_DIMENSIONS
            self.research_direction = {**self.research_direction, 'embedding': {
                'model': ARK_MODEL, 'dimensions': ARK_DIMENSIONS, **embedding}}
        threshold = self.adaptive_reading.get('short_document_max_chars', 6000)
        if type(threshold) is not int or threshold < 1:
            raise ValueError('short_document_max_chars must be positive')
        if not self.providers or len(set(self.providers)) != len(self.providers):
            raise ValueError('Select unique providers')
        if set(self.providers) - {'baidu', 'bocha', 'exa'}:
            raise ValueError('Unknown search provider')
        for name in ('max_search_requests', 'max_read_sources',
                     'max_model_calls', 'max_read_chars', 'max_builder_material_chars',
                     'timeout', 'search_timeout', 'max_download_bytes', 'max_model_context_chars'):
            value = getattr(self, name)
            if type(value) is not int or value <= 0:
                raise ValueError(name + ' must be a positive integer')
        if type(self.provider_backoff) is not bool:
            raise ValueError('provider_backoff must be boolean')
        if type(self.allow_network) is not bool or type(self.baidu_rewrite) is not bool:
            raise ValueError('Network/rewrite flags must be booleans')
        if not isinstance(self.generation_config, dict):
            raise ValueError('generation_config must be an object')
        if isinstance(self.max_results, dict):
            if set(self.max_results) - {'baidu', 'bocha', 'exa'} or not set(self.providers) <= set(self.max_results):
                raise ValueError('max_results must provide a limit for each selected provider')
            limits = self.max_results.values()
        else:
            limits = [self.max_results]
        if any(type(value) is not int or not 1 <= value <= 50 for value in limits):
            raise ValueError('max_results supports 1..50 per provider')
        for name in ('include_domains', 'exclude_domains'):
            if not isinstance(getattr(self, name), list) or any(
                not isinstance(d, str) or not d or '/' in d for d in getattr(self, name)
            ):
                raise ValueError(name + ' must contain bare domains')
        for name in ('publication_start', 'publication_end'):
            if getattr(self, name):
                datetime.strptime(getattr(self, name), '%Y-%m-%d')
        if self.publication_start and self.publication_end and self.publication_start > self.publication_end:
            raise ValueError('Publication interval is reversed')


    @classmethod
    def from_profile(cls, path=DEFAULT_CONFIG_PATH, /, **overrides):
        """Use the repository policy for a new task; old tasks use their saved fields."""
        import yaml
        values = yaml.safe_load(Path(path).read_text(encoding='utf-8-sig'))
        if not isinstance(values, dict):
            raise ValueError('Search configuration must be an object')
        return cls._with_overrides(values, overrides)

    @classmethod
    def _with_overrides(cls, values, overrides):
        overrides = dict(overrides)
        # A machine-specific model path or an individual policy switch only
        # overrides that setting. Model-generation and retrieval options keep
        # their historical whole-field semantics.
        for key in ('research_direction', 'adaptive_reading', 'pdf_ocr'):
            policy = overrides.get(key)
            if isinstance(policy, dict) and isinstance(values.get(key), dict):
                merged = {**values[key], **policy}
                if isinstance(policy.get('embedding'), dict):
                    embedding = dict(policy['embedding'])
                    base = dict(values[key].get('embedding', {}))
                    local_keys = ('model_path', 'device', 'dtype', 'batch_size', 'max_length')
                    if (base.get('provider') == 'ark' and 'provider' not in embedding
                            and any(k in embedding for k in local_keys)):
                        # Older explicit Qwen settings predate the provider selector.
                        embedding['provider'] = 'local_qwen'
                    provider = embedding.get('provider', base.get('provider'))
                    if provider != base.get('provider'):
                        irrelevant = ('model', 'dimensions') if provider == 'local_qwen' else local_keys
                        for setting in irrelevant:
                            base.pop(setting, None)
                    merged['embedding'] = {**base, **embedding}
                overrides[key] = merged
        return cls(**{**values, **overrides})

    @classmethod
    def for_new_task(cls, task, config, mode='agent'):
        if isinstance(config, cls):
            return config
        values = {} if config is None else config
        # A complete serialized configuration describes a particular run.
        if (mode == 'agent' and (task.get('catalog') or {}).get('kind') == 'person_event'
                and not all(f.name in values for f in fields(cls))):
            return cls.from_profile(**values)
        return cls(**values)

    def results_for(self, provider):
        # Legacy scalar configurations retain the same limit for all providers.
        return self.max_results[provider] if isinstance(self.max_results, dict) else self.max_results


class LimitReached(Exception):
    pass


class SearchState:
    def __init__(self, root, task_id, run_id='initial', *, task=None, config=None, mode='agent'):
        for value in (task_id, run_id):
            if not re.fullmatch(r'[A-Za-z0-9_-]+', value):
                raise ValueError('Unsafe task/run identifier')
        self.root = Path(root) / task_id
        self.run_dir = self.root / 'runs' / run_id
        path = self.run_dir / 'run.json'
        if path.exists():
            self.data = json.loads(path.read_text(encoding='utf-8'))
            if task is not None and task != self.data['task']:
                raise ValueError('Task differs from saved scope; create a new task')
            # Runs created before retrieval was recorded used the topic reader.
            self.config = SearchConfig(**{'retrieval': {}, **self.data['config']})
            if isinstance(config, dict):
                config = SearchConfig._with_overrides(asdict(self.config), config)
            if config is not None and config != self.config:
                raise ValueError('Resume must retain saved configuration')
        else:
            if (self.root / 'runs').exists() and any((self.root / 'runs').iterdir()):
                raise ValueError('Resume existing run; a new run ID cannot reset task usage')
            if mode not in {'agent', 'simple'}:
                raise ValueError('Invalid search mode')
            if not isinstance(task, dict) or task.get('target_type') not in {'event', 'person', 'company'}:
                raise ValueError('Task needs target_type: event/person/company')
            if any(not isinstance(task.get(k), str) or not task[k].strip() for k in ('target_name', 'query_text')):
                raise ValueError('Task needs target_name and original query_text')
            if not isinstance(task.get('key_words', []), list) or any(not isinstance(k,str) for k in task.get('key_words', [])):
                raise ValueError('key_words must be a list of strings')
            self.config = SearchConfig.for_new_task(task, config, mode)
            self.data = dict(task=task, config=asdict(self.config), mode=mode, created_at=now(),
                             timeout_policy='separate_v1',
                             input_sha256=digest(task), code_sha256=digest({p.name:digest(p.read_bytes()) for p in Path(__file__).parent.glob('*.py')}),
                             status='ready', usage={'search': 0, 'model': 0},
                             read_sources=[], sources={}, cache={}, feedback=None)
            from .topic import plan_for
            plan = plan_for(task)
            person_event = task.get('catalog', {}).get('kind') == 'person_event'
            if (mode == 'agent' and person_event) or plan["entities"]:
                self.data["retrieval_plan"] = plan
                if mode == 'agent':
                    from .handoff_context import REVISION
                    self.data["handoff_context_revision"] = REVISION
            from .scope import initialize
            initialize(self)
            self.save()

    def save(self):
        self.data['updated_at'] = now()
        write_json(self.run_dir / 'run.json', self.data)

    def trace(self, event):
        if getattr(self, '_trace_decision', None) is not None:
            event = {'decision_call': self._trace_decision, **event}
        with (self.run_dir / 'trace.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'time': now(), **event}, ensure_ascii=False) + '\n')

    def consume(self, kind):
        limit = {'search': self.config.max_search_requests, 'model': self.config.max_model_calls}[kind]
        if self.data['usage'][kind] >= limit:
            raise LimitReached(kind)
        self.data['usage'][kind] += 1
        self.save()  # Count attempted requests, including failures, before execution.

    def reading(self, source_id):
        if source_id not in self.data['read_sources']:
            if len(self.data['read_sources']) >= self.config.max_read_sources:
                raise LimitReached('read_sources')
            self.data['read_sources'].append(source_id)
            self.save()
