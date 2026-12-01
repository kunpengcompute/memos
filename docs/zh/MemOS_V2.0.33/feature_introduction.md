# MemOS V2.0.33 鲲鹏 950 记忆读写路径优化（POC）特性说明

本说明介绍 MemOS v2.0.33 在鲲鹏 950 上记忆读写路径的 POC 优化（特性补丁 `kunpeng950-memory-path-optimization.patch`）。优化共 4 项，全部收敛在总开关 `MEMOS_KUNPENG_OPT` 之后、默认关闭，开关关闭时与 v2.0.33 原生行为逐路径一致；开关开启后 950 写入下降 32.4%、检索下降 24.5%（已剔除 LLM / Embedding / 向量库等外部耗时，仅统计本地 CPU）。内容涵盖背景、优化点总览与逐项说明、配置项、优化效果、一致性边界、补丁与测试用例。

> 配套补丁：`patches/MemOS_V2.0.33/kunpeng950-memory-path-optimization.patch`（以 dev_v2.0.33 基线 `b798c0a73181139f171539230ee6fdc791ffaa36` 生成，`git apply --check` 已验证）

> 配套评测指南：[best_practices.md](best_practices.md)

## 1. 背景

MemOS v2.0.33 在鲲鹏 950（aarch64，48T96G 容器化绑核）上的写入与检索路径存在可观的本地 CPU 开销：写入路径每次请求重建 `@validate_call` 消息校验器（pydantic 全量消息联合校验 schema），检索路径对每条召回候选做全量 pydantic 校验构造、MMR 去重每轮全量重扫、结果排序阶段为写入 relativity 字段做整表 `model_dump` 重建。

本 POC 引入 4 个针对性优化，全部收敛在一个总开关 `MEMOS_KUNPENG_OPT` 之后，默认关闭，x86 上即使误设也不生效，默认行为与 v2.0.33 原生一致。

## 2. 优化点总览

| # | 路径 | 优化点 | 实现位置 | 单次成本口径（950 基线） |
|---|---|---|---|---|
| 1 | 写入 | 反馈消息校验器模块级化 | `src/memos/api/handlers/add_handler.py` | 每请求重建 4.8~5.6 ms，占写入本地 CPU 约 28% |
| 2 | 检索 API | MMR 去重增量维护 | `src/memos/api/handlers/search_handler.py` | MMR 去重 6.34 ms/请求 |
| 3 | 检索 | 候选延迟物化 | `src/memos/memories/textual/tree_text_memory/retrieve/`（recall / searcher） | 候选对象构造 17.78 ms/请求，占检索约 22% |
| 4 | 检索 | relativity 就地写 | `searcher._sort_and_trim` | 排序阶段整表 model_dump 重建 |

## 3. 各优化点说明

### 3.1 写入：反馈消息校验器模块级化

反馈 add 接口的消息校验器原来在 `handle_add_memories` 内部定义并挂 `@validate_call`，其 pydantic schema（覆盖完整 OpenAI 聊天消息联合类型）每请求重建一次，无论反馈分支是否执行。优化将装饰后的校验器提升到模块级，schema 在 import 时构建一次、跨请求复用；开关关闭时回退为每请求重建（原路径），行为一致。

该优化是写入路径的最大单项收益来源，约占写入总降幅的 75%。

### 3.2 检索 API：MMR 去重增量维护

MMR 去重选择循环每轮对已选集合全量重扫求最大相似度（`max_sim`），并对每条候选重复 `strip` 文本。优化改为：strip 文本预计算一次，已选集合的 `max_sim` 用 `running_max` 增量维护（`np.maximum`），高相似判断直接使用预算好的值；开关关闭时走原生全量重扫路径（`_mmr_dedup_text_memories_native`），两版输出一致。

### 3.3 检索：候选延迟物化

向量/全文召回原对**每条候选**做全量 pydantic 校验构造 `TextualMemoryItem`，而排序截断后仅保留 top-k，被淘汰候选的校验构造属纯开销。优化改为召回阶段返回零校验的轻量视图（直通 `id`/`memory`/`metadata` 字段），仅对排序截断后的幸存者通过与原先相同的 `from_dict` 校验构造正式对象；`full_recall` 出口全量物化以保护既有调用方；`retrieve_from_cube` 因需就地改写 metadata 保持立即构造。无 reranker 时提前截断，避免物化将被丢弃的候选。

> 附带修复：plugin 检索路径原经 `retrieve_from_mixed(memory_scope=None)` 入口会直接抛 `ValueError`（不支持 None scope），plugin 检索在该版本上不可用。改走 `_vector_recall_nodes` / `_vector_recall` 入口属崩溃修复，两条门控路径均保留。

### 3.4 检索：relativity 就地写

