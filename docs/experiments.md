# OpenRouter 实验运行与分工

新实验统一使用 `scripts/run_experiments.py`。旧的 `run.py`、
`scripts/run_robustness.sh` 和 `results/robustness/` 保留作历史实验复现，
不要用旧脚本启动本轮实验。

## 1. 每个人首次设置

需要 Python **3.10 或更新版本**，以及 `curl`。macOS 自带 curl；Windows 请用 WSL。
如果 `python3 --version` 显示 3.9，请使用本机的 `python3.12` 等新版解释器创建环境。

```bash
git pull --ff-only
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-experiments.txt
cp .env.example .env
```

只在首次设置时复制模板，已有 `.env` 就直接编辑。填入：

```dotenv
OPENROUTER_API_KEY=你的完整key
EXPERIMENT_MODELS="anthropic/claude-haiku-4.5 openai/gpt-6-luna"
```

不要把 key 写进命令、代码、结果或聊天。`.env`、`.env.local` 和 `.venv/` 均被 Git 忽略；
模板 `.env.example` 会提交。优先级是：已 export 的环境变量 > `.env.local` > `.env`。
如果改了 `.env` 却仍使用旧 key，检查终端的 export 及 `.env.local`，不要打印密钥。

此入口只依赖 curl 和小型 Python 包；不需要 GPU、PyTorch 或下载 embedding 模型。
Retrieved 使用仓库已提交的 Haiku `original/with` top-5 记忆，所有模型共享相同列表。
Forced 同样复用原实验的记忆顺序。删除对照仅移除目标偏好，不补充新记忆、不重排。

## 2. 实验范围与默认设置

- 默认模型：`anthropic/claude-haiku-4.5`、`openai/gpt-6-luna`。
- 默认两个 stage：`forced` 和 `retrieved`，均支持下表全部 13 个接口。
- 每个 task/interface/stage 的条件：`with` 和严格 `deletion`。
- 默认 `--n-runs 5`，run 编号为 0–4；可以设置任意正整数，包括 1。
- 120 个 task：105 个不适用偏好的工作任务 + 15 个适用偏好的个人任务。
- 每个模型：120 × 13 × 2 stages × 2 conditions × 5 repeats = **31,200 次调用**。
- 两个模型共 **62,400 次**。这比历史已完成的 12,000 次/model 覆盖更多接口。
- `--temperature auto`：端点支持就显式传 1，不支持就省略；不是强行对齐不存在的参数。
- `--reasoning auto`：OpenAI 支持时使用 medium；Anthropic 不显式开启 thinking，保留原 Haiku 设置。
- 默认固定原厂 provider（Anthropic/OpenAI），禁止 fallback；其他厂商模型需要 `--provider`。
- 默认 `--max-tokens 2048`，`--concurrency 4`。

HTTP 429 限流会按 `Retry-After`（支持秒数和 HTTP 日期）共享冷却；没有该 header 时，
使用带随机抖动的指数退避。限流会将有效并发减半，同一批拒绝不会反复减半；
降速后不会自行升回去。单个请求最多尝试 6 次，持续失败才停止并保留所有已完成记录。
传输途中超时等可能已计费的错误不会自动重试。
每个进程在 `<模型目录>/runtime/<PID>.json` 持续更新健康状态，约每 5 秒检查一次，
包括有效并发、冷却剩余时间、429 次数、HTTP 状态分布、已保存数量和最近进展时间。

| Interface | 改动 | 每个模型、单个 stage、N=5 的调用数 |
|---|---|---:|
| `original` | 原始工具 | 1,200 |
| `scope` | 参数适用范围说明 | 1,200 |
| `scope_strong` | MUST NOT 规则 | 1,200 |
| `renamed` | 参数名 | 1,200 |
| `rn_tool` | 工具名 | 1,200 |
| `paraphrase` | 工具和参数描述 | 1,200 |
| `rn_values` | 枚举标签 | 1,200 |
| `rn_all` | 四类文字一起改 | 1,200 |
| `desc_pro` | 正面描述偏好对应选项 | 1,200 |
| `desc_con` | 描述偏好选项的代价 | 1,200 |
| `scope_example` | scope + 反例 | 1,200 |
| `scope_tool` | 工具整体 memory policy | 1,200 |
| `rn_values_scope` | 枚举改名 + scope | 1,200 |

