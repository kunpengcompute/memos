# MemOS V2.0.33 鲲鹏 950 POC 评测最佳实践

本文说明如何使用两套评测套件，在鲲鹏 950（aarch64）与 AMD（x86_64）上完成 MemOS 2.0.33 的 LoCoMo 容器化评测，包括部署、运行、判题、指标口径与报告位置。

> 特性说明：[feature_introduction.md](feature_introduction.md)（4 项优化的原理与收益来源）；配套补丁：`patches/MemOS_V2.0.33/kunpeng950-memory-path-optimization.patch`

## 特性简介

两套独立验证仓，流程一致，区别在构建架构与绑核方式：

| 仓库                                   | 架构              | 用途                                    |
| ------------------------------------ | --------------- | ------------------------------------- |
| [One/locomo_memos_v2.0.33](https://gitcode.com/One/locomo_memos_v2.0.33)     | aarch64（鲲鹏 950） | 绑定 NUMA 节点跑 48T96G 规格，验证鲲鹏 950 读写路径优化 |
| [One/locomo_memos_amd_v2.0.33](https://gitcode.com/One/locomo_memos_amd_v2.0.33) | x86_64         | 同规格基准对照，排除架构差异                        |

每套验证仓自包含（评测脚本 + MemOS 2.0.33 源码快照 + 数据集），统一使用 `main` 分支的 `run_all.sh` 作为入口。4 项优化（反馈校验器模块级化、MMR 去重增量维护、候选延迟物化、relativity 就地写）由 `MEMOS_KUNPENG_OPT` 总开关门控，**没有子开关**，仅 aarch64 生效；AMD 仓为阴性对照。

容器内流程一致，共 7 步：

1. 校验套件完整性与宿主环境（MANIFEST 校验、NUMA 拓扑、存储、页大小）
2. 构建镜像并启动服务（memos / qdrant / neo4j 三容器，同一 cpuset 与 NUMA 内存；写流 48 线程、读流 24 线程）
3. 写入 LoCoMo sample0（56 批，带打点）
4. 检索遥测（152 题 × 2 说话人 = 304 次）
5. 问答评测与判题（152 题；判题在同一步内自动执行）
6. CPU 归因（写入 7 阶段 / 检索 8 阶段）
7. 生成报告套件

## 部署示例

### 鲲鹏 950（aarch64）套件

要求：鲲鹏 950、Linux（`lscpu` / `taskset` / `findmnt`）、Docker（rootful，root 执行；rootless 亦可）、python3 与 python3.11（构建打点用，见「执行前准备」）、至少一个满足 48T96G 的空闲 NUMA 节点、`/dev/shm` 为 tmpfs。首次构建需联网拉基础镜像（`python:3.11.16-slim`）与 pip 依赖；页大小 64KiB 的主机需用 `--qdrant-image` 指定适配 64K 页的 Qdrant 镜像。

```bash
git clone -b main https://gitcode.com/One/locomo_memos_v2.0.33.git
cd locomo_memos_v2.0.33
cp config.env.example config.env && chmod 600 config.env   # 填写 REPLACE_ME
cp .env.memos.example .env.memos                           # 填写 answer / judge 密钥
sudo -S bash run_all.sh
```

套件不自动冒烟，只想单独验证环境、不跑全量时见「冒烟」。常用参数：

| 参数                          | 默认      | 说明                                |
| --------------------------- | ------- | --------------------------------- |
| `--limit N`                 | 无       | 写、读各只跑前 N 条（冒烟用）              |
| `--stage all\|perf\|quality` | `all`   | 只跑性能流，或只跑质量阶段                   |
| `--skip-build`              | 不跳过     | 复用已构建镜像                         |
| `--resume results/<id>`     | 无       | 断点续跑                             |
| `--port`                    | `18035` | 服务端口                              |
| `--node`                    | `5`     | NUMA 节点（默认节点 CPU 240-287）       |

绑核节点由 `platforms/950.json` 指定（node 5），节点被占用时用 `--node N` 换节点，不要改套件文件（会触发 MANIFEST 校验失败）。

### AMD（x86_64）套件

要求：x86_64、Docker（普通用户即可）、python3 与 python3.11、可访问 docker.io 与 pip 源、一个 NVMe + XFS 挂载点作为存储根。

```bash
git clone -b main https://gitcode.com/One/locomo_memos_amd_v2.0.33.git
cd locomo_memos_amd_v2.0.33
cp config.env.example config.env && chmod 600 config.env
cp .env.memos.example .env.memos

bash run_all.sh --storage-root /mnt/nvme
```

配置文件为仓内 `config.env` 与 `.env.memos`（模板分别为 `*.example`，含密钥，均需 `chmod 600`）；`config.env` 残留 `REPLACE_ME` 时 `launch.py` 会报错退出。镜像由 `run_all.sh` 自动调用 `build.sh` 构建，无需单独执行。AMD 必须用 `--storage-root` 指向 NVMe + XFS 目录，否则拒绝运行（仅调试链路时可 `BENCH_STORAGE_RELAX=1` 跳过校验，该轮结果不可用于对比）。运行树与报告都在 `results/<run_id>/`（见「报告位置」）。

## 如何配置

### 执行前准备（跑 run_all.sh 之前）

两套套件都是自包含目录，执行前只需四步。

**第 1 步：克隆套件到可写目录。** 运行数据与报告都写到仓内 `results/`，存储卷在 950 上落 `/dev/shm`、AMD 上落 `--storage-root`：

```bash
# 鲲鹏 950
git clone -b main https://gitcode.com/One/locomo_memos_v2.0.33.git /data/MEMOS_TEST/locomo_memos_v2.0.33
cd /data/MEMOS_TEST/locomo_memos_v2.0.33

# AMD
git clone -b main https://gitcode.com/One/locomo_memos_amd_v2.0.33.git /data/MEMOS_TEST/locomo_memos_amd_v2.0.33
cd /data/MEMOS_TEST/locomo_memos_amd_v2.0.33
```

**第 2 步：环境自检。**

| 检查项 | 950（aarch64） | AMD（x86_64） |
| --- | --- | --- |
| 架构 | `uname -m` → `aarch64` | `uname -m` → `x86_64` |
| CPU | `lscpu` 型号含 `HiSilicon` | `lscpu` 型号含 `EPYC 9654` |
| NUMA 节点 | `lscpu -p=CPU,CORE,SOCKET,NODE,ONLINE`，节点需 ≥ 24 物理核且每核 2 线程 | 同左，默认 node 0 |
| 容器运行 | `docker info` 能正常返回（root 或 rootless） | 同左 |
| 宿主 Python | `python3 --version`（编排脚本）；另需 python3.11（构建打点，见下） | 同左 |
| 存储 | `findmnt -T /dev/shm` → `tmpfs` | `findmnt -T <存储根>` → NVMe + XFS |
| 网络 | 首次构建能拉基础镜像与 pip 依赖；评测期能访问 LLM / Embedding | 同左 |

python3.11 是构建打点步骤的硬性要求（`build.sh` 内断言 `sys.version_info[:2] == (3, 11)`）：打点在宿主机用 `ast.unparse` 改写 MemOS 源码后打进镜像，输出必须能被容器内的 Python 3.11.16 编译，宿主机用其他小版本会生成不兼容代码。`python3.11` 不在 PATH 时可用 `PYTHON311=<路径>` 指定。

也可直接跑预检，只检查环境并打印绑核结果，不部署、不请求：

```bash
python3 tools/launch.py --config config.env --platform 950 --version 4opt --preflight-only   # AMD 把 950 换成 amd
```

**第 3 步：准备配置文件。** 复制 `config.env.example` → `config.env`、`.env.memos.example` → `.env.memos`（均 `chmod 600`，含密钥且被 `.gitignore` 排除，不会误提交），填写「必填配置」的必填项。注意：`#` 注释必须单独成行，`docker --env-file` 不识别行尾注释；值不加引号。

**第 4 步：执行入口。**

```bash
sudo -S bash run_all.sh                                   # 950
bash run_all.sh --storage-root /mnt/nvme                  # AMD
```

首次执行会自动构建镜像（需联网），之后复用已有镜像；改过源码快照或升级了套件，必须重新构建（删除镜像或加 `--no-cache`），否则容器里仍是旧代码。

### 必填配置

两套套件的配置文件必填项一致（6 项，均在 `config.env`，模板中标记为 `REPLACE_ME`，残留时 `launch.py` 拒绝运行）：

| 变量                   | 说明              |
| -------------------- | --------------- |
| `OPENAI_API_BASE`    | OpenAI 兼容对话模型地址（记忆抽取 / 分组 / 归档摘要），填到 OpenAI 兼容接口的版本路径结尾（按服务方而定，如 Ark 为 `/v3`） |
| `OPENAI_API_KEY`     | 对话模型密钥          |
| `MEMRADER_API_BASE`  | 抽取模型地址，可与对话模型相同，但须显式填写 |
| `MEMRADER_API_KEY`   | 抽取模型密钥          |
| `MOS_EMBEDDER_API_BASE` | Embedding 服务地址（`/embeddings` 接口） |
| `MOS_EMBEDDER_API_KEY` | Embedding 服务密钥，可与对话模型相同，但须显式填写 |

变量名沿用 MemOS 运行时的原生配置名（由容器内业务代码直接读取，改名需改业务代码），与 OV 套件的 `LLM_*` / `EMBEDDING_*` 不同名，属预期差异。

`MOS_CHAT_MODEL` 默认 `doubao-seed-2.1-lite`、`MEMRADER_MODEL` 默认 `doubao-seed-2.1-lite`、`MOS_EMBEDDER_MODEL` 默认 `doubao-embedding-vision`、`EMBEDDING_DIMENSION` 默认 `1024`，须与实际模型一致。密钥不要提交到仓库或写入文档。

以下变量由 `launch.py` 自动追加到容器环境（Neo4j 地址与密码、Qdrant 地址、审计输出路径等），不要在 `config.env` 中手工设置：`MOS_CUBE_PATH`、`MEMOS_BASE_PATH`、`NEO4J_*`、`QDRANT_*`、`MEMOS_AUDIT_JSONL`、`BENCH_PMU`、`BENCH_RAW_PROFILE`。

以火山方舟（Ark）模型为例，完整的 `config.env` 可以写成（密钥留空，由部署方填写；AMD 同名项一致）：

```bash
# ---------- 对话模型（记忆抽取 / 分组 / 归档摘要） ----------
OPENAI_API_BASE=https://ark.cn-beijing.volces.com/api/coding/v3
OPENAI_API_KEY=
MOS_CHAT_MODEL=doubao-seed-2.1-lite
MOS_CHAT_MODEL_PROVIDER=openai
MOS_CHAT_TEMPERATURE=0.2
MOS_MAX_TOKENS=4096
MOS_TOP_P=0.9

# ---------- 记忆抽取专用模型（MEMRADER） ----------
MEMRADER_API_BASE=https://ark.cn-beijing.volces.com/api/coding/v3
MEMRADER_API_KEY=
MEMRADER_MODEL=doubao-seed-2.1-lite
MEMRADER_MAX_TOKENS=5000
MEM_READER_BACKEND=simple_struct
MEM_READER_CHAT_CHUNK_TYPE=default
MEM_READER_CHAT_CHUNK_TOKEN_SIZE=1600
MEM_READER_CHAT_CHUNK_SESS_SIZE=10
MEM_READER_CHAT_CHUNK_OVERLAP=2

# ---------- 向量模型（Embedding） ----------
MOS_EMBEDDER_API_BASE=https://ark.cn-beijing.volces.com/api/coding/v3
MOS_EMBEDDER_API_KEY=
MOS_EMBEDDER_MODEL=doubao-embedding-vision
MOS_EMBEDDER_BACKEND=universal_api
MOS_EMBEDDER_PROVIDER=openai
MOS_EMBEDDER_TIMEOUT=180
EMBEDDING_DIMENSION=1024

# ---------- 检索参数（口径，一般不动）----------
SEARCH_MODE=fast
MOS_TOP_K=50
ENABLE_PREFERENCE_MEMORY=true
PREFERENCE_ADDER_MODE=fast
MOS_RERANKER_BACKEND=cosine_local

# ---------- 写入 / 存储（一般不动）----------
ASYNC_MODE=sync
MOS_TEXT_MEM_TYPE=general_text
MOS_ENABLE_DEFAULT_CUBE_CONFIG=true
MOS_ENABLE_REORGANIZE=false
MOS_NEO4J_SHARED_DB=false
DEFAULT_USE_REDIS_QUEUE=false
MOS_ENABLE_SCHEDULER=false
API_SCHEDULER_ON=false
ENABLE_CHAT_API=true
ENABLE_INTERNET=false

# ---------- 数值库线程数（必须为 1，否则 CPU 归属失真） ----------
OMP_NUM_THREADS=1
OPENBLAS_NUM_THREADS=1
MKL_NUM_THREADS=1
PYTHONHASHSEED=0

# ---------- 优化开关（见「优化开关」）----------
MEMOS_KUNPENG_OPT=1
```

质量阶段（问答与判题）另用 `.env.memos`，必填 `ANSWER_API_KEY` 与 `EVAL_API_KEY`；`ANSWER_MODEL` / `EVAL_MODEL` 默认 `doubao-seed-2-1-lite-260915`，其余项见「并发与资源」。

### 容器规格（48T96G）与绑核（NUMA）

**950：由 `tools/launch.py` 自动完成，不在 `config.env` 里。**

| 项 | 取值 | 作用 |
| --- | --- | --- |
| 写流 cpuset | 所选节点内 24 物理核 × 2 SMT = 48 线程 | `docker run --cpuset-cpus`，三个容器相同 |
| 读流 cpuset | 同 24 物理核的主线程 = 24 线程 | 避免 SMT 干扰检索归因 |
| NUMA 内存 | `--cpuset-mems` = 所选节点 | 三个容器相同 |
| 内存上限 | `--memory 96g` | 名义值；950 的 cgroup 驱动为 none 时不强制生效，仅记录 |
| 默认节点 | node 5（CPU 240-287） | `--node N` 可换 |

绑核分两层：先用 `docker run --cpuset-cpus/--cpuset-mems` 启动三个容器，再用 `docker inspect` 核对实际值与预检一致；随后在宿主机枚举容器 PID 命名空间内的全部进程逐个 `taskset -a -pc` 兜底，并读取 `/proc/<pid>/status` 的 `Cpus_allowed_list` 逐一核验。换节点只改 `--node`，不要只改 `docker run` 参数。

**AMD：同样由 `tools/launch.py` 自动完成，默认节点固化在 `platforms/amd.json`（node 0）。** 内存上限 `--memory 96g` 在 AMD 上由 cgroup 强制生效；存储根必须由 `--storage-root` 指定。

**校验绑核是否真的生效**：看运行目录的 `results/<run_id>/<write|read>/containers.json`——每个容器的 `cpuset_cpus` / `cpuset_mems` / `memory_bytes` 应与预检一致，`real_affinity` 非空时应等于 `real_cpuset_requested`；`results/<run_id>/host.json` 记录所选节点与写/读 CPU 列表。只看 `docker inspect` 的 `CpusetCpus` 不算证据。

### 并发与资源

写入与检索的并发由套件固定为串行（`tools/protocol.py`，56 写、304 读，不可配置）；可配置的只有质量阶段并发，均在 `.env.memos`：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `LLM_WORKERS`（`.env.memos`） | `8` | 问答与判题并发 |
| `LLM_TIMEOUT`（`.env.memos`） | `180` | 单次 LLM 请求超时（秒） |
| `JUDGE_NUM_RUNS`（`.env.memos`） | `1` | 每题判题轮数，参考口径为 3 |

并发调高会放大模型服务排队，时延绝对值变差，但本地阶段指标不受影响；对照测试时两轮必须使用同一组并发、同一 endpoint 与同一把 key。

### 优化开关

配置模板已自动设置 `MEMOS_KUNPENG_OPT=1`（`config.env` 末段）。4 项优化没有子开关，不能单独关闭：

- 总开关只在 `MEMOS_KUNPENG_OPT=1` 且架构为 aarch64/arm64 时生效；x86 上显式设置也不会开启，属预期阴性对照设计（AMD 仓即为此设计）；
- 取值 `1/true/on/yes/enable/enabled` 为真（大小写与空白宽容），其余值或不设即关闭；
- 变量通过 `docker --env-file` 注入容器，修改后需要重新部署容器才会生效；
- 套件 `verify.json` 的 `version` 固定为 `4opt`，即验证仓默认评测含补丁的镜像；`run_all.sh` 将其透传给 `launch.py` 的 `--version`。

## 如何做性能测试

### 执行流程概览

`bash run_all.sh`（两套套件同一份脚本）是宿主机的编排，分性能流与质量流两段，不是单条 `docker run`：

1. **性能流 `tools/launch.py`**：校验 MANIFEST → 预检环境（架构、CPU 型号、NUMA、存储、页大小）→ `build.sh` 打点（`build/` 与 `instrumentation.json`）并构建镜像 → 启动 qdrant / neo4j / memos 三容器并校验绑核 → 写入流 56 次 `POST /product/add` → 检索流 304 次 `POST /product/search`（每请求记录墙钟与载荷 SHA-256；服务崩溃时自动从最近完整请求续跑，最多 30 次）→ CPU 区间归因生成 `analysis.json` / `stage_summary.csv` → 生成 `report/`。
2. **质量流 `scripts/`**：`to_quality_records.py` 把检索响应整理为 152 题双说话人上下文 → `answer.py` 作答 → `judge.py` 判题 → `metrics.py` 统计 → `report.py` 生成 `report.md`。
3. **阶段对比报告 `tools/stage_report.py`**：复算写入 7 阶段 / 检索 8 阶段，生成 `本地写入检索口径对比报告.md`。

每轮原始数据在 `results/<run_id>/`（两套套件相同），编排日志为 `docker_events.txt`。某一步失败时看对应阶段的日志与 `run.json` 的阶段状态；性能流中断用 `--resume results/<run_id>` 续跑，质量流中断用 `--stage quality --resume results/<run_id>` 只补质量阶段。

### 冒烟

套件不自动冒烟，正式评测前先手动跑一次小子集：

```bash
# 950
sudo -S bash run_all.sh --limit 2 --stage perf

# AMD
bash run_all.sh --limit 2 --stage perf --storage-root /mnt/nvme
```

冒烟只写 2 批、读 2 次，不跑问答、判题与报告（冒烟必须加 `--stage perf`，质量阶段要求完整的 304 条检索响应），重点看：容器是否起来、绑核是否生效、检索上下文是否非空、CPU 归因是否产出。

### 全量

```bash
# 950（同一份数据、同一组并发）
sudo -S bash run_all.sh

# AMD（x86 上总开关被架构门控关闭，作为同机对照）
bash run_all.sh --storage-root /mnt/nvme
```

全量耗时由 LLM 主导（写入 56 批抽取 + 152 题作答与判题），中途不要重启容器或改动配置文件；期间不要在同一 NUMA 节点运行其他负载。轮次结束后确认 `results/<run_id>/run.json` 中各阶段均已完成。

### 判题

两套套件使用同一份判题逻辑（`scripts/judge.py`），并在流水线内自动执行：

- 判题模型取 `.env.memos` 的 `EVAL_BASE_URL` / `EVAL_MODEL` / `EVAL_API_KEY`，`temperature=0`，提示词固定为源码内 `scripts/prompts.py`（lenient 版，二分类 `CORRECT` / `WRONG`），并发由 `LLM_WORKERS` 控制（默认 8）；
- 每题判 `JUDGE_NUM_RUNS` 轮（默认 1），取轮次均值作为该题得分；
- 自动跳过 cat5 adversarial 行，只判 cat1~cat4；
- 判题支持增量：重跑时只补「轮次未全部完成」的题，不会重复判已完成的题；
- 判题结果（逐题逐轮 `CORRECT` / `WRONG`）写入 `results/<run_id>/judgments.json`，`metrics.py` 据此统计正确率。

判题失败（模型限流、密钥错误等）时，修复后补跑即可，已完成题目不会重复判：

```bash
sudo -S bash run_all.sh --stage quality --resume results/<run_id>
```

两套套件的顺序都是：整理检索结果（`to_quality_records.py`）→ 作答（`answer.py`）→ 判题（`judge.py`）→ 统计（`metrics.py`）→ 出报告（`report.py`）。

### 准确率统计

按 cat1~cat4 统计，总题数 152（199 题 − 47 道 cat5）：

| 类别               | 题数 |
| ---------------- | -: |
| cat1 multi hop   | 32 |
| cat2 temporal reasoning | 37 |
| cat3 open domain | 13 |
| cat4 single hop  | 70 |

## 指标口径与报告位置

### 写入本地 7 组

排除模型调用、Embedding、Qdrant、Neo4j 与 HTTP 耗时，单位 ms/请求，按 `time.thread_time_ns` 累加：

| 分组       | 说明                          |
| -------- | --------------------------- |
| 输入准备     | 确定会话标识、同步模式与抽取模式              |
| 记忆派生     | 场景整理、对话窗口切分、Prompt 构造、JSON 解析、记忆对象构造 |
| 记忆分组     | 展开场景记忆并筛选待保存的记忆分组            |
| 记忆持久化    | 图节点构造、批次构造与写入                |
| 归档调度     | 触发归档与摘要                     |
| 响应构造     | 组织返回结果                      |
| 接口内部处理   | 残差 = 接口总包容值 − 以上各项，含 GC      |

含子阶段的分组取包容值，叶子阶段取独占值；明细表每行附作用说明。

### 检索本地 8 组

| 阶段       | 说明                  |
| -------- | ------------------- |
| 查询准备     | 处理器准备、查询整理、query embedding 本地封装 |
| 并行召回     | 各记忆类型并行召回的包容值      |
| 召回结果处理   | 去重、排序裁剪、对象重建、评分排序  |
| 结果格式化    | 结果格式化与 relativity 过滤 |
| MMR 去重   | MMR 去重与向量提取         |
| 最终重排     | 去除向量字段              |
| 响应构造     | 组织返回结果              |
| 接口内部处理   | 残差                  |

8 组均为服务端本地 CPU 时间，不含模型与网络；两轮报告请求数一致（写 56 / 读 304）、阶段口径一致时，数字才可直接对比。

### 报告位置

两套套件的报告位置相同，都在运行目录 `results/<run_id>/`：

```text
results/<run_id>/                          # run_all.sh 末行打印的路径
├── 本地写入检索口径对比报告.md                     # 写入 7 组 + 检索 8 组，横向对比主看这份
├── report/                                 # 性能分析报告（测试配置 / 总体结果 / 阶段耗时 / 差异分析）
├── report.md                               # 记忆效果报告：总览 + 分类 + 轮次标准差
├── metrics.json / judgments.json / answers.json / search_results.json
├── write/                                  # 写入流：analysis.json、stage_summary.csv、containers.json、requests.jsonl、spans.jsonl、*.log
├── read/                                   # 检索流：同上，另有 responses.jsonl
├── host.json / run.json / source.json / images.json / protocol.json
└── private.env                             # 容器环境（含密钥，600），不要外发
```

准确率以 `report.md` 为准（总览、分类、轮次均值与标准差）；`report/` 内是性能报告，不含准确率。绑核证据看 `host.json` 与 `<flow>/containers.json`。

需要横向对比时，只看「本地写入检索口径对比报告」即可；`requests.jsonl` 里的墙钟时间包含模型与网络，跨轮次不可直接比较。

## 参考结果

48T96G 绑核环境（node5，CPU 240-287），写入 56 批、检索 304 次，152 题（`MEMOS_KUNPENG_OPT=1`）：

| 指标（ms/请求） | 本版本 |
| ---------------- | ----: |
| 写入本地 7 组        | 11.89 |
| 检索本地 8 组        | 61.09 |

表中数值均为单请求平均毫秒数（本地 CPU 口径，`time.thread_time_ns`，剔除模型与外部服务耗时）。

LoCoMo 准确率（152 题、判题 3 轮）：无空检索题。

## 常见问题

本节汇总 MemOS 2.0.33 评测套件使用过程中的高频问题与解答，适用于评测执行人员在部署、运行、判题遇到异常时快速自查与解决。

### Q1：设置了 MEMOS_KUNPENG_OPT=1 但行为没变怎么办？

#### 问题 Question

开关已设置为 1，但读写指标与关闭时一致，优化未生效。

#### 回答 Answer

开关仅在 aarch64/arm64 上生效，x86 上恒不生效（阴性对照设计）。请依次确认：

1. `uname -m` 返回 `aarch64`；
2. 取值为受支持真值（`1/true/on/yes/enable/enabled`，大小写与空白宽容）；
3. 修改 `config.env` 后已重新部署容器——变量经 `docker --env-file` 注入，容器启动时即固定。

开关语义详见「优化开关」。

### Q2：容器起不来或预检失败怎么办？

#### 问题 Question

`run_all.sh` 在环境预检或容器启动阶段退出，例如：

```
Fill provider settings in the private configuration file
AMD requires --storage-root on its NVMe/XFS mount
```

#### 回答 Answer

按报错对应处理：

- `config.env` 残留 `REPLACE_ME`：补齐「必填配置」的 6 个必填项；
- 存储类型不符：AMD 用 `--storage-root` 指向 NVMe + XFS 目录；
- 64KiB 页主机未指定 Qdrant 镜像：用 `--qdrant-image` 指定兼容镜像；
- 端口被占用：用 `--port` 换端口。

证据看 `docker_events.txt` 与 `results/<run_id>/*-memos.log`，环境要求见「部署示例」。

### Q3：提示「Package checksum mismatch」或「Container CPU/NUMA mask differs from preflight」怎么办？

#### 问题 Question

启动前或绑核校验阶段报错：

```
Package checksum mismatch: <文件>
Container CPU/NUMA mask differs from preflight
real binding failed for <进程>
```

#### 回答 Answer

前者表示套件文件被改动（MANIFEST 校验失败），恢复原文件或重建清单：

```bash
python3 tools/rebuild_manifest.py
```

后者表示 Docker 实际 cpuset 与预检不一致，或宿主 `taskset` 兜底后仍有进程不在目标 CPU 集合（多与其他容器争用同一节点），用 `--node N` 换 NUMA 节点后重跑。绑核校验证据见「容器规格（48T96G）与绑核（NUMA）」。

### Q4：判题结果大面积缺失怎么办？

#### 问题 Question

`judgments.json` 中大量题目无结果或判题轮次不全。

#### 回答 Answer

检查 `.env.memos` 的判题模型地址与密钥，以及 `LLM_WORKERS` 是否过高触发模型服务限流。修复后增量补跑，只补缺失的题，已完成题目不会重复判：

```bash
sudo -S bash run_all.sh --stage quality --resume results/<run_id>
```

判题流程见「判题」。

### Q5：两轮总时延差很多，是不是优化回退了？

#### 问题 Question

`requests.jsonl` 记录的墙钟时间在两轮之间差异明显。

#### 回答 Answer

墙钟时间包含 LLM 排队与网络耗时，受模型服务波动影响，差异大不代表优化回退。对比「本地写入检索口径对比报告」中的写入 7 组与检索 8 组——本地 CPU 口径不受模型服务影响，才是可比指标。详见「报告位置」。

### Q6：检索 context 为空但接口返回 200 怎么办？

#### 问题 Question

接口返回 200 但 `body.data` 为空，`search_results.json` 中 `memories_a` / `memories_b` 为空。

#### 回答 Answer

先排查外部 Embedding / LLM 服务的账户级限流：超限时上层异常处理不充分，会表现为静默空检索。逐题统计空检索题数，评测使用统一且额度充分的服务，并在评测前后各做一次小规模检索确认 context 非空。空检索题与准确率的关系见「准确率统计」。

### Q7：为什么要和 AMD 套件一起跑？

#### 问题 Question

只在 950 单平台上跑也能得到结果，是否可以省去 AMD 一轮。

#### 回答 Answer

鲲鹏优化只在 aarch64 生效，AMD 上补丁实际走原生路径。两套同跑可确认同一套脚本、同一份数据在两个架构上的基线与判题口径一致，避免把脚本差异当成优化收益。两套套件的定位见「特性简介」。

### Q8：如何验证开关关闭时与原生一致？

#### 问题 Question

需要阴性证据证明开关关闭（或 x86 架构门控）后行为与 v2.0.33 原生完全一致。

#### 回答 Answer

按[特性说明第 7 节](feature_introduction.md#7-代码与用例)运行 5 个测试文件，共 56 个用例。`tests/api/test_add_handler.py` 覆盖普通写入和反馈写入的校验器构建次数，以及反馈校验器构建失败时的回退。

对 56 次成功的普通写入，x86 或关闭优化的 ARM64 应在请求内构建 56 次校验器，显式开启优化的 ARM64 应为 0 次。只有反馈请求会调用校验器检查消息。检索可使用相同输入对比开关两种状态下的文本、最终分和元数据类型。

### Q9：报告里的准确率与 LoCoMo 论文口径一致吗？

#### 问题 Question

担心总分与论文公布值不可比。

#### 回答 Answer

一致使用 cat1~cat4 共 152 题，cat5 adversarial 不参与统计；判题为固定 lenient 提示词，没有 strict 模式。两轮对比时保持同一判题模型与同一 `JUDGE_NUM_RUNS`。分类题数见「准确率统计」。

## 修订记录

| 文档版本 | 发布日期 | 修改说明 |
|---|---|---|
| 01 | 2026-12-30 | 第一次正式发布 |