`_sort_and_trim` 原对每条选中记忆做 `model_dump` + 两级 pydantic 重构造（含 relativity 的 `float()` 强转与全量重校验），仅为写入 `metadata.relativity` 最终分。优化改为：当 metadata 已是 `SearchedTreeNodeTextualMemoryMetadata` 类型时，用 `model_copy` 浅拷贝原地写最终分（不做重校验），`float()` 强转口径与重建路径一致；其余类型（如无 relativity 字段的 graph/bm25 结果需类型升级）仍走整表重建，两条路径输出一致。

## 4. 配置项

| 环境变量 | 取值 | 说明 |
|---|---|---|
| `MEMOS_KUNPENG_OPT` | `1` / `true` / `on` / `yes` / `enable` / `enabled`（大小写与空白宽容） | 总开关，默认不设即关闭 |

- 开关语义（`src/memos/_kunpeng_opt.py`）：`enabled() = requested() AND is_kunpeng()`，即必须同时满足「显式设置为真值」与「架构为 aarch64/arm64」，二者缺一不可。
- x86 上 `is_kunpeng()` 恒为 False，即使显式设置该变量也不会启用任何优化，可用作跨平台对照的阴性控制。
- 开关关闭时四个优化点分别回退各自的原生路径，与 v2.0.33 逐路径一致。

## 5. 优化效果

口径：ms/请求，本地 CPU（`time.thread_time_ns`），已剔除 LLM / Embedding / Qdrant / Neo4j / HTTP 及其后代；48T96G 容器化绑核；写入 56 请求、检索 304 请求。

| 平台 | 写入（优化前 → 优化后） | 检索（优化前 → 优化后） |
|---|---|---|
| 950 ARM | 17.60 → 11.89（−32.4%） | 80.94 → 61.09（−24.5%） |
| AMD | 19.87 → 12.29（−38.1%） | 91.86 → 70.43（−23.3%） |

分项说明：

- 写入收益主要来自校验器消除（「接口内部处理」阶段 6.82 → 1.79 ms/请求），占写入总降幅约 88%；其余来自持久化与派生阶段的普遍性改善。
- 检索侧最大热点为「候选对象构造」（17.78 ms/请求，占 22%），由候选延迟物化消除对被淘汰候选的校验构造。
- 上述整链路数据基于 950/AMD 完整优化版构建评测；两平台优化后写入差距收敛至 3.3%，检索 950 领先 15.3%（优化前 13.5%）。

## 6. 一致性与边界

- 全部改动收敛在 `MEMOS_KUNPENG_OPT` 门控之后，默认部署（不设开关）行为与 v2.0.33 一致。
- 每个优化点都有开/关两条路径的等价性测试：开关开启走优化路径、关闭走原生回退路径，同一输入下两路径输出逐项一致（含混合类型与 numpy 分数）。
- 候选延迟物化的失败语义变化：畸形候选载荷原在召回阶段即失败并带倒整个召回分支，现改为物化阶段（截断后）失败且仅当其幸存排序时可见；合法数据不受影响，返回项均经过与原先一致的校验。
- relativity 就地写不改变任何返回对象的校验状态，仅对已通过校验的 `Searched` 型 metadata 做浅拷贝写分。

## 7. 代码与用例

补丁应用（以 dev_v2.0.33 基线为准）：

```bash
git apply --check patches/MemOS_V2.0.33/kunpeng950-memory-path-optimization.patch   # 预检
git apply patches/MemOS_V2.0.33/kunpeng950-memory-path-optimization.patch
```

覆盖用例（52 个：新增 48 / 存量 4，随补丁交付）：

| 文件 | 覆盖 |
|---|---|
| `tests/test_kunpeng_opt.py` | 开关语义：默认关、双条件、x86 阴性对照、架构判定、真值解析 |
| `tests/api/test_add_handler.py` | 校验器门控：关闭时每请求重建、开启时复用模块级校验器 |
| `tests/api/test_search_handler_mmr.py` | MMR 门控：开/关两路径与参考实现一致、重文本比对路径 |
| `tests/memories/textual/test_deferred_candidate.py` | 候选延迟物化：开启时仅物化幸存者、关闭时全量物化 |
| `tests/memories/textual/test_tree_searcher.py` | relativity 门控：浅拷贝快路径与整表重建输出一致、类型升级路径、开/关等价 |

运行：

```bash
PYTHONPATH=src python3 -m pytest \
    tests/test_kunpeng_opt.py tests/api/test_add_handler.py \
    tests/api/test_search_handler_mmr.py \
    tests/memories/textual/test_deferred_candidate.py \
    tests/memories/textual/test_tree_searcher.py -q
# => 52 passed
```

## 8. 相关材料

- 特性补丁：`patches/MemOS_V2.0.33/kunpeng950-memory-path-optimization.patch`
- 评测最佳实践：[best_practices.md](best_practices.md)
- 源码基线：dev_v2.0.33（`b798c0a73181139f171539230ee6fdc791ffaa36`）

## 9. 修订记录

| 文档版本 | 发布日期 | 修改说明 |
|---|---|---|
| 01 | 2026-12-30 | 第一次正式发布 |