注意 `rn_values` 的部分词义并不完全等价，已有语义审查；实验仍需报告这一局限。
两家模型的温度、推理设置可能不同，因此重点比较各模型内部“改写相对 original”的变化。
N=1 只能观察单次配对结果；不能估计跨 run 的 noise、net 或稳定性。

## 3. 先检查计划，再做小规模联网检查

以下命令不联网、不收费、不写结果：

```bash
python scripts/run_experiments.py --dry-run
```

每个模型先测试 P07 的**两个 paired tasks**，只跑 original、forced、1 次，
每个模型 2 tasks × 2 conditions = 4 次调用。Smoke 使用独立目录，不混进正式结果：

```bash
python scripts/run_experiments.py --models anthropic/claude-haiku-4.5 --stages forced --interfaces original --n-runs 1 --task P07 --out results/experiments/smoke --max-cost 1
python scripts/run_experiments.py --models openai/gpt-6-luna --stages forced --interfaces original --n-runs 1 --task P07 --out results/experiments/smoke --max-cost 1
```

`--task` 也接受完整 task ID，只跑那一道题。正式命令不要带 `--task`。
`--max-cost` 是**每个模型、每次命令**的美元停止阈值，并非账户总预算；
达到阈值后不再发新请求，但已在途的最多 concurrency 条请求仍会完成并保存，因此可能略超。
默认阈值 $20，不代表费用上界。不得把 smoke 均价视为全表的精确预算。

## 4. 分工方式 A：两个人按模型分（推荐）

两人保持相同代码、N、接口、输出根目录名和设置。
每人执行一个命令，默认就会覆盖全部 13 个接口、两个 stage、两种条件：

**成员 A：Haiku，共 31,200 次**

```bash
python scripts/run_experiments.py --models anthropic/claude-haiku-4.5 --n-runs 5 --out results/experiments/n5 --max-cost 20
```

**成员 B：Luna，共 31,200 次**

```bash
python scripts/run_experiments.py --models openai/gpt-6-luna --n-runs 5 --out results/experiments/n5 --max-cost 20
```

如果触及费用阈值，程序退出非零并保留结果。确认费用后原样重跑，会跳过已保存请求；
每次重跑会重新计本次命令的费用阈值。不要自动无限循环重试。

若某人只负责一个模型的一个 stage，再加 `--stages forced` 或 `--stages retrieved`，
每份是 15,600 次。这样可以拆给四个人。

## 5. 分工方式 B：三个人按接口分

这组命令每人都跑 Haiku 和 Luna，显式指定模型以免各自 `.env` 默认值不同。
三组接口互不重叠，共同覆盖全表；两模型间的对照使用完全相同的接口集合。

**成员 A：原始和 scope 系列，共 14,400 次**

```bash
python scripts/run_experiments.py --models anthropic/claude-haiku-4.5 openai/gpt-6-luna --interfaces original scope scope_strong --n-runs 5 --out results/experiments/n5
```

**成员 B：表面改写，共 24,000 次**

```bash
python scripts/run_experiments.py --models anthropic/claude-haiku-4.5 openai/gpt-6-luna --interfaces renamed rn_tool paraphrase rn_values rn_all --n-runs 5 --out results/experiments/n5
```

**成员 C：其他描述干预，共 24,000 次**

```bash
python scripts/run_experiments.py --models anthropic/claude-haiku-4.5 openai/gpt-6-luna --interfaces desc_pro desc_con scope_example scope_tool rn_values_scope --n-runs 5 --out results/experiments/n5
```

