# Semantic memory in search

Search can use semantic vectors to retrieve prior research memories, associate research directions and compare candidate facts. BM25 locates cached source passages. The search agent selects original evidence for the Builder.

The repository profile uses Ark Doubao with 2,048 dimensions. Set `research_direction.embedding.enabled` to `false` to work with lexical search alone. Runs saved before the provider setting existed use local Qwen3 when embedding is enabled.

**Local Qwen3** uses `provider: local_qwen`. Install `requirements-embedding.txt` in the existing environment with a compatible PyTorch build and make the model weights available at `model_path`. Paths are relative to the process working directory. The local encoder defaults to CUDA, FP16, batch size 4 and a 2048-token input limit.

**Volcengine Ark** uses `provider: ark`. Enable the model on the Beijing Ark account and configure `ARK_API_KEY`. From the workbench choose **语义向量比较 → 火山方舟**. The repository profile contains these settings.

```yaml
research_direction:
  embedding:
    enabled: true
    provider: ark
    model: doubao-embedding-vision-251215
    dimensions: 2048
```

Ark accepts pure text at `/api/v3/embeddings/multimodal`. Each independent text gets one dense vector. The provider uses separate corpus and query instructions for retrieval. Supported dimensions are 2048 (default) and 1024. Model, dimensions and preprocessing identify the cache. Resume reuses saved vectors, including completed requests before a later failure. A saved task or settings preview makes no request. Ark usage is tracked separately from agent calls and provider searches in the trace and exported summary. [Ark embedding API](https://console.volcengine.com/ark/region%3Acn-beijing/docs/multimodal-vectorization-api)

The model catalogue and retirement notice checked on 2026-12-03 list `251215` for new integrations. `250615` is restricted to existing customers, and the earlier text models have stopped accepting new deployments. The published price for text input is CNY 0.70 per million tokens. [Model catalogue](https://console.volcengine.com/ark/region%3Acn-beijing/docs/model-list) · [Deprecation notice](https://docs.volcengine.com/docs/ark/model-deprecation-notice?lang=zh) · [Pricing](https://console.volcengine.com/ark/region%3Acn-beijing/docs/model-pricing)

## Local Qwen3 diagnostic

```bash
python -m finmy.search.embedding_probe
python -m finmy.search.embedding_probe --run-json /path/to/runs/initial/run.json --call 68
```

The second command compares claims at the requested call to *earlier* accepted gains only; omit `--call` for all historical calls. It reports ranked candidates and scores, not semantic equivalence labels. Use it to calibrate the comparison threshold before production evaluation. Model dependencies and actual GPU capacity must be verified on the target machine.

<a id="retrieval-and-storage"></a>

## 检索与存储

### 为什么用 NumPy 做精确检索

豆包负责把文本编码成向量，检索在本地完成。每次运行将向量缓存在 `semantic_memory/*.npz`。查询时，系统只用当前符合条件的记录构建矩阵，再用归一化向量的点积计算余弦相似度。即使缓存中还留着已删除记录的向量，它也不会进入候选集。

这种做法适合按任务隔离的小规模检索。设候选数为 N、向量维度为 d，一次查询计算相似度的时间复杂度为 O(Nd)。按默认的 2,048 维单精度浮点数计算，矩阵每行占 8 KiB，另需计入临时副本和元数据。精确检索覆盖当前候选集，但向量这一路最多提交前 12 条参与融合，最终进入上下文的数量还受预算限制。

如果候选规模或并发量增长，先分开测量豆包接口耗时和本地检索耗时，再看候选数、峰值内存和本地检索的第 95 百分位延迟。若本地检索成为瓶颈，再用同一批记录的精确检索前 K 名作为基准，比较近似索引能节省多少时间、损失多少召回率。

### 缓存如何复用

每个检索状态按需初始化一个 [语义会话](../../finmy/search/semantic_memory.py)，复用同一个编码器。缓存键包含模型与预处理标识、编码指令和文本内容。查询与文档使用不同的指令，即使文本相同，也分别缓存。

- 火山方舟的缓存标识包含服务、区域、模型版本、文本指令版本和维度。
- 本地 Qwen3 的缓存标识包含配置与分词器的哈希、权重分片大小和修改时间。
- [向量存储](../../finmy/search/vector_store/numpy_store.py)以原子方式保存缓存，不使用 `pickle`。缓存可以重建，原始证据仍需单独保存。

### 排名与复核

自动召回可用当前研究方向的显式关联。按查询主动召回时不使用这一路。[排名融合](../../finmy/search/retrievers/hybrid.py)先将显式关联或字面命中的记录排在前面，再按各路倒数排名之和排列组内记录。每一路从第 1 名开始计数，贡献 `1 / (60 + 名次)` 分。同分时按记录编号排序。参见[四路召回图](../person-epg/search/2-research-and-reading.md#研究记忆如何召回)。

增益召回支持按单条命题编号（`G-000011-002`）或整轮账本编号（`G-000011`）读取。系统先选出要展示的证据，再在同一上下文预算内加入语义比较候选。只有显式关联和词法匹配都未选中研究方向时，才尝试语义关联。候选还须满足相似度和词法锚点要求，双方明确给出的年份不能互不相交。关联不会合并事实、问题、来源或路径。

### 关闭向量与故障回退

在 `research_direction.embedding` 下分别设置 `memory`、`novelty` 和 `directions`，或用 `enabled: false` 关闭全部向量功能。关闭后仍可使用词法检索和显式关联。

- `on_error: lexical` 会记录降级，并在本次执行的剩余阶段停用向量。评测时应单独标记降级结果。
- `on_error: raise` 会向上抛出错误。严格评测前应先检查模型和运行环境。

## Substantive gain

The model sees related earlier accepted gain descriptions (with exact evidence refs) for selected upcoming originals and the current research focus. At review time, newly kept located claims are matched against prior accepted claims, including earlier credits in the same response. Near neighbors above the configurable comparison threshold require a material-difference explanation keyed by the relevant gain IDs. A missing comparison defers *credit*, not evidence; the next ordinary decision can classify the same kept coordinates once. Redundant declarations, exact normalized repeated gain descriptions, and existing original-range/verbatim duplicate checks cannot reset the counter. An unresolved deferred gain expires without credit; the existing bounded grace still applies. The originating research read waits for the comparison before attribution. A score is not an entailment judgment: planned vs completed, different times/quantities, source attribution, and genuinely independent evidence may be distinct even at high similarity. The agent is still responsible for the semantic judgment. A false claim can still receive credit if the model asserts a false material distinction; neither cosine nor coordinates are fact verification.

Example additional field on an existing gain item:

```json
{"comparison":{"G-000011-002":"Previous evidence concerned planned delivery; this original confirms actual receipt."}}
```

Compare using the ordinary `information_gain` field; no extra model call, no new action type. Finalization does not introduce new comparison prompts. The 6-review stall threshold, bounded grace, 80-call default and other search resource limits stay unchanged. Whole cached documents are not embedded in this patch; only memory records and selected original excerpts are used.

## Validation

Run `python -m pytest -q tests/test_search_semantic_memory.py tests/test_search_ark_embedding.py tests/test_search_substantive_gain.py` and the existing search integration tests. The offline tests cover the controller, retrieval, Ark request and response formats, interrupted requests and cache reuse. The historical 11/68 gain pair is an evaluation example; no event-specific facts or evaluation answers are used in runtime. For paired experiments keep the existing model/budgets constant: embedding off vs all on; independently turn off novelty, memory, and directions if an effect is observed. Inspect `embedding_session`, `embedding_retrieval`, `embedding_failed`, `semantic_direction_association`, and `substantive_progress` traces. Compare actual original evidence coverage and model calls; verify cached query/record counts and latency. The repository profile uses 0.65 as the trigger for the agent to compare candidate facts. The library fallback uses 0.78. Similarity scores depend on the encoder. Inspect the same decisions and original passages before interpreting an Ark score against the local Qwen3 baseline.
