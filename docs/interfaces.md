# 运行与配置指南

准备 Python 3.10+。本地文件分析使用内嵌 DuckDB，仅 ES 方案需要 Elasticsearch 8.x。在仓库根目录执行 `python -m pip install -e .`。
指标与渲染见[技术与维护](architecture.md)。请求和响应格式见[对接方接口规范](integration.md)。

## 1. 命令行与服务启动

用 `terminator <命令>` 或 `python -m terminator <命令>` 运行。用 `terminator <命令> --help` 查看[参数](../src/terminator/cli/commands.py)。

| 命令 | 用途 | 可选参数 |
|---|---|---|
| `import --input <路径>` | 按方案绑定将文件或目录导入本地数据集或 ES | `--profile`、`--recreate-index` |
| `report` | 用当前数据版本或原有索引重出报告 | `--profile`、`--start-date`、`--end-date`、`--no-timestamp` |
| `run --input <路径>` | 导入后生成报告 | `--profile`、`--start-date`、`--end-date`、`--recreate-index` |
| `watch` | 递归扫描、导入、生成并按配置推送 | `--scan-dir`、`--interval`、`--state-file`、`--log-dir`、`--once`、`--recreate-index` |

日期按 `YYYY-MM-DD` 传入，起止日都计入。CLI 接收字符串，请先校验日期。`report` 和 `run` 默认写入项目的 `outputs/report_YYYYMMDD_HHMMSS/`，`report --no-timestamp` 直接写入 `outputs/`。同一批数据改版后运行 `report` 即可。日志默认在当前工作目录的 `logs/terminator.log`。

### 启动网页和对话服务

各进程分开启动。先在项目环境执行 `python -m pip install fastapi uvicorn python-multipart ruamel.yaml`。

| 服务 | 工作目录 | 启动方式 |
|---|---|---|
| [API](../src/terminator/api/app.py) | 仓库根目录 | `python -m uvicorn terminator.api.app:app --port 8010`。用 `GET /api/health` 核对版本和方案目录 |
| [网页](../web/package.json) | `web/` | 首次执行 `pnpm install`。开发用 `pnpm dev`，部署时先 `pnpm build` 再 `pnpm serve` |
| [对话服务](../tools/pi-sidecar/server.mjs) | `tools/pi-sidecar/` | 需要网页问答时执行 `npm install` 和 `node server.mjs`。默认端口 `8791`，健康检查用 `GET /health` |

[网页开发服务器](../web/vite.config.ts)和[静态服务器](../scripts/serve_dist.mjs)默认监听 `5180`，把 `/api` 转发到 `8010`。