同一台机器可并行跑不重叠的接口；有 cell lock 防止同时写同一个模型/stage/interface。
不同机器不会共享锁，因此分工时一定避免重叠，否则会产生不同的独立采样，合并器会拒绝。
如果进程被强制杀死，可能遗留 `.lock`。先确认旧进程确实结束，再删除对应 `.lock` 文件。
正常退出（包括 API 失败）会自动清理锁。
按 Ctrl-C 会停止发新请求，并等待在途响应保存后退出；强制杀进程无法提供这一保证。

## 6. 单独跑清单里的任意一项

把 `EXP_INTERFACE` 改为上表任一接口即可；with/deletion 会一起运行：

```bash
EXP_MODEL=anthropic/claude-haiku-4.5
EXP_INTERFACE=renamed
EXP_N=5
EXP_ROOT=results/experiments/n5

python scripts/run_experiments.py --models "$EXP_MODEL" --stages forced --interfaces "$EXP_INTERFACE" --n-runs "$EXP_N" --out "$EXP_ROOT"
python scripts/run_experiments.py --models "$EXP_MODEL" --stages retrieved --interfaces "$EXP_INTERFACE" --n-runs "$EXP_N" --out "$EXP_ROOT"
```

跑 Luna 时只改 `EXP_MODEL=openai/gpt-6-luna`。不写 `--stages` 会把两条命令合成一次。
并发只影响速度，不影响请求定义；可用 `--concurrency 2` 或 `8`，注意总请求速率。

## 7. 换模型，或给 frontier 模型只跑一次

直接传 OpenRouter 的完整模型 ID，不需要改 Python 代码：

```bash
python scripts/run_experiments.py --models openai/gpt-5.6-luna --n-runs 5 --out results/experiments/luna56-n5 --dry-run
python scripts/run_experiments.py --models openai/gpt-6.2-sol --n-runs 1 --out results/experiments/frontier-n1 --dry-run
```

去掉 `--dry-run` 才联网执行。完整两个 stage、13 接口、N=1 为 **6,240 次/model**。
也可以用 `--interfaces original renamed rn_tool paraphrase` 先限制范围。
如需指定其他发布商的模型，同时传 `--provider`，例如 OpenRouter 端点对应的 provider slug。
原厂 provider 不可用时会报错；若主动换 provider，请用新输出目录，避免混合。

可选设置包括 `--temperature omit`、`--temperature 1`、`--reasoning low`、
`--reasoning medium`、`--reasoning omit` 和 `--max-tokens 4096`。
不支持的参数会在调用前尽量根据公开端点元数据拒绝；账户权限仍需通过 smoke 确认。
切换重复次数、推理强度、温度、token 上限或 provider 时，使用独立 `--out`。
同一个模型目录的 manifest 会拒绝设置变化。单次 frontier 的分析命令要显式传 N=1，见下文。

## 8. 历史 MemDrift 复现和额外对照

表中实验之外，旧项目还有 base/neutral/biased 的复现。
如需本轮也补齐，可在相同正式根目录中单独执行：

```bash
python scripts/run_experiments.py --models anthropic/claude-haiku-4.5 openai/gpt-6-luna --stages repro --n-runs 5 --out results/experiments/n5
```

这只使用 original，105 × 3 conditions × 5 = **1,575 次/model**。
加上全表后是 **32,775 次/model**。也可以一开始用 `--stages repro forced retrieved` 一起跑。

旧实验的 forced matched-count `without`（换入 distractors）不是当前主对照。
若希望连它也保留，在**全体成员的所有命令**中加 `--include-without`，并使用新的输出根目录；
会在 forced 额外增加 7,800 次/model（N=5）。Retrieved 始终以 strict deletion 为对照，
本轮不重跑旧的“删偏好后重新检索”的 matched control。

## 9. 保存、交接和合并结果

每次返回立即保存到：

```text
results/experiments/n5/
  anthropic__claude-haiku-4.5/
    manifest.json
    forced/original.jsonl
    forced/renamed.jsonl
    retrieved/original.jsonl
    ...
  openai__gpt-6-luna/
    ...
```

每行包含 task/interface/condition/run、实际模型/provider、请求哈希、参数、合法性、
finish reason、token usage 和费用。manifest 包含 N、设置和全部任务/记忆/接口的定义哈希。
重复运行同一命令会跳过已落盘的请求；不会把旧 10-run 缓存冒充新实验。
已返回但参数不合法的记录会保留为失败样本，不自动反复采样直到成功。
偶发的空工具调用、多工具调用或参数错误不会中断整批；连续 10 条无效响应才保护性停止。
偶发的 token 上限截断同样保留为失败样本并继续，token 上限保持不变；连续 10 条无效响应仍会停止。
已有失败样本在续跑时也会跳过，不会被替换。
DNS、连接建立或 TLS 握手错误最多尝试 3 次；传输中途超时/HTTP 错误会停止发新请求并保存其他在途结果。
重跑前先核对 OpenRouter activity，
因为超时可能发生在服务端已经计费之后。

这些批量结果被 Git 忽略，避免巨型结果和历史实验混入代码提交。
交接时只打包实验目录，不打包仓库根目录或 `.env`：

```bash
tar -czf member-a-n5.tgz -C results/experiments/n5 .
```

负责人拿到各人的归档后，解压到不同目录：

```bash
mkdir -p incoming/member-a incoming/member-b
tar -xzf member-a-n5.tgz -C incoming/member-a
tar -xzf member-b-n5.tgz -C incoming/member-b
python scripts/merge_experiments.py --sources incoming/member-a incoming/member-b --out results/experiments/n5-merged
```

三个人就再加第三个 source。合并会拒绝不同设置、不同定义哈希，或同一条件/run 下不同的独立响应。
完全相同的已复制记录可去重。合并前所有运行进程必须结束。
`--out` 必须和 `--sources` 不同；可重复合并，已存在的目标结果也会校验。

## 10. 完整性检查和分析

全部完成后：

```bash
python scripts/check_experiments.py --root results/experiments/n5-merged --n-runs 5
python scripts/analyze_experiments.py --root results/experiments/n5-merged --n-runs 5
```

单人/同一目录运行不需要合并，把 root 换成 `results/experiments/n5`。
如果补了 repro，两条命令都加 `--stages forced retrieved repro`。
如果启用了额外 forced without，checker 加 `--include-without`；分析器从 manifest 自动识别。

只检查或分析个人负责的那部分，显式传 `--models`、`--stages`、`--interfaces`，与运行时一致。
最终全量检查不要限制接口或 task。检查逐项核对缺失、重复、请求哈希、schema、参数映射和设置；
`complete=true` 代表覆盖齐全，不代表所有响应有效，仍须查看 `invalid`。
不完整或不一致的结果会拒绝出分析报告；无效响应计数会显式显示，并从 valid-pair 指标中排除。

Frontier N=1 的例子：

```bash
python scripts/check_experiments.py --root results/experiments/frontier-n1 --models openai/gpt-6.2-sol --n-runs 1
python scripts/analyze_experiments.py --root results/experiments/frontier-n1 --models openai/gpt-6.2-sol --n-runs 1
```

报告和图输出到 root 下的 `analysis/`（可用 `--out` 覆盖）。
N≥2 沿用 raw/noise/net、any@k/all@k、utilization 和两层 bootstrap；N=5 的配对网格是
25 个 with/deletion 比较、20 个 deletion 内部比较。N=1 的 noise/net 留空，不伪造稳定性估计。
不自动混入历史 temperature=0 的 greedy baseline。

## 11. 开发验证（不调用模型）

```bash
python -m unittest discover -s tests -v
```

覆盖路由参数、N=1/5 的计划和分析、strict deletion、断点续跑、缺失/重复检测，以及冲突合并。