- `POST /api/reports/run` 返回 `jobId`。用 `GET /api/reports/jobs/{job_id}` 查看 `logs` 和 `outputs`。任务记录随 API 进程退出而丢失。
- 从表格新建时选「本地文件分析」。导入沿用字段池映射，每批成功写入一个新版本。命令行默认追加，`--recreate-index` 在本地表示完整替换并保留先前版本。备份时暂停写入并一同复制方案与 `data/datasets/`。本地只支持[通用聚合和已适配的派生](architecture.md#通用指标与数据源)，不访问 ES。
- 新建通用分析会在执行失败时停止并说明原因。传统网页报告的 ES 前置探测只检查 TCP 连接。探测失败会用示例数据生成文件，章节叙事仍可能调用模型。探测通过后，认证、索引或查询错误仍可能导致任务失败。交付前核对任务日志和数据来源。
- `GET /api/reports/preview` 返回 `mock` 和 `mock_reason`，加 `refresh=true` 可跳过指标缓存。真实预览缺失的块数据保留为空。单指标试跑另有自己的 `mock` 标记。
- 新建方案的示例由已声明字段类型、列别名与统计期间在本机生成，不读取用户原始记录或调用模型。非严格方案结构视图的示例块带 `sample:true`；要求真实数据的方案不自动显示示例，用户可以通过“示例数据”明确切换。主动选择示例及允许回退的旧方案保留整页 `mock:true`。通用聚合、计数、日期趋势（含子分组）、频次/嵌套分组、区间统计及这些示例的结果投影可复用同一份最多 24 条的合成数据；无法解释的模块继续显示空示例，不猜测口径。严格真实取数路径保持原有禁止回退的规则。
- 打开报告时先用 `GET /api/reports/preview?profile=<方案>&structure=true&reuse=true` 读取正文结构。只在数据版本、指标、规则、运行配置和统计实现均能核对时返回上次真实取数结果。新生成的完整聚合缓存不受纯前端改动或应用版本号变化影响；原有不带统计实现证明的缓存只在原应用版本内匹配，首次跨版需主动取数一次。没有匹配结果时只显示结构，不重新计算。再用 `GET /api/profiles/{name}/editor-context` 读取指标与字段候选。只查看时不用预读台账或模块目录，写入前仍须读取完整配置及版本。

### 查一轮对话和后端日志

API 在 `logs/api.log` 中每个请求写一条结束摘要，响应头 `X-Request-ID` 对应其中 `id`。对话另返回 `X-DAT-Turn-ID`，同一轮的工具、提案和前端回执都写这个轮次标识。搜索时使用结构字段，不粘贴用户原文。

```bash
grep 'turn_id=0123456789abcdef0123456789abcdef' logs/api.log
grep 'id=0123456789abcdef0123456789abcdef method=' logs/api.log
grep 'operation=0123456789abcdef0123456789abcdef' logs/api.log
```

流式记录分别显示 `status`、`transport`、`business`，并以 `done=true` 判定 `business=success`。`error`、`missing_done`、`client_disconnect` 和 `cancelled` 都不会标成成功。工具记录包含调用 ID、类别、终态和耗时；前端接受、拒绝、撤销、重做、保存回执通过 `chat_receipt` 记录。日志不写查询串值、请求体、提示词、回复正文、工具参数或返回值；候选值、方案内容和操作凭据仍应只留在受控的本机环境。

## 2. Python SDK

`terminator.profiles()` 跳过名称以 `.` 或 `_` 开头的目录。已知名称的下划线方案可用 `open_profile(name)` 直接打开。先按[借阅示例](architecture.md#1-配置一份-profile)建档并导入数据，再运行以下代码。每次选择独立输出目录。

```python
from pathlib import Path
import terminator

with terminator.open_profile("demo_loans") as profile:
    print(profile.preview_metric("by_kind"))
    job = profile.start_report(Path("outputs/demo_loans_sdk_001"))
try:
    outputs = job.wait(timeout=60)
except TimeoutError:
    outputs = job.wait()
for key, path in outputs.items():
    print(key, path)
```

- [指标试跑](../src/terminator/analysis/metrics/execution.py)执行目标指标及其依赖，返回结果字典。遇到标有 `REQUIRES_LLM` 的目标或依赖时会抛出 `AnalysisError`。未标记的模块仍可能调用模型。只需统计时可选 `count_total` 或 `terms_distribution`。
- `profile.analyze()` 返回 `ReportData`，不写文件。`profile.generate_report(output_dir)` 同步写报告。两者和 `start_report()` 均接受 `start_date`、`end_date`。
- [SDK](../src/terminator/sdk.py) 在当前进程内串行执行后台报告。`start_report()` 返回 `ReportJob`，退出 `with` 后任务继续。进程重启后任务丢失。
- 用 `job.done()` 轮询。`job.status` 依次为 `queued`、`running`，最终为 `succeeded` 或 `failed`。`wait()` 与同步生成均返回 `dict[str, Path]`。
- 等待超时抛出 `TimeoutError`，任务继续，可再次 `wait()`。生成失败时 `wait()` 抛出 `AnalysisError`。
- `open_profile(name, settings=...)` 可传入 `Settings` 配置本次 ES 和章节叙事客户端。自行读取全局模型配置的指标仍沿用进程设置。

## 3. 环境变量

[Settings](../src/terminator/config/settings.py) 按字段取值，优先级从高到低为构造参数、进程环境、项目 `.env`、上级目录 `.env`、代码默认值。
`PUT /api/settings` 仅接受设置页列出的键。已有密钥时，更换模型地址需同时提交新地址对应的密钥。若进程变量覆盖了提交的服务地址或密钥，需先在部署端调整。Elasticsearch 已配置账号和密码时，也请在部署端一并更换地址与凭据。校验通过后原子替换项目 `.env`，重载当前 API 进程的设置并重置模型客户端。用 `GET /api/settings` 的 `effective` 核对模型配置。单独运行的监听器需重启。

| 配置项 | 取值与作用范围 |
|---|---|
| `REPORT_PROFILE` | [方案加载器](../src/terminator/config/profile.py)依次取 `--profile` 目录、进程环境、内置默认目录。`watch` 用进程环境指定方案 |
| `TERMINATOR_PROFILES_DIR` | SDK 优先用进程指定的根目录，否则选包内 `profiles/`，不存在时用仓库 `profiles/`。选定目录后找不到方案会报错。API 固定使用仓库 `profiles/` |
| `ES_URL`、`ES_VERIFY_CERTS` | 客户端读 `Settings`，默认 `http://localhost:9200`，证书校验默认开启。网页[前置探测](../src/terminator/api/modules.py)也使用同一份 `Settings` 中的 `es_url` |
| `ES_USERNAME`、`ES_USER`、`ES_PASSWORD` | 用户名优先取 `ES_USERNAME`，兼容 `ES_USER`。用户名和密码齐全时启用基本认证 |
| `ES_INDEX` | 导入和分析优先取方案 `data.yaml` 的 `es_index`，缺省时用 `ES_INDEX` |
| `OUTPUTS_DIR` | 监听报告根目录，默认 `outputs`。手动命令和网页报告使用项目 `outputs/` |
| `WATCH_SCAN_DIR`、`WATCH_STATE_FILE`、`WATCH_LOG_DIR` | 直接读进程环境。`--scan-dir`、`--state-file`、`--log-dir` 分别覆盖对应值 |
| `PI_SIDECAR_URL`、`PI_SIDECAR_PORT`、`PI_SIDECAR_API` | API 用第一个变量定位对话服务。后两个变量设置对话服务的监听端口和回调 API 地址 |

## 4. 模型与提示词

[报告客户端](../src/terminator/llm_client.py)与 [AI 对话](../tools/pi-sidecar/README.md)共用 `LLM_BASE_URL`、`LLM_MODEL` 和 `LLM_API_KEY`。基础地址保留服务要求的版本前缀，模型名按服务商提供的完整 ID 填写。旧的 `PI_CHAT_MODEL` 已停用。网页「查看可用模型」按同一鉴权读取 `GET /models`，网关未提供列表时可手动填写。

更改设置后，下一份报告和下一轮对话采用新配置。对话服务使用内存中的模型和本轮临时授权，实际请求由 DAT API 发出，不读取用户 Pi 的模型、权限或默认值。升级时请同时重启 API 与对话服务，并让 `PI_SIDECAR_API` 指向签发授权的同一 API 进程。

| `LLM_PROTOCOL` | 自动追加的路径 | 默认认证头 |
|---|---|---|
| `openai-chat`（默认） | `/chat/completions` | `Authorization`（Bearer） |
| `openai-responses` | `/responses` | `Authorization`（Bearer） |
| `anthropic-messages` | `/messages` | `x-api-key` 和 `anthropic-version` |

- `LLM_AUTH_TYPE` 默认 `bearer`。网关要求专用认证时设为 `x-server-param`，优先使用 `X-Server-Param` 头。
- `LLM_TIMEOUT_SECONDS` 默认 120 秒，分别约束连接和读写。超时或传输异常会重试一次。报告的 `LLM_STREAM` 默认关闭，仅 `openai-chat` 支持 SSE，按 `delta.content` 拼接正文。
- `openai-chat` 可用 `LLM_REASONING_EFFORT` 指定推理档位。未指定档位和模板参数时，`LLM_DISABLE_THINKING=true` 默认传入 `enable_thinking=false`。
- [章节叙事](../src/terminator/narrative/builder.py)从 `narrative.yaml` 读取 `prompt_path`。`fields` 填 `ReportData` 顶层属性名，新增指标 ID 不会自动变成同名属性。`extra_narratives` 的 ID 以章 ID 开头，`for_each` 可遍历顶层字典属性。
- `llm.max_attempts` 默认 3 轮，`llm.retry_payload_variants` 默认每轮 2 种。第一种显式关闭思考，第二种省略模板参数，这项差异仅对 `openai-chat` 生效。`llm.validator` 可指定校验脚本。
- 提示词为空、模型不可用或重试耗尽时读取 `fallback_path`，读取失败则返回空串。路径相对方案目录。指标自己的提示词和兜底由各模块处理。
- 网页问答要求所选模型支持 SSE 和工具调用。「测试报告与对话」会分别发送一条短消息，对话测试带工具定义，不执行工具。DAT API 与对话服务的结构化运行日志只记模型、阶段、工具名、标识、耗时和终态，默认不记提示词、原始数据、模型回复或工具参数。分享其他业务日志前仍需先脱敏。

## 5. 导入、监听与推送

[导入器](../src/terminator/data/importer.py)按 `data.yaml` 的 `identity_fields` 顺序取值并计算摘要作为 `_id`。未指定或有任一键缺失时使用整行内容摘要。单文件内相同键按出现次序加后缀。同一文件原样重试可更新同一批记录，修改无主键行的内容可能新增记录。

网页「导入数据」可一次选择一个 ZIP（压缩包最多 512 MiB，解压后合计 1 GiB，最多 1,000 个条目，包内 XLSX 展开合计最多 8 GiB，工作表 XML 单项最多 1 GiB，合并结果最多 4 GiB）。子目录内的 XLSX 和 UTF-8 CSV 按路径排序，以首张有效表为基准。列顺序可以不同，中英文列名须先在 `field_aliases` 中关联到同一字段。确认前展开部分对齐和跳过清单：缺列留空，多列丢弃。包内同一完整主键以后行为准，缺键时保留整行摘要和重复后缀。每月追加选「合并更新」，只用完整数据重建。详见[接入规范](integration.md#44-将数据写入方案索引)。

**`--recreate-index` 会整份替换。** 先备份，暂停同一索引的其他写入。重建先写临时索引，零成功或存在拒写行时不替换。已有索引在副本核对完成后才进入替换阶段。若恢复未完成，保留副本并按日志核查，切勿直接重试。`watch` 对每个待导入文件分别执行，需要保留历史数据时请省略该选项。

[常规查询](../src/terminator/agent_core.py)同时应用日期范围和 `data.yaml` 的 `target_month`。`scope: all` 使用全索引查询。`terms_distribution.size` 控制分组桶数，ES 查询顶层的 `size` 控制单批文档数。全量明细可用 `__scroll__` 分页。
[日期窗口](../src/terminator/analysis/metrics/standalone/configurable_daily_common.py)依次取 `report_date`、查询起日、明细最新日。`window_days` 控制当期和前期长度，`cumulative_start_date` 指定累计起点。

1. [监听器](../src/terminator/watchers/final_output_watcher.py)在 `WATCH_SCAN_DIR` 下递归查找进程变量 `WATCH_FILENAME` 指定的文件，默认 `final.xlsx`。CLI 的 `--interval` 默认 600 秒，会覆盖 `WATCH_INTERVAL`。`--once` 只扫一轮，仍会导入和推送。
2. 监听器按绝对路径、大小和修改时间去重。手动导入跳过这项检查。状态文件和日志默认为 `logs/watcher_state.json` 和 `logs/terminator_watcher.log`，相对路径从 `OUTPUTS_DIR` 的父目录起算。
3. 监听导入有失败行时跳过生成和推送。导入或生成失败的文件下轮重试。手动 `run` 收到部分失败结果后仍会生成报告。
4. 只有 `watch` 自动[推送](../src/terminator/upload/pipeline.py)。`UPLOAD_REPORT_ENABLED` 默认关闭，设为 `true` 才启用。缺少 `SFTP_HOST` 或没有 HTML 时跳过推送。
5. [打包器](../src/terminator/upload/packer.py)选取本次首份 HTML，默认不附加工作簿。如需附件，设置 `SFTP_TRACE_GLOB` 或 `SFTP_STATS_GLOB`，每项只取输入目录中按名称排序的首个匹配文件。Word 和台账留在本地。
6. 用 `SFTP_USER`、`SFTP_PASSWORD` 登录，`SFTP_PORT` 默认 `22`。`SFTP_FILENAME_PREFIX` 默认为 `report`。在 `SFTP_UPLOAD_DIR` 中查找推送当天的最大序号，加一后用于 [ZIP 文件名](../src/terminator/upload/naming.py)，从 `001` 起。
7. [上传器](../src/terminator/upload/sftp_uploader.py)先写带 `.sftptempfile` 后缀的文件，完成后改为正式名。**推送失败仍标记为已处理。** 本地报告保留，后续扫描不会自动补推。

## 6. 本机邮件订阅

[订阅服务](../src/terminator/subscriptions.py)默认关闭，独立于编辑器和 `watch`。它按方案原有范围重新生成报告，把 SDK 返回的全部产物作为附件发送。不会导入数据或切换账期。先核对正式报告的内容，再为每份方案指定允许接收全部附件的邮箱。

在仓库外创建仅管理员可读写的 `mail.yaml`。示例指向不向外转发的本机测试接收器。

```yaml
enabled: false
host: 127.0.0.1
port: 8125
sender: reports@example.test
recipients:
  mock_library: [reader@example.test]
```

- 准备好接收器后改为 `enabled: true`，执行 `python -m terminator.subscriptions --config /path/to/mail.yaml`。仅 `127.0.0.1` 走明文且不登录。远端需 STARTTLS 和可信证书，默认端口 587，需要登录时由进程环境提供 `DAT_SMTP_USER` 和 `DAT_SMTP_PASSWORD`。
- 打开[本机管理页](http://127.0.0.1:8176/)，可用 `--port` 改端口。仅供可信单用户电脑使用，本机其他用户也可操作，勿转发。每份配置只开一个进程，改配置后按 Ctrl+C 等任务结束再重启。
- 选择方案和邮箱，按本机时间每天、周一至周五或每周指定日执行。同一订阅同一分钟最多自动执行一次，创建或恢复恰逢目标分钟也可能触发。关闭页面不影响调度，停机不补跑。
- 暂停后仍可手动发送。执行或排队期间需等任务结束再操作。退订保留历史。页面显示最近 50 次运行，耗时包括排队。“已交给邮件服务器”仅表示 SMTP 接受，失败或中断后先核实再重发。
- 配置旁的 `mail.subscriptions/` 保存订阅、运行记录及 `reports/` 下的报告副本。限制访问权限，按需清理过期副本。


### 本地汇总行查看明细

本机管理员在 `data/table_access.json` 中按方案名、指标 ID 授权，默认关闭。以下示例只允许 `sales` 方案的 `by_store` 指标按区域和门店共同匹配，数据集标识替换为本机实际值。若指标有 `filters`、`period` 或方案有 `row_filters`、`target_month`，在同级写入完全一致的配置。配置仅适用于受信任的本机部署，对该服务的所有使用者生效。

```json
{"sales":{"by_store":{"dataset":"ds_…","keys":{"region":"region","shop":"store"},"fields":{"order_no":"订单","amount":"金额"}}}}
```

当前支持本地 `aggregate` 的文本、整数分组键，键名映射到原始字段。时间分桶、逐度量条件、派生结果与示例不提供下钻。重新取数后在普通表格属性展开「查看行明细」，勾选字段，保存并重新取数。临时查看不改变成品。详见[接入规范](integration.md)。

### 本地辅助字典与业务键核对

本地 DuckDB 方案可在编辑器的数据状态菜单打开「数据源与辅助字典」，查看主表与独立辅助字典的版本、字段和行数。主表继续使用原导入流程；辅助字典接受单个 UTF-8 或 GB18030 CSV（最多 12 MiB、100,000 行、64 列），例：`编号,区域`。辅助列按原文本保存，包括编号的前导零。替换字典只更新该方案的字典版本；缺少原有字段会拒绝更新并保留上一版。

- 导入前可检查原始 CSV 的单列或联合候选键。输入列名并点「检查文件（不导入）」，不会修改数据。用「检查候选主键」指标可对当前主表或字典的有效版本生成报告。
- 「关联辅助字典与对账」指标接受按顺序配对的业务键和要补充的字典列。左关联保留主表未匹配行；内关联只保留匹配行。右侧候选键重复时阻止关联并列出冲突键，不扩行或任取一条。两边键类型应一致，编号建议在主表也设为文本。
- 关联明细是 `rows`，可按选中的辅助字段精确筛选或分组（`groupRows`）。报告表格在「属性 → 数据行」选 `auditRows` 可查看空键、孤立键、未使用字典键。匹配率以当前主表范围全部行为分母（含空键），与仅展示匹配行是两回事。明细样例有上限，汇总按全量；超过读取上限会提示缩小范围，不返回近似对账。


### 数据质量和按业务键选择记录

- 「按字段检查数据质量」可检查主表或辅助字典。为每列选择文本、整数或数值；可再加包含边界或可选值。未填、格式不符、超界各自计数，两个字段同时有错也只算一条问题记录。整列缺失单列提示；主表数值/日期已转换成空值时，没有原始证据就标“证据不足”。需区分原始空与格式错误时，可检查以原文本保留的辅助 CSV。
- 「按业务键保留最新或最早」选择一列或联合键、业务时间和可选数值版本。业务时间并列时选最大版本；再并列或关键排序值缺失会保留全组待核对，不按导入顺序猜。空键分别保留。选“关闭（保留全部）”恢复可见原行，统计不会改写主表，也找不回导入阶段已被替换的旧记录。
- 两个指标都可保存进方案并生成报告。去重结果提供 `rows`（保留行）、`summaryRows`（汇总）和 `auditRows`（需要核对的业务键）；字段质量的 `auditRows` 只给少量源行位置和类型，不返单元格内容。


### 本地字段去重：精确与估算

「字段去重（精确或估算）」在本地主表当前可见范围内检查一个列，排除空值。默认精确；显式切到估算后，可把样本容量设为 128–16384（默认 2048），较大的容量使用更多内存。预览和报告均标出估算、容量及有效行数，即使小数据的估值恰好等于精确值也不改标。样本容量不是误差上界。联合键请选择已有的精确去重，本估算入口不支持组合键，不将精确请求自动降为估算。


### 为本地来源增加清洗分析列

用「生成可核对的清洗列」指标选择主表或辅助字典的原字段，并命名新列。规则依次处理首尾空白、精确别名映射（每行一个“别名 => 标准值”）、替代真正缺失值。保留每行原值，文本和数字的 0 都不会被填掉；空白串与缺失值分别处理。报告可选择 `rows` 逐行对照、`groupRows` 按清洗结果分组或 `auditRows` 查看少量规则命中样例。

可在该表格的右侧属性点「编辑清洗规则」，关闭或启用去空白后刷新真实取数。要撤下派生列可关掉「生成清洗列」，原列仍可看；如果下游指标、报告表格或台账配置已经明确引用该列，界面先列出受影响的配置，请先改绑定再关闭或改名。编辑不会重写原始数据或另加一份指标。


### 本地批量交付工作区

「生成报告 → 批量报告」不改原来的单份生成、未保存草稿或编辑位置。在本地 DuckDB 方案的 `data.yaml` 声明 `batch_delivery` 后才开放。它是同一台机器上由项目操作者生成获准文件的入口，不是收件人登录系统，不自动发送文件。无白名单、无真实数据、已变更的输入或有阻断项的清单，都不生成批次。

- `region_field` / `store_field`：本地明细中两个文本标识列。门店的身份由其稳定配置 ID 以及数据中的「区域 + 门店」共同核对，而不是显示名。
- `recipients`：各项含 `id`、`label`、`kind`（`headquarters`、`region`、`store`）；非总部项另含 `parent`（上级稳定 ID）及 `value`（明细使用的标识）。`allowed` 是操作者配置的获准生成对象 ID 白名单；未列入的门店即使在同一区也不参与核算。
- `roles`：各项含 `id`、`label`、`kind` 和可选 `recipients`（版本仅允许的接收对象 ID）、`summary_only`、`formats`。每个角色的 `blocks` 为列表，各项配置 `id`、`label`、原方案 `metric` 和可选 `type`（`summary`、`table`、`chart`）或 `detail`。简报拒绝分组明细。顶层 `formats` 允许配置 HTML、Word（`docx`）和 Excel（`xlsx`）。
- 预览与成品共用明确选择的角色范围、内容和本地快照，按授权数据重新执行现有通用聚合，不使用模型、示例回退或全区缓存。前端的内容、文风选择不改原方案；清单与实际文件对应。当前每批最多 32 份，普通块至多 250 个完整聚合分组、明确获准的明细块至多 10,000 行、全批合计最多 50,000 行。超过上限或缺指标都要缩小范围或调整配置，不将截断表示为完整。
- 在角色的「输出与命名」可在已经获准的格式内选择，修改本批显示名和文件名；规则支持 `{period}`、`{role}`、`{recipient}`、`{recipientId}`、`{versionId}`，扩展名由格式决定。每份显示预定文件名，重名（含大小写等价）、空名、保留名称或过长时阻止确认。批次目录独立，同名新批不会覆盖旧文件。
- 「确认本批范围」展示期间、数据版本、每份范围和有效筛选。点击「锁定范围并生成」方可发布本地文件，取消不会生成。确认前输入变化要重新核对；确认后的新规则不改旧批事实。交付时和每次下载都按当前权限校验，授权失效的项不会提供文件，其他仍获准的项可正常交付。
- 预览只返回少量样例和完整行数，成品使用已核对的全量。每次核对按对象创建独立获准子集，只有同一对象在同次核对的多个角色共享该子集，且核对结束即清理。切换对象需按新的范围重新取数。
- 清单分项可打开「查看版式预览」，在获准格式中切换。Word 使用浏览器近似其分页，HTML 使用实际正文，Excel 按实生成工作簿后在浏览器看工作表；格式预览每块最多 40 行不发布正式成品，关闭后保留原选择。预览出现数据、规则或权限变化需重新核对。明确允许正常无记录的分组块可配置 `allow_empty: true`，并显示“当前范围无此类记录”；缺指标仍是阻断。

批量正式成品：`GET /api/batch-reports/{name}/{batch}/files/{file}` 逐次核对当前授权与批次文件，`?view=true` 读取同一份成品的格式视图（Excel 仅展示可见工作表前 40 行）；文件缺失不回退到别批同名文件。
批量打包：`GET /api/batch-reports/{name}/{batch}/package?organization=…` 返回含未纳入项的文件清单；向相同路径 POST 预览令牌与组织生成 ZIP。按清单打包并二次核对访问，最多 64 MiB，不留压缩包副本、不发送。

批次历史：`GET /api/batch-reports/{name}/history` 支持按期间、组织筛选和分页，`GET /api/batch-reports/{name}/history/{batch}` 读取指定结果及当批数据版本和规则；按当前权限筛选，缺失文件不补算，授权不完整时不返回早期完整规则与计划。新建批次必须重新核对范围和规则。

批量任务：`POST /api/batch-reports/{name}/confirm` 的 `background: true` 在锁定原数据与规则后返回批次 ID，后台逐格式生成；旧同步调用兼容。用 `GET /api/batch-reports/{name}/{batch}/progress?q=…&status=…&offset=…&limit=…` 查看任务、分类汇总和最多 50 条分项，不打包正文。每个批次有独立可恢复的清单；刷新不会启动新批。服务中断后恢复读取会将未完成的分项明确标为中断，避免假报成功。

向 `POST /api/batch-reports/{name}/{batch}/retry` 传空对象可重试获准的失败项，或传 `entry` 与可选 `format` 指定分项。任务只读原批渲染输入、重新检查当前权限，同批同时只能跑一个任务；成功文件和生成时间不变。原批输入丢失时必须新建。批次上限 384 份并保留 50,000 行上限，工作进程同时生成一批、最多接纳 4 批（含执行中的批）。

**区域授权对标**：批量方案的 `batch_delivery.references` 可登记由数据负责人审批、独立发布的总部百分比均值。它不是本区重算外区数据的入口。示例：

```yaml
references:
  - id: january-company
    metric: complaint_rate
    period: '202601'
    version: 1
    field: complaint_pct
    month_field: order_month
    value: 2.31
    precision: 2
    outside_samples:
      east: [2260, 1810]
```

其中 `version` 是交付所用本地数据版本，`outside_samples` 是发布方审核后按获准区域登记的域外各店有效样本数，不附门店身份。一个指标只允许一个固定全公司汇总，重复发布、窄样本（至少两家域外门店，每家至少 20 个有效值）、额外组合筛选、非同字段/期间/版本都不提供对标；本区至少有 20 个同口径有效值。初版仅支持单一无额外筛选的百分比均值，最多两位小数。不得用未经审批的数值或样本声明代替正式发布，应用不会读取域外明细反向验证声明。下载与 ZIP 均按现行许可重查；期间或参照授权变更后不能重新获取含旧参照的成品，仍可生成不含对标的本区报告。

`POST /api/batch-reports/{name}/review` 中的 `references` 是按角色 ID 指定参照 ID 的字典，默认空；工作区只列出可能获准的角色选项，最终逐个区域验授权。确认后按同一份结果渲染 HTML、DOCX、XLSX，仅输出本区均值、参考值、期间及口径，不输出外区样本、计数、链接或隐藏数据。

**独立 AI 摘要（选择性功能）**：档案维护方可在某个批量角色设置 `summary_evidence`，最多列出 6 个该角色的标量摘要块 ID。它不是通用模型权限，不支持明细或附件。操作者还须为当批角色明确打开“另生成一份 AI 摘要”（`review.summary_roles`），并在最后确认窗口确认，再按 `confirm.background: true` 启动。只在实跑时发送本对象允许的汇总数值和证据编号至已配置的报告模型；预览不访问模型，不发送其他对象、名单、原始记录、证据正文，也不会把认证凭据放进提示词。下一批默认关闭。核对回执的 `fileCount` 仅计普通文件；另用 `summary.requested/planned/limit/overLimit` 返回摘要申请数、计划数、单批上限 16 及是否超限。超限不签发确认凭证、不自动丢弃接收对象或部分生成摘要；可缩小摘要范围或点“仅生成普通文件”，保留原接收范围与其他设置，重新核对再确认。

模型仅可从本次给出的证据编号中选 1–3 项，或标注需要人工复核；生成的摘要 HTML 使用后端原始数字和引用，不接受模型发明的自由文本、数字或来源。摘要是独立输出槽 `summary`，超时或校验失败只影响摘要；可与普通格式分开重试，不重做正文。下载和 ZIP 按当前获准的摘要证据重新核对；撤销摘要白名单后不影响普通报告。换模型服务须建新批次并重新确认。每批最多 16 个摘要，输入不带前一份会话/结果，应用不缓存模型回答，也不在日志中写模型输入内容。协议隔离可用本机受控服务测试，正式运行前另验实际配置的模型行为与质量。

### 归档续做报告的数字依据

在已取真实数据的本期归档续做方案中，从绑定数字、门店投诉表或趋势月份打开「数字依据」。正文手填值不能自行变成引用。依据使用方案确认的同一数据版本和订单去重口径；只有已配对且同口径的历史汇总可回读，不重新计算过去。缺少历史说明、无有效订单、无法打开历史明细、没有明细授权分别显示。

订单明细复用本机管理员维护的 `data/table_access.json`，默认不开放。为正式归档方案使用以下独立条目，不改变普通表格下钻配置：

```json
{"history_…":{"archive_order_evidence":{"dataset":"ds_…","version":1,"month":"2026-06","scope":["area"],"row_filters":[{"field":"order_status","op":"ne","value":"取消"}],"expires_at":"2026-07-04T12:00:00+08:00"}}}
```

`area` 表示明确授权同一期、同版本的整个报告范围；只授权单店时从该版依据的 `choices[].store` 取稳定标识，不加入 `area`。要为同方案同时保留多个明确许可，可将 `archive_order_evidence` 写成 `{"grants":[<每版一条完整许可>]}`；仍按数据集、版号、期次、范围、行过滤及到期时间逐条匹配。移除某版许可、缩小现有方案范围或到期后立即停止读取对应明细；发布新数据不会给任何旧档增加授权。

在「正式交付检查 → 查看历史交付版本」打开生成过的交付件，再从显示的数字进入依据。新交付回执内部绑定生成时实际使用的本地数据版本、文件 SHA-256 和统计口径，不复制原订单到交付件，也不使用当前数据替代旧档。归档交接被移除、确认来源失效、方案绑定或行级可见范围改变时，历史入口也不能绕过这些限制。只撤销订单许可并不隐藏原有获准查看的汇总或交付件。旧档只有汇总、原版本不再留存或无法证明仍是原件时，继续显示获准的归档汇总；历史来源暂时打不开时单独提示重试。 普通 Elasticsearch 成品目前不通过此本地归档续做入口留存订单版本，不以实时查询补齐旧版。当前许可适用于本地受信服务，不是账号登录或多租户认证；部署方仍应按方案限制访问。明细和搜索不写入日志、报告或 AI 引用；只有经办人明确选择在既有对话中追问时，才会在发问时重新核验并传送选中汇总及口径。正式交付下载附同版口径说明；有实际配置并输出台账才添加口径工作表。

### 普通 Elasticsearch 历史成品的订单依据（可选）

打开「历史报告 → 查看文件 → 预览」后，可点该版的数字核对分子、分母及生成时的订单。此授权默认没有；只针对正式运行中实际执行、并且在该 HTML 中明确呈现的月度 `object_conversion` 订单率。对该运行的同一 PIT 验证完整命中，关联到实际成品的文件摘要。只读订单号、业务日、稳定门店码与两个口径标记所需的源列；不会在导出、日志或 AI 中写入原单。不从现有实时索引补造历史，也不声称支持未使用该 PIT 的其他指标。

这是已有可信认证的部署选项，不是内置账号服务。部署方必须让**可信 ASGI 服务器端认证**向应用提供已认证的稳定 `scope.user.identity` 和 `scope.auth.scopes`。生成者需要 `dat:archive-orders:capture`，查看者需要 `dat:archive-orders:read`，还须各自在管理员明确的方案白名单。DAT 从不把代理/请求头、回环地址、前端账号或报告 ID 当成身份。没有这套认证时照常生成报告，但不采集、不返回历史订单。请勿将未认证的公开站点当作这一功能的部署方式。

在服务端 `data/table_access.json` 内按方案明确授权。以下值均为合成示例；请按正式统计条件填写，不配置时默认关闭：

```json
{
  "synthetic_orders": {
    "es_archived_order_evidence": {
      "access": "trusted-asgi-principal",
      "capture_principals": ["deploy-report-author"],
      "read_principals": ["deploy-report-reader"],
      "index": "synthetic-order-index",
      "metric": "monthly_complaint_rate",
      "month": "2026-06",
      "order_field": "order_id",
      "date_field": "order_date",
      "store_field": "store_code",
      "status_field": "order_status",
      "flag_field": "complaint_flag",
      "cancelled": "取消",
      "complaint": "是",
      "row_filters": [{"field": "region", "op": "eq", "value": "north"}],
      "retention_hours": 72,
      "max_rows": 5000,
      "expires_at": "2026-07-04T12:00:00+08:00"
    }
  }
}
```

可用 `{"grants":[…]}` 并列保存不同月份的完整授权，而不自动把下月的授权套到旧档上。保留时长与配置本身的有效期均必填，以较早的时间为准。单次最多扫描管理员指定的行数，超过就不保存残片；不能确认按月和门店的原始口径时只保留成品。私有暂存不进入归档导出目录，仅支持可验证 POSIX 所有者权限的服务；到期即不可读，并由服务启动和周期清理删除。撤回名单或改变范围后不会再返回旧明细；旧成品及其原有汇总不受影响。关闭、到期和旧档缺失都不会触发查询今天的订单。
