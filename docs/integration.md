# DAT 报告服务接入规范

**Data Analysis Terminator · HTTP 接口**　｜　文档 V1.42　｜　适用版本 v1.6.227（含迁移候选补丁）　｜　2026-12-18　｜　[下载 Word 版](integration.docx)

## 文档变更记录

| 序号 | 变更内容说明 | 版本号 | 版本日期 | 起草方 |
|---|---|---|---|---|
| 1 | 首版。涵盖字段探查、档案管理、指标和台账、报告交付及对话接入 | V1.0 | 2026-12-12 | DAT 项目组 |
| 2 | 补充文件取回示例、任务与流式事件字段，明确建档和导入的区别 | V1.1 | 2026-12-12 | DAT 项目组 |
| 3 | 核对 v1.5.50 的 22 个 HTTP 操作，补充表头探查字段表和任务查询中断处理 | V1.2 | 2026-12-12 | DAT 项目组 |
| 4 | 补充指标创建接口，覆盖 23 个 HTTP 操作。更新预览回退、任务过期及台账替换规则 | V1.3 | 2026-12-12 | DAT 项目组 |
| 5 | 新增历史报告检索、文件清单与下载，补充模块输出结构和上游依赖，共 26 个 HTTP 操作 | V1.4 | 2026-12-12 | DAT 项目组 |
| 6 | 增加历史报告导入、确认归属和档案数据导入。更新建档流程，共 29 个 HTTP 操作 | V1.5 | 2026-12-13 | DAT 项目组 |
| 7 | 补充运行前检查、任务找回、模板、字段管理与导入映射，更新重建保护，共 37 个 HTTP 操作 | V1.6 | 2026-12-13 | DAT 项目组 |
| 8 | 补充结构模式、版式示意和 AI 草稿提案的审阅流程，仍为 37 个 HTTP 操作 | V1.7 | 2026-12-14 | DAT 项目组 |
| 9 | 补充单指标试跑的依赖范围、模型用量确认、变更冲突和降级处理 | V1.8 | 2026-12-14 | DAT 项目组 |
| 10 | 补充对话工具步骤、脱敏目标和草稿审阅回执 | V1.9 | 2026-12-14 | DAT 项目组 |
| 11 | 新增指标及建档方案预检，补充任务阶段、报告期和提案处理，共 39 个 HTTP 操作 | V1.10 | 2026-12-14 | DAT 项目组 |
| 12 | 统一建档和预检的字段类型，补充精确匹配分组及空列处理 | V1.11 | 2026-12-14 | DAT 项目组 |
| 13 | 统一导入与表头检查的文件上限，补充字段显示名和必填列检查 | V1.12 | 2026-12-14 | DAT 项目组 |
| 14 | 改用虚构示例和通用模块名，补充对话历史与连接测试，共 41 个 HTTP 操作 | V1.13 | 2026-12-14 | DAT 项目组 |
| 15 | 补充新建报告、续写待审方案和人工采纳的流程 | V1.14 | 2026-12-15 | DAT 项目组 |
| 16 | 补充试跑摘要的会话绑定、有效期、截断判断和已保存回执 | V1.15 | 2026-12-15 | DAT 项目组 |
| 17 | 增加台账预览和运行前匹配记录数、耗时估计，共 43 个 HTTP 操作 | V1.16 | 2026-12-15 | DAT 项目组 |
| 18 | 补充建档预检、独立对话模型、思考档位和本轮上下文 | V1.17 | 2026-12-15 | DAT 项目组 |
| 19 | 增加操作确认、状态查询、对话补充与恢复，共 48 个 HTTP 操作 | V1.18 | 2026-12-15 | DAT 项目组 |
| 20 | 凭据校验、导入选项与回填，共 49 个 HTTP 操作 | V1.19 | 2026-12-15 | DAT 项目组 |
| 21 | 对话发送前校验严格选模协议，保留完整服务商和模型标识 | V1.20 | 2026-12-16 | DAT 项目组 |
| 22 | 对话回执明确试跑摘要是否经服务端核验并随历史保留 | V1.21 | 2026-12-16 | DAT 项目组 |
| 23 | 流式对话补充模型自动重试与上下文压缩的实际状态和终态记录 | V1.22 | 2026-12-16 | DAT 项目组 |
| 24 | 补充索引备份的完整性校验，共 50 个 HTTP 操作 | V1.23 | 2026-12-16 | DAT 项目组 |
| 25 | 新增 ZIP 多表合并、预检与清理，共 51 个 HTTP 操作 | V1.24 | 2026-12-16 | DAT 项目组 |
| 26 | 补充请求标识、流式终态与对话回执日志，共 52 个 HTTP 操作 | V1.25 | 2026-12-16 | DAT 项目组 |
| 27 | 增加工作台轻量字段和指标接口，共 53 个 HTTP 操作 | V1.26 | 2026-12-16 | DAT 项目组 |
| 28 | 补充表下来源、统计期、筛选口径、补充说明与列注，不新增 HTTP 操作 | V1.27 | 2026-12-16 | DAT 项目组 |
| 29 | 补充 AI 工具阶段、台账草稿快照、回执范围与短引用校验，不新增 HTTP 操作 | V1.28 | 2026-12-16 | DAT 项目组 |
| 30 | 新增本地文件分析、数据版本与通用聚合参数，沿用原有 HTTP 操作 | V1.29 | 2026-12-16 | DAT 项目组 |
| 31 | 报告和 AI 对话共用模型设置，增加可用模型列表与双路连接测试 | V1.30 | 2026-12-16 | DAT 项目组 |
| 32 | 通用聚合增加有效率、条件统计、组合去重、分位数、离散程度及加权均值 | V1.31 | 2026-12-16 | DAT 项目组 |
| 33 | 统一方案称呼，时间嵌套统计可传入分类字段与数量 | V1.32 | 2026-12-17 | DAT 项目组 |
| 34 | 度量参数规则、结果列定义、依赖校验和投影改名 | V1.33 | 2026-12-17 | DAT 项目组 |
| 35 | 本地汇总表按授权查看明细与版本复核 | V1.34 | 2026-12-17 | DAT 项目组 |
| 36 | 编辑器草稿按浏览器隔离，恢复与正式保存分开 | V1.35 | 2026-12-17 | DAT 项目组 |
| 37 | 预览返回口径引用值、枚举文字和二维表原始行 | V1.36 | 2026-12-17 | DAT 项目组 |
| 38 | 单指标试跑及画布取数进度与取消 | V1.37 | 2026-12-17 | DAT 项目组 |
| 39 | 批量导入 ZIP 及工作表解压上限 | V1.38 | 2026-12-17 | DAT 项目组 |
| 40 | 整包增量导入与取数结果复用 | V1.39 | 2026-12-17 | DAT 项目组 |
| 41 | 对话历史恢复步骤耗时与失败原因 | V1.40 | 2026-12-18 | DAT 项目组 |
| 42 | 本地按行标识合并预检及导入回执 | V1.41 | 2026-12-18 | DAT 项目组 |
| 43 | 跨引擎迁移预检、候选核对及中断恢复 | V1.42 | 2026-12-18 | DAT 项目组 |

**目录**　[1 概述](#1-概述) · [2 接入流程](#2-接入流程) · [3 报告交付](#3-报告交付) · [4 数据和方案](#4-数据和方案) · [5 指标和台账](#5-指标和台账) · [6 对话](#6-对话) · [7 运维接口](#7-运维接口) · [8 异常处理与验收](#8-异常处理与验收)

## 1 概述

本规范供调用 DAT 的业务系统和联调人员使用。若部署方已提供报告方案（Profile）和数据，只需确认方案标识，再按第 3 章提交任务、查进度和取文件。自建方案从第 4 章开始。进程内调用见 [Python SDK 与运行配置](interfaces.md)。方案分段、指标依赖与渲染规则见[开发与维护指南](architecture.md)。

| 对接事项 | 约定 |
|---|---|
| 服务地址 | 由部署方提供 `BASE`，示例采用 `http://127.0.0.1:8010`。下文路径均相对 `BASE`，含 `/api` |
| 身份与权限 | 应用路由未定义统一登录或签名协议。上线前与部署方确认网关鉴权、TLS 和允许的路径。仅取报告的系统无需开放配置写入和管理接口 |
| 报文 | UTF-8。请求体默认 `application/json`，上传用 `multipart/form-data`。响应默认 JSON，文件和逐行事件流另述。成功通常为 HTTP 200，各接口直接返回对象 |
| 标识 | `profile` 与 `{name}` 使用方案的技术标识。历史报告路径中的 `{name}` 例外，取 3.6 的产物目录名。路径按段编码，查询参数单独编码。显示名可改，不作关联键 |
| 读表 | Y 必填，N 可省略。`[]` 表示数组元素，`—` 表示根对象。可空字段可能明确返回 `null`，可选字段也可能完全缺省 |
| 版本 | 运行版本取 `GET /api/health` 的 `version`。可从部署服务 `/openapi.json` 或仓库 [web/openapi.json](../web/openapi.json) 获取结构定义。业务限制及流式结束条件见下文 |

## 2 接入流程

### 2.1 已有方案生成报告

```mermaid
sequenceDiagram
    autonumber
    participant U as 业务前端
    participant B as 接入方服务
    participant D as DAT 接口
    participant W as 报告任务
    U->>B: 选择方案和统计日期
    B->>D: GET /api/profiles
    D-->>B: 返回技术标识和显示名
    B->>D: POST /api/reports/run
    D->>W: 提交后台任务
    D-->>B: jobId
    loop 只在 queued 或 running 时轮询
        B->>D: GET /api/reports/jobs/{job_id}
        D-->>B: status、progress、outputs、error
    end
    alt done 且文件可用
        B->>D: 按 outputs 中的文件名取回成品
        D-->>B: 文件字节流
        B-->>U: 展示或下载
    else error、过期或没有文件
        B-->>U: 返回原因和下一步操作
    end
```

**图 1　提交、轮询与取回成品**

接入前请向部署方确认服务地址 `BASE`、已备好数据的方案标识 `profile` 和预期交付的文件格式。将 `jobId` 与业务单号一起保存。多人同时生成报告时，始终按本次 `jobId` 取文件，`latest` 仅供找回最近成品。

### 2.2 从表格建立新方案

```mermaid
sequenceDiagram
    autonumber
    participant A as 接入方
    participant D as DAT 接口
    participant E as Elasticsearch
    A->>D: 上传表头样例 /api/data/inspect
    D-->>A: 字段名、推断类型、样例值
    A->>D: 提交选中列和分组字段 /api/profiles
    D-->>A: 返回 name
    Note over A,D: 此时仅有配置，索引尚未导入本批数据
    A->>D: 上传工作簿 /api/profiles/{name}/import
    D->>E: 按方案映射写入索引
    E-->>D: 返回写入结果
    D-->>A: 核对 total、success、failed
    A->>D: 请求结构预览并检查 mock 标记
    D-->>A: 章节、内容块和数据来源提示
    A->>D: 确认数据后按图 1 运行报告
```

**图 2　字段探查、建档与数据导入**

探查接口只读表头和样例，建档接口只写配置。建档后按 4.4 导入单表或 ZIP，核对成功和失败行数，再用 `mock=false` 预览并确认数据来源。若部署方已通过命令行导入，避免重复上传。只看版式可用 `mock=true` 预览，提交报告任务时没有同名开关。

图 2 以 ES 为例。如需在本机处理文件，建档时显式传 `engine="duckdb"`，再按同一流程导入。无需配置 ES 或模型。服务端管理数据集，不接收客户端指定的数据库文件路径。

## 3 报告交付

### 3.1 提交报告任务

**请求信息**　`POST /api/reports/run`，`Content-Type: application/json`。每次提交都会新建任务。请求超时后先核实是否已受理，避免重复生成。

**请求参数**

| 父元素 | 元素名称 | 类型 | 必选 | 参数说明 | 示例 |
|---|---|---|---|---|---|
| — | profile | string | N | 目标方案，省略时为 `mock_library`。建议总是显式传入 | `demo_sales_01` |
| — | startDate | string 或 null | N | 起始日，建议 `YYYY-MM-DD`，含当日 | `2026-11-01` |
| — | endDate | string 或 null | N | 截止日，按日期传入时，实际查询小于次日零点 | `2026-11-30` |

**请求示例**　示例方案只包含分组列与数值列，所以查询全部记录。只有方案中配置了可用的日期字段时才建议传入日期范围。

```bash
BASE=http://127.0.0.1:8010
curl -sS -X POST "$BASE/api/reports/run" \
  -H 'Content-Type: application/json' \
  -d '{"profile":"demo_sales_01"}'
```

**响应参数**　`jobId` 为字符串。收到它代表任务已受理，完成状态需另查。

**响应示例**　下文沿用该示例 ID，联调时替换为本次返回值。

```json
{"jobId":"acd1837a05ea"}
```

### 3.2 查询任务

**请求信息**　`GET /api/reports/jobs/{job_id}`。`job_id` 为必填路径参数，取上一步的 `jobId`。建议每 2 秒轮询一次并设置业务等待上限。查询超时或连接中断时，后台可能仍在生成文件。保留原 `jobId`，恢复连接后继续查询同一任务。重新提交会创建另一个任务。

**请求示例**

```bash
JOB=acd1837a05ea
curl -sS "$BASE/api/reports/jobs/$JOB"
```

**响应参数**　排队时可能还没有阶段和计时信息。任务是否结束以 `status` 为准。

| 父元素 | 元素名称 | 类型 | 参数说明 | 示例 |
|---|---|---|---|---|
| — | id | string | 与提交响应的 `jobId` 相同 | `acd1837a05ea` |
| — | profile | string | 所属方案的技术标识 | `demo_sales_01` |
| — | status | string | `queued` 排队、`running` 运行、`done` 完成、`error` 失败。后两者停止轮询 | `done` |
| — | progress | integer | 阶段进度，0 至 100。结束条件取 `status` | `100` |
| — | stage | string，可省略 | 当前阶段标识。失败时可保留最后一个阶段 | `metrics` |
| — | stageLabel | string，可省略 | 阶段显示名 | `数据分析` |
| — | done、total | integer，可省略 | 当前阶段的完成数和总数。总数为 0 时不计算比例 | `2、5` |
| — | message | string，可省略 | 当前工作提示，可能为空 | `加载示例数据` |
| — | startedAt、updatedAt | number，可省略 | 开始时间和最后进度更新时间，Unix 秒 | `1797054901` |
| — | logs | string[] | 记录各阶段及示例数据回退情况 | `["加载 profile"]` |
| — | error | string 或 null | 任务失败时的原因 | `null` |
| — | createdAt | number | 提交时间，Unix 秒 | `1797054900.0` |
| — | finishedAt | number 或 null | 任务结束时间，Unix 秒。尚未结束时为空 | `1797054914.7184336` |
| — | stale | boolean | 已完成任务的文件缺失、配置或本地版本有变化时为真。不判断 ES 索引更新 | `false` |
| — | staleReason | string 或 null | 过期原因 | `null` |
| — | outputs | object[] | 实际产物列表，可能为空 | 见 3.3 |
| outputs[] | name | string | 下载时使用此值，重名文件可能带前缀 | `index.html` |
| outputs[] | size | integer | 文件长度，单位为字节 | `14726` |
| outputs[] | path | string | 服务端文件路径，仅供诊断 | `/srv/dat/outputs/demo/html/index.html` |
| outputs[] | rel | string | 相对输出目录的路径 | `html/index.html` |

**任务响应节选**　同一任务的日志说明本次使用了虚构数据。文件名、大小和任务号可以与 3.3 的清单交叉核对。

```json
{
  "id":"acd1837a05ea", "profile":"demo_sales_01", "status":"done", "progress":100,
  "logs":["ES 不可达 → 走 mock 数据（产物结构与真实跑一致，内容为虚构）"],
  "error":null, "stale":false, "staleReason":null,
  "outputs":[{"name":"index.html","size":14726,"rel":"html/index.html"}]
}
```

**交付判断**　确认 `status=done`、`stale=false` 且 `outputs` 含目标文件。当前任务对象没有独立的 `mock` 字段。传统 ES 方案在 ES 不可达时仍可用模拟数据产生成品，须检查 `logs` 和数据来源。仅允许真实数据的系统若无法确认来源，应暂停发送。

### 3.3 找回最近成品

**请求信息**　`GET /api/reports/latest?profile=demo_sales_01`。查询参数 `profile` 必填。按完成时间选择该方案最近一次已完成且有产物的任务，返回简版清单。

```json
{
  "id":"acd1837a05ea", "profile":"demo_sales_01",
  "finishedAt":1797054914.7184336, "stale":false, "staleReason":null,
  "outputs":[{"name":"index.html","size":14726},{"name":"demo_sales_01.md","size":133}]
}
```

`latest` 省略日志、进度和磁盘路径。需要确认模拟回退时，用 `id` 查 3.2。任务表保存在 API 进程内，进程重启会丢失记录，多进程部署须让提交、查询和下载落到同一进程。重启后可按 3.6 从磁盘找回仍保留的文件。业务系统应自行归档需要长期保存的文件。

### 3.4 下载或在线预览

**请求信息**　`GET /api/reports/jobs/{job_id}/files/{filename}`。两个路径参数必填，依次取任务 `id` 和 `outputs[].name`。查询参数 `inline` 为可选布尔值。

| 使用场景 | 请求示例 | 响应 |
|---|---|---|
| 保存文件 | `GET /api/reports/jobs/acd1837a05ea/files/index.html` | 二进制内容，`Content-Disposition: attachment` |
| 内嵌 HTML | `GET /api/reports/jobs/acd1837a05ea/files/index.html?inline=1` | `Content-Disposition: inline`，由浏览器按媒体类型展示 |

**请求示例**　确认文件名来自本次任务清单后，保存到接入方指定的路径。中文文件名按 UTF-8 编码一次。

```bash
curl -fS "$BASE/api/reports/jobs/$JOB/files/index.html" -o report.html
```

**响应说明**　成功时直接返回文件内容。内嵌 HTML 时使用 `inline=1`，检查页面中的报告标题和正文。文件接口仅检查任务及文件是否存在，接入方仍需先判断 `stale`。

在线查看 XLSX 时，任务文件用 `GET /api/reports/jobs/{job_id}/sheets`，传 `filename`（取 `outputs[].name`）。历史文件用 `GET /api/reports/history/{name}/sheets`，传 `path`（取 `files[].rel`）。两个接口都可用查询参数 `sheet` 选择可见工作表，从 0 开始，默认 0。

响应含可见表名 `sheets`、当前序号 `sheet` 和字符串二维数组 `rows`。最多返回前 20 行、40 列，每格超过 500 字符时截短并加省略号。`moreRows`、`moreColumns` 分别提示还有行或列。非 XLSX 或负序号返回 400，文件或表不存在返回 404，解压后超过 128 MiB 返回 413，无法读取工作簿返回 422。

### 3.5 结构预览

内容块　scope 的 config.text 保留原模板，data._scopePreview 提供 text 与 values（完整占位符到显示值的映射）。enum 使用 data._enumText。matrix 按 rows 与 sub_name 读取原始分组，column_limit 只限制展示列。示例标记仍按 mock 和 sample 判断。

**请求信息**　`GET /api/reports/preview?profile=demo_sales_01&structure=true`。打开方案和保存后重读用结构模式。查看实际成品请用 3.3 和 3.4。

| 查询参数 | 类型 | 默认值 | 参数说明 |
|---|---|---|---|
| profile | string | `mock_library` | 建议指定方案标识 |
| mock | boolean | `false` | `true` 显式使用示例数据，不读取真实分析缓存 |
| refresh | boolean | `false` | 在计算模式下传 `true` 可清除该方案的预览缓存并重新取数 |
| structure | boolean | `false` | `true` 只读结构，跳过分析。与 `mock=true` 同传时优先使用模拟模式 |
| reuse | boolean | `false` | 与 structure 同传，核对版本后尝试复用。检查 previewReused，未命中时不计算。 |

数据版本、指标和统计范围一致时，可在服务重启后载入上次成功的画布结果。正式报告复用匹配的统计，补算模型分析和依赖它的指标。无法核实版本时重新取数。

**响应参数**　读取 `profile`、`title`、`theme`、`columnNotes` 和 `chapters`。这里的 `outputs` 是输出配置，文件清单请查 3.2。`columnNotes` 按列名或列标签提供表下注释，缺省为空对象。

| 父元素 | 元素名称 | 类型 | 接入说明 |
|---|---|---|---|
| — | mock / mock_reason | boolean / string 或 null | 发生整体回退时，展示示例数据标记和原因 |
| chapters[] | sections | object[] | 按返回顺序展示小节 |
| sections[] | blocks | object[] | 按 `type` 选择渲染方式，用 `metric` 核对指标 ID |
| blocks[] | config | object | 渲染参数，如 `rows` 和 `columns` |
| blocks[] | data | object 或 null | 按模块读取结果。存在 `_error` 时显示原因 |
| blocks[] | sample | boolean 或 null，可缺省 | 仅 `true` 表示版式示意，禁止用于统计或交付 |

表格块可在 `config` 中设置 `source_note`、`period_note`、`filter_note` 和 `note`，分别表示来源显示名、统计期、筛选摘要和补充说明。列注取 `columns[].note`，再按当前可见列名匹配 `columnNotes`。未显式配置统计期时，可从本次结果顶层或 `payload` 的 `period`、`month`、`report_period` 或 `period_min`/`period_max` 安全标量中取值。来源只采用结果声明的公开名称，不读取路径、凭据或内部查询。隐藏列后其列注不再输出，表下注释只在表格末尾出现一次。

本地普通分组表按需查看明细。管理员在服务端 `data/table_access.json` 按方案名、指标 ID 两级配置 `dataset`、完整分组映射 `keys`、字段与显示名 `fields`。配置的 `filters`、`row_filters`、`period`、`target_month` 必须与当前统计一致。缺少授权时默认关闭。真实预览的 `data._tableDetail` 列出可选字段。将选定字段键写入表格 `config.detail_fields`，保存后重新取数。

调用 `POST /api/reports/table-details`，传 `ticket`、`index` 和 `page`。凭据取自该块的 `data._tableDetail.ticket`，仅当前进程有效，最长 15 分钟。行号按原始 `items` 从 0 起算，页码从 1 起算，每页 20 条。返回 `version`、`total`、`page`、`columns` 与 `rows`，单元格为文本或空值。`verifyOnly=true` 仅核对版本和权限，返回版本。403 表示未获授权，409 需重新取数，503 可重试。失败时清空旧明细，禁止缓存、转发凭据或把临时记录写入成品。

结构模式下 `mock=false` 仍可能看到 `sample=true` 的版式示意，须明确标注。禁止将示意值或运行时标记写回配置。计算预览跳过 `REQUIRES_LLM` 指标及其下游，缺失值不得补零。单指标试跑见 5.1。

本地及通用分析失败不回退示例。按方案、`dataset` 和 `sourceRevision` 复用。ES 外部写入需刷新。

### 3.6 从磁盘找回历史报告

服务重启后，或需要查找命令行生成的报告时，按下面三步取回文件。历史接口扫描服务端 `outputs/report_*` 目录，不重新生成报告，也不恢复任务日志。部署方应限制可访问的方案和文件，`profile` 筛选不能代替授权。

| 请求信息 | 参数 | 返回内容 |
|---|---|---|
| `GET /api/reports/history` | 可选查询参数 `profile`（string） | `entries[]` 按时间倒序排列。指定非空方案标识后只返回归属匹配的记录 |
| `GET /api/reports/history/{name}/list` | 必填路径参数 `name`，取 `entries[].name` | `name` 和 `files[]`。每项含相对路径 `rel`、文件名 `name`、格式 `format` 和字节数 `size` |
| `GET /api/reports/history/{name}/files` | 沿用目录名。查询参数 `path`（string）必填，取 `files[].rel`。`inline`（boolean）默认 `false` | 返回文件流。默认下载，在线预览传 `inline=1`。文件或目录已移除时返回 404 |

**历史记录示例**　`name` 是产物目录名。`profile` 为空值时归属未知，不能按标题推断。`title` 可能为空字符串。

```json
{"entries":[{"name":"report_20261212_090000","profile":"demo_sales_01",
 "title":"区域月报","generated_at":"2026-12-12T09:00:00",
 "generated_at_source":"manifest","formats":["html"],
 "file_counts":{"html":1},"has_manifest":true}]}
```

`has_manifest` 表示能否读取清单对象。`generated_at` 为服务端本地时间字符串，来源 `manifest` 表示清单记录，`mtime` 表示目录修改时间。`formats` 按磁盘上的 `markdown`、`html`、`docx`、`ledger` 子目录列出格式，`file_counts` 按格式给出文件数。目录可能为空，实际下载以文件清单为准。

**文件清单示例**　下例中 `path` 应传 `html/index.html`，只传文件名会丢失子目录。

```json
{"name":"report_20261212_090000","files":[
 {"rel":"html/index.html","name":"index.html","format":"html","size":14726}]}
```

```bash
H="$BASE/api/reports/history"
curl -fsS "$H?profile=demo_sales_01"
curl -fsS "$H/report_20261212_090000/list"
curl -fsSG "$H/report_20261212_090000/files" \
  --data-urlencode 'path=html/index.html' -o report.html
```

历史清单不提供 `stale` 或数据来源证明。交付前仍应核对报告期间、来源和实际内容。

### 3.7 导入旧报告与确认归属

导入和确认归属仅供获授权的方案管理员使用，均返回 3.6 的单条历史记录。请先核对目录和方案标识，已登记的归属不能通过这两个接口修改。

**选择目录**　`GET /api/reports/history/import-candidates`。无需参数。返回允许的根目录 `roots` 和候选目录 `candidates`。只检查根目录及其下一层，按生成时间倒序列出有报告产物的目录。每项含 `path、name、formats、generated_at、title、profile`，其中 `profile` 可为 null。把所选项的 `path` 原样传给下方的 `source`。

**导入旧报告**　`POST /api/reports/history/import`。先由部署方将目录放在服务器允许的导入目录中。默认根目录为项目的 `import/`，可用 `TERMINATOR_IMPORT_ROOTS` 追加目录，Windows 用分号分隔，Linux 用冒号分隔。

```json
{"source":"/srv/dat/import/report_demo","on_conflict":"reject"}
```

| 字段 | 类型 | 必选 | 说明 |
|---|---|---|---|
| source | string | Y | 服务器上的绝对目录路径。仅复制 markdown、html、docx、ledger 子目录，至少有一类。请使用普通目录和文件，移除链接 |
| profile | string 或 null | N | 填已有方案的技术标识。省略或留空时归属未知，之后可确认 |
| title | string | N | 随归属写入。未指定方案时请在确认归属时填写 |
| on_conflict | string | N | 默认 reject，同名返回 409。rename 在重名时依次加 -2、-3 后缀 |

使用返回的 `name` 查询文件。来源目录名不以 `report_` 开头时，服务端会按目录时间生成新名称。导入只复制文件，不会重新计算指标。目录时间只能用于估计，不能证明业务期间。

**确认归属**　`POST /api/reports/history/{name}/adopt`。路径取历史记录的目录名。请求体中 `profile` 为必填字符串，`title` 为可选字符串，省略时为空。下例将上一份报告归入示例方案。

```json
{"profile":"demo_sales_01","title":"区域月报"}
```

成功后按方案筛选并核对标题、文件和原目录时间。目录不存在返回 404，方案无效返回 400。清单已存在时返回 409，请先重新查询。清单损坏时请联系部署方核查，切勿直接覆盖。

### 3.8 运行前检查与任务找回

**数据源检查**　`GET /api/profiles/{name}/source-check`。路径取方案技术标识。此操作不生成报告。响应 `ok` 只说明检查请求完成，调用方仍需核对以下结果。

在运行确认时加 `includeStats=true`（默认关闭），按方案月份过滤后统计 `matchedRows`。无法计数时返回 `null`，不能当作零条。`estimatedSeconds` 取本进程同方案最近至多五次非模拟成功运行耗时的中位数，`timingSamples` 为样本数。无样本时耗时为空。单个指标另设筛选时，以实际结果为准。

`engine=duckdb` 时 `reachable` 为真，`indexExists` 表示已有本地数据版本。方案详情、预检和数据源检查中的 `dataset` 返回 `datasetId`、`version`、`rowCount`、`createdAt`、`writable` 和最近五个版本 `versions`。版本号 0 表示尚未导入。正式任务读取提交时确认的版本。

| 返回字段 | 类型 | 使用说明 |
|---|---|---|
| profile、index | string | 本次检查的方案和配置中的索引名 |
| engine、dataset | string、object，可省略 | duckdb 使用本地数据集，elasticsearch 使用索引。版本字段见下文 |
| reachable、indexExists | boolean，后者可为 null | 前者表示服务地址可达。后者为 false 表示索引不存在，为 null 表示未检查或未能确认，请核对权限和连接 |
| reportPeriod | string | 标题含 `{report_period}` 时按日期边界估算。空字符串表示未取得估值，以成品为准 |
| requiredFields、missingFields、typesDeclared | string[]、string[]、boolean | 必填列、类型声明中缺失的必填列、是否声明了类型。未声明时不能凭空列表判定文件完整 |
| llmMetrics、llmModel | string[]、string 或 null | 标记为需要模型的指标及配置的模型名。实际调用情况以任务日志为准 |

**指标检查**　`GET /api/profiles/{name}/metric-check`。读取 `ok`、`checked` 和 `findings[]`。`checked` 中的 `metrics`、`referenced`、`fields` 描述检查范围。每项发现包含 `kind`、`severity`、`target`、`message`、`fix`。遇到 `blocking` 先修正引用。`check_failed` 表示预检未完成，不能据此判断可运行。

**找回任务**　`GET /api/reports/jobs`。查询参数 `profile` 必填且非空，`limit` 为可选整数，默认 5，服务端限制在 1 至 20。返回 `ok` 和按创建时间倒序的 `jobs[]`。

```bash
curl -fsSG "$BASE/api/reports/jobs" \
  --data-urlencode 'profile=demo_sales_01' --data-urlencode 'limit=5'
```

摘要含 `id`、`profile`、`status`、`progress`、`createdAt`、`finishedAt`、`outputs`、`error`。这里的 `outputs` 是文件数量。核对原任务号后用 3.2 取详情与文件清单。列表只覆盖当前进程，服务重启后先查 3.6，避免重复生成和重复计费。

## 4 数据和方案

跨引擎迁移　以 /api/profile-migration/{name}/ 为前缀。POST check 提交 JSON，mode 为 copy（复制到独立目标）或 bind（只绑定已有数据，target 填目标方案标识）。仅核对已授权范围，最多 100,000 行、64 MiB。新建 ES 目标须配置专用 ES_PROFILE_MIGRATION_PREFIX。检查 findings 和 canVerify，通过后保留本次 token。

用户确认后 POST prepare，提交 token 和新方案标识 targetName。POST status 查询，ready 时核对 summary，再单独确认 POST activate。POST discard 放弃未启用候选。除 prepare 外，以上三项只提交 token。有效期 20 分钟。中断后 GET recoverable 核对遗留项，确认归属再清理并重新预检。不要自动重放写入，原方案及历史归档保持不变。

编辑器内部恢复　GET 和 PUT /api/editor-recovery/{name} 以 X-Draft-Key 区分浏览器，不纳入外部接入。读取返回 revision、token、content。写入提交 previous、token、content，成功返回 token，空内容清除草稿。版本冲突返回 409，不覆盖其他窗口。草稿不修改方案，不参与报告生成。正文、字段 PUT 可带 expectedRevision，正式版本变化返回 409。

### 4.1 探查表头

**请求信息**　`POST /api/data/inspect`，`multipart/form-data`。表单字段 `file` 必填，文件上限 20 MiB。支持 `.xlsx`、`.xlsm`、`.xls` 和 UTF-8 CSV（可带 BOM）。Excel 取第一张表。字段名不得为空、包含空字符或去掉首尾空格后重复。

```bash
BASE=http://127.0.0.1:8010
curl -F 'file=@sales.csv' "$BASE/api/data/inspect"
```

**响应示例**　输入 CSV 为 `region,orders` 两列，数据行为 `East,16` 和 `West,9`。

```json
{
  "ok":true, "filename":"sales.csv", "sheets":[], "activeSheet":null, "rowSampleCount":2,
  "fields":[{"name":"region","type":"string","sample":["East","West"]},
            {"name":"orders","type":"number","sample":["16","9"]}]
}
```

**响应参数**　成功时下列字段均返回。建档前请核对推断类型，例如带前导零的订单编号应保留为字符串。

| 父元素 | 元素名称 | 类型 | 参数说明 | 示例 |
|---|---|---|---|---|
| — | ok | boolean | 读取成功 | `true` |
| — | filename | string | 上传文件的名称 | `sales.csv` |
| — | sheets | string[] | Excel 工作表名列表，CSV 返回空数组 | `[]` |
| — | activeSheet | string 或 null | Excel 首张工作表名，CSV 返回 `null` | `null` |
| — | rowSampleCount | integer | 参与探查的数据行数，不含表头，最多 20 行 | `2` |
| — | fields | object[] | 按原表列顺序返回的字段列表 | 见上例 |
| fields[] | name | string | 原始表头，建档时按原名提交 | `orders` |
| fields[] | type | string | 推断为 `number`、`datetime`、`string` 或 `empty` | `number` |
| fields[] | sample | string[] | 最多 3 个非空样例，每个保留前 40 个字符。数值也返回字符串 | `["16","9"]` |

### 4.2 创建或复制方案

**请求信息**　`POST /api/profiles`。省略引擎、向导和设计时，字段池默认按第一个可展示的字符串列分组，没有合适列时统计总条数。复制时只传 `from`、新名称和可选的 `title`。未知顶层字段返回 422。

| 父元素 | 元素名称 | 类型 | 必选 | 参数说明 | 示例 |
|---|---|---|---|---|---|
| — | name | string | Y | 2 至 49 位，匹配 `^[a-z_][a-z0-9_-]{1,48}$` | `demo_sales_01` |
| — | from | string | N | 仅复制时传已有方案标识，来源须为普通目录 | `demo_sales_template` |
| — | title | string | N | 新建时默认使用 `name`，复制时省略则沿用原标题 | `Sales overview` |
| — | fields | object[] | N | 省略时可建空白方案。传入时须为非空数组，不能为 `null` | 见下例 |
| fields[] | name | string | Y | 指标使用的字段名。未传别名时与表头一致 | `region` |
| fields[] | type | string | Y | string、keyword、text、number、integer、float、datetime、date、boolean、string_list。兼容 empty，预检和创建时转为 string | `string` |
| fields[] | role | string | N | `display` 展示（默认）或 `calculate` 计算 | `display` |
| fields[] | alias | string | N | 来源表头，留空时采用字段名。表头不得重复 | `区域` |
| — | group_field | string | N | 仅自动建档时指定，须为 display 用途的 string 或 keyword 列 | `region` |
| — | engine | string | N | 本地 duckdb 或 elasticsearch。省略且未传 analysis 时沿用旧 ES 行为 | duckdb |
| — | analysis | object | N | 按字段生成通用指标、图表和台账。与完整设计、复制互斥 | 见下文 |
| — | metrics | object[] | N | 按方案建档时与以下两项一起提交 | 见 4.2.1 |
| — | chapters | object[] | N | 章节、小节、渲染器和指标引用 | 见 4.2.1 |
| — | sections | object | N | 以小节 id 为键的内容块配置 | 见 4.2.1 |

```json
{
  "name":"demo_sales_01", "title":"Sales overview",
  "fields":[{"name":"region","type":"string"},
            {"name":"orders","type":"number","role":"calculate"}],
  "group_field":"region"
}
```

**响应示例**　`{"ok":true,"name":"demo_sales_01","from":null}`。同名技术标识返回 409。复制本地方案会分配新的空数据集。复制 ES 方案保留原索引配置。

在上例的请求对象中加上 `"engine":"duckdb","analysis":{"amount_field":"orders","amount_label":"订单合计","unit":"单"}` 即可按地区汇总。`analysis` 必须配合字段池使用。只传向导时默认为本地。可指定去重列 `distinct_field`、列名 `distinct_label`、时间列 `time_field`、分组显示名 `group_label`、`filters` 和 `timezone`（默认 `+08:00`）。

可选 `identity_fields` 是明细行唯一键。订单有多行商品时，请使用明细编号或组合键。方案绑定由服务端分配，保存配置或 AI 提案不能改变绑定。新建本地方案需提供字段，支持使用通用指标的完整设计。

#### 4.2.1 预检并按方案建档

**指标预检**　`POST /api/metrics/plan-check` 接收 `metrics` 数组。可附字段名数组 `fields` 和字段类型映射 `fieldTypes`。省略字段池时不判字段是否存在。返回 `ok`、`findings`、`metric_count`、依赖顺序 `order` 和循环提示 `cycle`。仅在 `ok=true` 时使用执行顺序。

**整份方案预检**　`POST /api/profiles/plan-check` 接收下例对象。字段使用 4.2 的对象数组。每个指标至少有 `id` 和 `module`，上游依赖 `inputs` 是槽位到指标 ID 的映射。标识与引用须为非空字符串，首尾不留空格。内容块引用的指标须列入所属小节的 `metrics`。

```json
{
  "name":"demo_branch", "title":"分馆概览",
  "fields":[{"name":"branch","type":"string","alias":"馆舍名称"}],
  "metrics":[{"id":"groups","module":"terms_distribution","field":"branch"}],
  "chapters":[{"id":"c1","number":1,"title":"分馆概览","sections":[
    {"id":"s1","title":"分馆统计","renderer":"table_section","metrics":["groups"]}
  ]}],
  "sections":{"s1":{"blocks":[{"type":"table","metric":"groups","rows":"items"}]}}
}
```

**读取结果**　两项预检都不创建方案。HTTP 200 仍须检查 `ok`。失败时按 `findings[]` 的 `kind`、`where` 和 `hint` 定位问题，指标预检另含 `metric`。整份方案还返回名称、标题、字段、指标、章节和小节，以及 `metric_count`、`chapter_count`、`section_count`。

整份新方案草稿以 `fields` 为准。没有声明字段时，引用原始列的指标不能通过预检。`inputs` 的键为上游槽位，值为同一方案内的指标标识。例如 `topic_coverage` 的 `inputs.facts` 应指向 `topic_facts`。按月比较分组增幅时，`trend_stats` 的 `field` 要用日期列，`group_field` 指定分组列。表格的 `rows` 取 `series_rows` 或 `growth_top_rows`，后者使用 `key`、`previous`、`count` 和 `growth_pct` 列。

**确认创建**　用户审阅后将方案提交给 `POST /api/profiles`。仅发送请求表中的字段，省略 `from`、`group_field` 和空字段池。服务端再次校验。预检不保留名称，遇到 409 时保留编辑内容并更换名称。

### 4.3 查询与修改方案

| 请求信息 | 请求参数 | 响应参数与注意事项 |
|---|---|---|
| `GET /api/profiles` | 无 | `profiles[]` 含 `name` 和 `description`，后者用于显示 |
| `GET /api/profiles/{name}` | 路径 `name` 必填 | `name`、解析后的 `parts`、原文 `raw` 和文件名 `files`。配置了字段角色时还可返回可选分组列 `groupFields` |
| `GET /api/profiles/{name}/editor-context` | 路径 `name` 必填 | 只读指标和字段候选。`parts.metrics.metrics` 是完整指标定义，`parts.data` 只含已有的 `required_fields` 和 `field_types`，另有 `fields` 和 `groupFields`。不含版式、原文、文件名或写入版本。正文结构用预览接口，写前仍读完整配置。 |
| `PUT /api/profiles/{name}/title` | `{"title":"区域月报"}` | `ok`、`title`，另有 `unchanged` 或 `written`。显示名须非空、最多 50 字，忽略大小写判重。目录和 URL 不变 |
| `PUT /api/profiles/{name}/group-field` | `metric_id`、`old_field`、`field` 均为必填字符串 | `metric_id` 须唯一匹配一个 `terms_distribution` 指标，`old_field` 为当前列，`field` 取自 `groupFields`。返回 `ok` 和文件名数组 `written`。旧列不匹配或该方案有排队、运行中的任务时返回 409 |
| `PUT /api/profiles/{name}` | `parts` 中放要更新的完整配置分段 | 返回 `ok`、`written`、`reloadedParts`。缺省或 `null` 分段跳过。每个提交的分段整体覆盖，修改前先读最新内容 |

**改名示例**　若当前显示名为 `Sales overview`，向 `/api/profiles/demo_sales_01/title` 提交 `{"title":"Sales overview"}`，返回 `{"ok":true,"title":"Sales overview","unchanged":true}`。实际修改时返回 `written` 文件名数组。名称中不可含控制字符、`..`、`{report_period}` 或 `/ \ : * ? " < > |`。服务端会保留原有日期前后缀。

**分组示例**　先读 `groupFields`。若只有 `region`，可用下面的原值请求确认无需修改。若另有 `channel`，可将 `field` 改为 `channel`。服务端会检查当前列并同步仍使用默认文案的分组小节和表头。

```json
{"metric_id":"group_distribution","old_field":"region","field":"region"}
```

原值响应为 `{"ok":true,"written":[]}`。遇到 409，先确认该方案是否还有运行中的报告，再重新读取当前列。

**整段写入**　仅改标题或分组应使用专用接口。通用写入会整体覆盖提交的分段，只传 `report.title` 会丢失同段中的章节和输出配置。

### 4.4 导入方案数据

**请求信息**　`POST /api/profiles/{name}/import`。路径参数 `name` 取 4.2 返回的技术标识。以 `multipart/form-data` 提交必填文件字段 `file`。文件不能为空。单个 Excel 工作簿或 UTF-8 CSV（可带 BOM）上限 100 MiB。ZIP 上限 512 MiB，最多 1,000 项，解压合计 1 GiB。包内 XLSX 展开合计上限 8 GiB，单张工作表 XML 限 1 GiB，其他单项限 512 MiB。合并结果上限 4 GiB。

本地默认追加。`recreate=true` 时新版本只保留本批明细。先调用 4.6 表头预检，核对 `rowCount`（本批行数）和 `dataset`（已发布的版本）。数据集同一时刻只允许一个写入者。重复追加相同批次、行标识冲突、类型转换或写入失败均保留上次有效版本。未设置行标识时，不能识别部分重叠的批次。

成功时 `dataset` 含 `datasetId`、`version`、`createdAt`、`imported`、`rowCount` 和 `mode`（`initial`、`append` 或 `replace`）。导入后按新版本取数。其他方案引用已有数据集时只读。以下索引备份及重建说明只适用于 ES。带行级限制的方案不能导出完整索引。

**ZIP 对齐**　按包内路径排序，用首张有效表的列名作基准。子目录内的 XLSX 和 UTF-8 CSV 同样参与合并。表头会解码 XML 数字实体，按唯一字段名或方案别名对齐，不按位置猜测。缺列留空，多列丢弃；无交集、无法读取和非表格条目列明原因后跳过。加密包、重复表路径或没有有效表会被拒绝。

**重复记录**　ES 导入的 ZIP 内配置了 `identity_fields` 且键值完整时，同键的后行更新前行；缺键时仍按行内容区分并保留重复行。成功写入行数不等于索引净增量。重建只会保留本次写入的记录，务必先检查跳过和缺列清单。

```bash
curl -fsS -F 'file=@sales.xlsx' \
  "$BASE/api/profiles/demo_sales_01/import?recreate=false"
```

**本次映射**　可在表单中追加字符串字段 `mapping`，值为 JSON 对象，例如 `{"区域":"region","订单量":"orders"}`。先按 4.6 核对必填列。仅本次使用，保存长期别名需另行确认。

**导出备份**　`GET /api/profiles/{name}/backup`。暂停写入后再导出。服务先核对同一次查询的记录总数，再返回 UTF-8 JSONL 文件。每行含 `_id` 和 `_source`，不含索引映射。核对文件行数与响应头 `X-Backup-Records` 一致。空索引返回零行，方案或索引不存在返回 404，无法完整导出返回 503。下载中断或行数不符时，请重新导出，暂勿重建。

**重建风险**　查询参数 `recreate` 默认 `false`。ES 普通导入按文档 ID 更新，同一文件原样重试可复用 ID。没有业务主键时，内容变化可能新增记录。传 `true` 会整份替换，请先备份并暂停对同一索引的其他写入。重建先写临时索引，零成功或有拒写行时放弃替换。转换提示仍需单独核对。

| 返回字段 | 类型 | 核对方法 |
|---|---|---|
| ok | boolean | 调用是否完成，仍需检查失败行数 |
| filename、index | string | 原始文件名和写入的索引名。本地的 index 为空字符串 |
| total、success、failed | integer | 总行数、成功行数、失败行数。确认与预期相符再运行报告 |
| recreated | boolean | 请求是否启用了重建选项 |
| dataset | object，可省略 | 本地导入返回本次启用的版本。imported 是写入行数，rowCount 是当前总行数 |
| conversionIssues | object 或 null，可省略 | 读取 total、examples 和 message，核对无法转换的值。即使 failed 为 0，仍可能存在空值 |
| fieldsRecognized | string[]，可省略 | 空字段池按本次映射和表头回填的字段名。空数组表示未回填，请按需核对数据结构 |
| archive | object，可省略 | ZIP 合并清单见 4.6。updated 为包内同键更新行数；有拒写行时不统计更新，请先核对索引 |

**响应示例**　以下索引名仅作示例，以实际返回为准。

```json
{"ok":true,"filename":"sales.xlsx","index":"demo_sales_01",
 "total":2,"success":2,"failed":0,"recreated":false}
```

方案不存在返回 404，文件预检不通过返回 400，连接不到 Elasticsearch 返回 503。发生超时、部分失败或服务异常时先查索引，避免重复写入或重复重建。

### 4.5 字段定义与变更影响

先按 4.3 读取方案。响应可包含 `fields[]`、维度 `dimensions[]`、度量 `measures[]` 和可分组列 `groupFields[]`。空白方案可只传名称创建，再配置字段。

**变更前查询**　`GET /api/profiles/{name}/field-impact`。查询参数 `field` 必填，`change` 默认 `delete`，改名传 `rename`，变更类型传 `retype` 并附 `newType`。字段不存在返回 404。响应包含 `field`、`change`、`currentType`、引用列表 `references[]`、总数 `count`、分组统计 `byOwner[]` 和阻碍项 `blockers[]`。先处理受影响的指标和模板。

**保存字段**　`PUT /api/profiles/{name}/fields`。提交完整的非空 `fields` 数组，保留仍需使用的列及属性。下面示例假定该方案只有两列。

```json
{"fields":[
 {"name":"region","type":"string","role":"display","required":true},
 {"name":"orders","type":"number","role":"calculate","required":true}
]}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| name、type | string | 列名去除首尾空格后不可重复。保留原有数值类型 number、integer 或 float，改名前先查引用 |
| key、alias | string | 保留已有稳定标识。alias 为源文件表头 |
| role | string | 响应中的 dimension 和 measure 表示维度和度量。字段池写入沿用 display 和 calculate |
| required、notEmpty | boolean | 分别表示要求存在该列、要求单元格非空 |
| format、default、sample | string | 日期格式、默认值与示例值。日期格式可用 %Y-%m-%d |

响应含 `ok`、`written`、`fields` 和可选的 `renamedRefs`。有任务正在运行或配置发生冲突时返回 409。请重新读取方案并核对引用后再提交。

### 4.6 填报模板、表头检查与长期别名

**下载模板**　`GET /api/profiles/{name}/template`。返回 Excel 附件，首张工作表用于填报，列名优先采用别名，说明和示例不写入数据行。请在填报后按下述步骤核对文件。

**检查表头**　`POST /api/profiles/{name}/import/headers`。使用 `multipart/form-data` 传必填字段 `file`，上限见 4.4。单表读取表头与前 5 行样例，ZIP 扫描所有条目并返回基准表样例。返回 `sha256`、`revision`、 `filename`、`headers`、`mapping`、`check`。`mapping.fieldLabels` 按内部名提供已配置别名的显示文本。请按当前映射核对 `mapping.required`，补齐必填列后再导入。此操作不写入索引。

**ZIP 预检**　额外返回 `archiveToken` 和 `archive`。后者的 `baseline` 是基准表路径，`entries`、`tables`、`full`、`partial`、`skipped`、`rows` 分别是条目数、识别表数、完全对齐数、部分对齐数、跳过数和合并行数。`files[]` 逐项列出 `name`、`status`（`full`、`partial` 或 `skipped`）及适用的 `rows`、`missing`、`extra` 或 `reason`。

旧表路径与内容均未变时，reusableRows 表示可复用行数，previousMapping 是上次映射。沿用映射追加时只写新表。archive.rows 仍是整包行数，total 是本次处理行数，重复整包可为 0。更改映射或替换时重新处理整包。

**释放预检**　票据仅在当前服务进程保留 10 分钟，绑定方案、版本、文件名和摘要，执行一次即消耗。关闭窗口或换文件时向 `POST /api/operations/discard-archive` 提交表单字段 `token`，值为 `archiveToken`，返回 `{"ok":true}`。已过期或进程重启时需重新选包。

| 返回字段 | 核对方法 |
|---|---|
| mapping.rows[] | 对照 source、target、status、candidates、samples、sampleType。候选不唯一时手动指定目标列 |
| mapping.required、mapping.missingRequired | 核对必填清单和缺失项。调整映射后按实际选择重新检查 |
| mapping.extraColumns、mapping.unusedFields | 核对没有匹配的源列和未使用的方案字段 |
| check.problems[] | 对照 severity、message 和 fix 处理空表、多表或表头异常。优先处理 blocking 项 |

**保存长期别名**　`POST /api/profiles/{name}/field-aliases`。经用户确认后提交 `aliases` 对象。仅移除别名时传空对象和可选的 `remove` 数组。下例假定已有别名与新映射无冲突。

```json
{"aliases":{"区域":"region","订单量":"orders"},"remove":[]}
```

返回 `ok`、改动的表头 `changed[]` 和最终映射 `fieldAliases`。目标字段不存在或多个源表头指向同一字段时返回 400。变更前请核对旧映射。保存别名后重新预检文件，原 ZIP 票据不能复用。

## 5 指标和台账

### 5.1 模块目录与试跑

`GET /api/modules` 无参数。响应 `modules[]` 中的 `name` 是模块名，`params[]` 描述参数（`key`、`type`、`desc`、`required`），`requires_llm` 表示模块是否标记为需要模型。指标 ID 标识方案中的一次配置。

`execution` 说明执行条件。`portable` 为通用计算，`derived` 可复用满足条件的上游结果，`elasticsearch` 需要 ES。支持范围由服务端按当前方案核对。引擎不兼容、字段缺失、分页未完成时显示原因，勿自动换源。

试跑 `aggregate` 的 `metric` 示例为 `{"id":"sales","module":"aggregate","dimensions":[{"key":"area","field":"region"}],"measures":[{"key":"n","op":"sum","field":"orders","precision":2}]}`。维度可设 `grain`，支持日、周、月、季、年。`count` 不带字段统计行数，带字段统计非空数。`sum`、`avg` 按有效数值计算，`distinct` 精确去重。

同一指标最多 24 个度量。各项可带 `where` 条件数组，与全局筛选同时生效，仅限制本项。例：`{"key":"paid","op":"sum","field":"amount","where":[{"field":"status","op":"eq","value":"已付"}]}`。扩展统计按结果行返回各项 `matchedCounts`（条件命中数）与 `sampleCounts`（有效数），无分组时还可引用 `values.paid`。

`present`、`missing` 和 `valid_pct` 按行统计非空、空值和百分数，零值有效，无基数返回 null。`min`、`max`、`percentile` 使用数值字段，分位点 `percentile` 取 0 至 100，按 (N−1) × P/100 线性插值。`var_pop`、`stddev_pop` 使用总体口径，`var_samp`、`stddev_samp` 使用样本口径，不足两项时后者返回 null。

组合键用 `keys` 指定 1 至 6 列，任一列为空或空白则排除。`key_count`、`key_missing`、`key_distinct`、`duplicate_groups` 分别返回有效行、排除行、唯一键和重复键组数。`extra_rows` 每组扣除首行，`duplicate_rows` 包含重复组全部行。`extra_pct`、`duplicate_pct` 均以有效行为分母，返回百分数。

`weighted_sum`、`weight_total`、`weighted_avg`、`pair_missing` 使用 `field` 和 `weight`，仅成对有效时累计乘积和、权重和及加权均值，并另计排除行。负权重报错，权重和为零时均值为 null。

`dataset` 仅接受 `current`。`filters` 与方案允许范围取交集，`period` 含起点、排除终点。先按 `sort` 排序再应用 `limit`。`data.items` 为结果行，`total` 为命中行数，`groups` 为截断前组数。核对 `columns`、`units`、`precision`、`sampleCounts`、`engine` 和 `version`。`complete=false` 或 `approximate=true` 时不能用作完整派生输入。

`output_shape`（string）说明如何解读 `output_fields`（string[]）。`declared` 表示已声明输出字段，`dynamic` 表示部分或全部字段由参数决定，`undeclared` 表示尚未声明。即使字段列表为空，也不能据此认定模块没有输出。

模块目录与成功试跑可返回 result_schema。status 为 declared、dynamic 或 unknown。scalars 按路径列出单值，rowSets 按行集和列名列出 type、unit、nullable 和 group。百分数用 %，例如 50 表示一半。动态或未知字段不可当成空表，零行仍可使用已声明的列。requires 描述必要上游及路径。

aggregate 的 measures 参数附 rules。operations 按运算给出 field 要求、fieldTypes、业务键、权重、分位点要求和 defaultPrecision。where 按操作符说明 value 为单值、列表或禁止填写。count 可省略字段，avg 需要数值列。is_null 不传值，eq 可以传 0 或 false。

`upstream_inputs`（string[]）列出模块需要的上游输入名。比如 `facts` 对应方案 `inputs` 中的别名，实际指标 ID 要从该映射读取。返回 `checks[].source` 时逐项读取检查配置中的 `source`。

`POST /api/metrics/preview` 接收 `profile` 和 `metric`。`profile` 默认 `mock_library`，`metric.module` 必填，其余参数按模块目录填写。

试跑进度与取消　POST /api/metrics/preview 可带 X-DAT-Preview-Key，每次使用独立的 32 位小写十六进制随机值。用同一请求头和 profile 查询参数调用 GET /api/reports/preview-progress，返回 stage、done、total、message、elapsedSeconds，无活动记录返回 null。DELETE /api/metrics/preview 用相同参数和请求头申请取消，仅匹配活动试跑时返回 true。执行器在进度检查点停止，原请求返回 409。画布取数用同一方式传递标识、查询进度，取消时改用 DELETE /api/reports/preview。已发出的查询或模型请求可能仍会完成。

用户主动试跑时可传 `trialFor`（当前对话的 `conversationId`，1 至 120 字符）。方案中已有的 `count_total` 或 `terms_distribution` 返回真实统计时，响应可含 `trialId`。引用仅在当前服务进程内有效，最多保留 15 分钟，缓存满时会提前淘汰。示例和降级结果不可引用。

```json
{"profile":"demo_sales_01","metric":{"id":"group_distribution","module":"terms_distribution","field":"region"}}
```

**响应处理**　按下表顺序判断。试跑只执行目标及必要上游，共享依赖去重。只有最后一行可用于更新真实数据。

| 返回条件 | 字段类型与含义 | 接入方处理 |
|---|---|---|
| `requiresLLM=true` | `module`、`reason` 和范围对象 `scope` | 展示范围，按 5.1.1 获取确认 |
| `data._error` 有值 | 结果降级或未执行，可能仍有固定统计段 | 说明原因，保留原画布内容 |
| `mock=true` | `error` 为失败原因，`data` 为示例对象 | 标明示例，只供检查格式，保留原结果 |
| `mock=false` 且 `data.derived=true` | `data.note` 为字符串，说明本指标不直接查询 | 通过完整分析查结果 |
| `mock=false` 且有实际结果 | `data` 为模块结果对象 | 分组统计读取 `data.items[]`，按 `key` 和 `count` 取分组名与行数 |

**响应示例**　即使分组只有两行，数量也按记录条数计算。下例的两个区域各有一条记录，`orders` 列的数值不参与计数。

```json
{"mock":false,"data":{"id":"group_distribution","total":2,"buckets":[{"key":"East","doc_count":1},{"key":"West","doc_count":1}],"items":[{"key":"East","count":1,"share_pct":50.0},{"key":"West","count":1,"share_pct":50.0}]}}
```

#### 5.1.1 确认模型试跑范围

**首次请求**　`POST /api/metrics/preview`。传入方案标识与当前目标指标的完整定义，参数和提示词直接放在 `metric` 中。`inputs` 按别名映射到方案内的上游指标 ID。省略 `allowLLM` 或传布尔值 `false`。普通统计直接返回结果，目标或必要上游可能使用模型时先返回 `requiresLLM=true`。

```json
{"profile":"demo_sales_01","allowLLM":false,
 "metric":{"id":"review","module":"topic_assessment",
 "inputs":{"facts":"sales_facts"},"prompt":"根据以下材料评估主题：{payload}"}}
```

上例要求方案中已配置 `sales_facts`。高频场景模块 `topic_hotspots` 的单项试跑只取 `facts` 统计，不执行原因评估。校验未通过时先修正模块、缺失依赖或循环引用，不能退回整份报告替代试跑。

| scope 字段 | 类型 | 说明 |
|---|---|---|
| profile、metricId、module | string | 本次方案、目标指标和模块 |
| model、note | string | 模型名称和提示。先说明可能产生模型用量 |
| llmCalls | integer | 可能使用模型的去重指标数。每个指标可能不调用或调用多次，实际以服务用量为准 |
| items[] | object | id、module、role 和 requiresLLM。role 为 target、upstream 或 missing |
| complete、revision | boolean、string | 范围是否完整及其版本标识，未完整时不能确认 |

**确认与取消**　取消时不再发请求。用户明确同意后，按原请求提交 `allowLLM=true` 并将 `scope.revision` 原样填到顶层 `scopeRevision`。旧客户端可省略版本字段，但此时无法检测两次请求间的范围变化。收到 409 时重新获取范围并再次确认，禁止自动重试。

试跑不创建报告任务、不保存草稿。切换方案、内容块或修改参数后忽略旧结果。确认只对本次生效，不能作为后续试跑的默认选项。

### 5.2 向已有方案新增指标

**请求信息**　`POST /api/profiles/{name}/metrics`。路径 `name` 必填。先在模块目录确认参数，再按 5.1 试跑。传统模块创建时把参数放进 `params`。本操作只追加指标定义，不自动生成正文块。

创建 result_projection 时，在顶层 inputs.source 传已保存的指标 ID。在 params 中指定 row_set、key_column、value_column，可用 key_name 和 value_name 改名，默认 key 和 value。例如将 items 的 key、count 映射成渠道、单量。结果 rows 保持行序和空值，columns 保留列名。重复名称、已知路径冲突和依赖环在取数前拒绝。

仅 date_histogram_nested 的 params.sub_agg 接受分类对象，例如 {"type":"terms","field":"category","size":3}。field 必须来自方案字段池，size 为 1 至 1000 的整数，默认 20。省略对象则只统计时间段。

创建通用指标时保留顶层 `id` 与 `module`，将 5.1 试跑示例中的 `dimensions`、`measures` 等统计参数放入 `analysis`。不要传入 SQL、ES 查询或外部数据源标识。

| 父元素 | 元素名称 | 类型 | 必选 | 参数说明 | 示例 |
|---|---|---|---|---|---|
| — | id | string | Y | 方案内唯一，匹配 `^[a-z_][a-z0-9_-]{1,48}$` | `orders_by_region` |
| — | module | string | Y | 模块目录中的名称 | `terms_distribution` |
| — | params | object | N | 默认 `{}`，仅接收声明过的参数，值为字符串、数字、布尔值、其一维数组或上述分类对象 | 见下例 |
| — | analysis | object | 通用聚合必填 | aggregate 的统计定义。与旧版 params 互斥 | 见 5.1 |
| params | field | string | 条件必填 | 模块声明 `field` 时须填写。已配置字段池时选用池内字段 | `region` |
| params | size | integer | N | 本例限制最多返回的分组数 | `10` |

**请求示例**　向 `/api/profiles/demo_sales_01/metrics` 提交以下对象。

```json
{"id":"orders_by_region","module":"terms_distribution","params":{"field":"region","size":10}}
```

**响应示例**　HTTP 201。`ok` 表示写入成功，`id` 用于后续引用，`written` 列出写入的文件名。

```json
{"ok":true,"id":"orders_by_region","written":["metrics.yaml"]}
```

遇到 409，检查指标重名、正在排队或运行的报告以及配置是否被修改。请求中断后先按 4.3 读取 `parts.metrics.metrics`，核对同名定义再决定是否重试。

### 5.3 台账配置和试跑

| 请求信息 | 入参 | 返回结构 |
|---|---|---|
| `GET /api/profiles/{name}/ledgers` | 方案标识 | `profile`、`revision`、`count`、`ledgers[]`。每项有 `key`、`metric`、`sheets[]`；工作表含 `sheetName`、`rows` 和 `columns[]` |
| `POST /api/profiles/{name}/ledgers/dry-run` | `config` 必填，按台账键组织。`limit` 默认 5，建议传 1 至 50 | `profile`、`limit`、`sheets[]`。逐表读 `error` 或 `header`、`rows`、`totalRows`、`truncated`。若有 `mock` 和 `mockReason`，显示模拟提示 |
| `PUT /api/profiles/{name}/ledgers` | `ledgers` 必填。传 `replace:true` 时按完整映射替换 | `ok`、`written`、`count`。省略 `replace` 会沿用按位置补旧字段的行为 |

**试跑报文**　每个台账指定一个 `metric` 和至少一张工作表，`rows` 指向指标结果数组。列 `key` 为取值路径，`label` 为表头。

```json
{"limit":5,"config":{"summary":{"metric":"group_distribution","sheets":[
  {"sheet_name":"区域","rows":"items","columns":[{"key":"key","label":"区域"},{"key":"count","label":"数量"}]}
]}}}
```

保存前把查询结果中的台账数组按 `key` 转为映射，逐层展开台账、工作表和列的 `options`，将 `sheetName` 转为 `sheet_name`。试跑通过后，提交 `replace:true` 和完整的 `ledgers` 映射。默认兼容模式只更新台账顶层的 `metric` 和 `sheets`，其余顶层选项沿用旧值。只提交一项可能移除其他台账。

## 6 对话

`POST /api/chat` 返回单个 JSON 对象，`POST /api/chat/stream` 返回 `application/x-ndjson`。两者均需部署对话服务，使用相同请求结构。

`POST /api/chat` 和 `POST /api/chat/stream` 的响应头包含 `X-Request-ID` 和 `X-DAT-Turn-ID`。两者均为 32 位小写十六进制，分别用于关联一次 HTTP 请求和一轮问答；轮次标识也会写入聊天历史的 `turn` 字段，并随转发传给对话服务。它们只用于排障，不能作为认证或操作授权凭据。

服务日志只使用路由模板和固定的结构化字段，不记录完整查询串、请求体、对话正文、工具参数返回值或业务明细。普通请求在响应结束时写一条摘要；流式请求另记工具完成、提案发出和终态。`200` 只代表响应已开始，收到 `done=true` 才记为业务成功；`error`、缺少 `done`、客户端断开和主动停止分别记录失败阶段与安全错误码。

`POST /api/chat/receipts` 接收浏览器补充的结构化回执，仅用于日志关联，不修改方案、草稿或会话。请求体为 `{"events":[...]}`，单次最多 50 条。每条含 `event`、`requestId`、`turnId`，可带 `proposalId`、`stepId`、`draftId`、`saveRequestId`、`operationId` 和 `outcome`。事件为 `turn_finished`、`proposal_received`、`proposal_blocked`、`proposal_pending`、`proposal_accepted`、`proposal_rejected`、`proposal_no_change`、`proposal_undone`、`proposal_redone`、`proposal_saved` 或 `proposal_expired`。标识只接受安全的有限字符，服务不校验其写入权限。响应为 `{"ok":true,"accepted":1}`；回执发送失败不得阻塞对话或写入。

`GET /api/chat/history` 按必填查询参数 `conversationId` 读取记录。标识限 1 至 120 个英文字母、数字、点、下划线或短横线。响应含 `conversationId` 和 `messages[]`。用户消息读 `text`，助手回复读 `content`，两者均含 `role` 和 `at`。助手消息可带 `trialReceipt`，其 `status` 为 `attached` 或 `not_attached`；`not_attached` 时 `reason` 可为 `expired`、`stale`、`mismatch` 或 `invalid`。回执不含试跑标识或统计明细。无记录时返回空数组，无效标识返回 400。

| 父元素 | 元素名称 | 类型 | 必选 | 参数说明 | 示例 |
|---|---|---|---|---|---|
| — | conversationId | string | Y | 接入方生成的非空会话标识，同一轮次序列复用，不同用户或新会话应更换 | `demo-thread-01` |
| — | text | string | Y | 非空问题 | `这份报告有哪些章节？` |
| — | profile | string | N | 工具查询的方案标识 | `demo_sales_01` |
| — | context | object | N | 可传当前章节与选中内容块，只传必要字段 | `{"sectionId":"group_summary"}` |

**请求示例**　`context` 仅附带本次提问需要的信息。切换用户或方案时，建议生成新的 `conversationId`，避免把上一轮内容带入当前对话。

```json
{
  "conversationId":"demo-thread-01", "profile":"demo_sales_01",
  "text":"这份报告有哪些章节？",
  "context":{"sectionId":"group_summary","sectionTitle":"按region统计","metricCount":1}
}
```

报告生成和 AI 对话共用 `LLM_BASE_URL`、`LLM_MODEL`、`LLM_API_KEY`、`LLM_PROTOCOL` 和 `LLM_AUTH_TYPE`。按服务商提供的原名填写模型名，可包含斜杠。旧的 `PI_CHAT_MODEL` 和用户 Pi 配置不参与选模。缺少地址、模型名或密钥时，对话返回 400。

DAT 发送前检查 `GET /health`。对话服务须返回 `modelSelectionProtocol=3` 和 `strictModelSelection=true`。协议不兼容时返回 503，不发送消息、不写对话历史。对话服务仅取得本轮临时授权，真实密钥由 DAT API 使用。授权在请求结束或超时时失效。响应的 `model` 为所选模型名，失败时不自动换模型。

用户的 `text` 保持原文。`context` 中的 `referenceLabel`、`metricReference`、`moduleReference` 及草稿、回执和获准引用的试跑摘要只作为本轮系统背景。切换模型或思考档位后，仍在使用的同一会话保留历史。

`LLM_REASONING_EFFORT` 为 `off` 时请求关闭思考。其他档位包括 `minimal`、`low`、`medium`、`high`、`xhigh` 和 `max`。留空采用默认行为。可用 `thinking_level` 核对对话档位，实际能力由模型服务决定。更新配置后下一轮对话和新报告使用新设置。

正式操作由用户审阅。Pi 的 `request_operation` 只发核对请求，不接触确认凭据。`POST /api/operations/review` 接收 `requestId`（32 位小写十六进制）、`profile`、`revision` 和 `kind`。从最新方案详情或对应编辑接口取版本。生成报告用 `generate`，正文覆盖用 `body` 并提供 `parts`，台账替换用 `ledgers` 并提供完整的 `ledgers` 对象。

导入用 `import`，需附 `filename`、`sha256`、`mapping` 和 `recreate`。从表头预检响应取文件摘要与版本，ZIP 还须附 `archiveToken`。审核响应含 `id`、`impact`、`proof` 和以秒计的 `expiresAt`，有效期 5 分钟。确认凭据仅留在当前页面，禁止写入模型消息、日志或历史。

本地文件默认追加。按标识更新时用 POST /api/operations/review-merge，表单 file 提交原文件，request 提交 import 请求 JSON，另含 mergeFields（要覆盖的非标识原始列数组）。需映射全部必填字段，不能同时替换。单键或组合键必须唯一且非空。相同重复行跳过，同键冲突拒绝。新记录写入全部映射列，匹配记录只更新指定列，空白会清空。确认沿用下述流程。版本模式为 merge，added、updated、skipped 分别为新增、更新、跳过条数。

`POST /api/operations/{op}/confirm` 使用表单提交 `proof` 与原请求的 JSON 字符串 `request`，单表导入同时提交原文件 `file`。ZIP 不再传文件，首次确认响应的 `result.archive` 含合并清单，后续查询回执不保留清单。拒绝用 `POST /api/operations/{op}/reject`，JSON 仅需 `proof`。参数变化、版本变化和过期均须重新核对。重复确认只查原回执。

断线用 `GET /api/operations/{op}` 核实。`review` 等待确认，`running` 执行中，报告进度沿用 `result.jobId`。`done` 和 `failed` 表示已完成和失败，`expired`、`changed`、`rejected` 均不执行。`unknown` 表示原服务已中断，应先核对原索引、方案或成品。不要自动重发。

运行中的流式请求在 `context.controlId` 绑定 32 位随机小写十六进制标识。`POST /api/chat/queue` 提交同一 `conversationId`、`controlId`、`action` 和 `text`。`steer` 在工具批结束后补充，`followUp` 排队追问，`clear` 清空尚未投递的消息。流中 `queue` 是待投递列表，`supplement` 表示已投递。`settled` 表示模型停止工作，仍需 `done` 确认传输完成。

`GET /api/chat/history` 可按 `profile` 过滤。服务重启后，从同会话、同方案恢复最近 32 轮以内、累计不超过 48 000 字的已完成问答。旧版无归属历史只展示。未完成轮次和附带试跑引用的轮次不用于恢复模型上下文，不重放提案或确认。

**普通响应示例**　`model`、`thinking_level` 允许为 `null`。若返回 `model_fallback=true`，仅当 `requested_model` 存在且非空时，才可据此对照实际模型。

```json
{"conversationId":"demo-thread-01","content":"报告包含数据概览。","toolsUsed":["get_report_structure"],"model":"demo-model","thinking_level":null}
```

**流式交互**　代理应关闭响应缓冲。前端可逐段显示内容，只有收到成功结束事件才将回复标记为完整。

```mermaid
sequenceDiagram
    autonumber
    participant U as 业务前端
    participant B as 接入方服务
    participant D as DAT 接口
    U->>B: 提交问题和当前方案
    B->>D: POST /api/chat/stream
    D-->>B: HTTP 200 + NDJSON
    loop 逐行解析事件
        D-->>B: tool 或 delta
        B-->>U: 更新进度或追加文字
    end
    alt 收到 done 为 true
        D-->>B: content 和 toolsUsed
        B-->>U: 用完整回复替换临时文本
    else 收到 error 或提前断流
        B-->>U: 标记本次回复未完成
    end
```

**图 3　流式问答与终态处理**

**流式响应示意**　每行一个 JSON 对象，按换行拆分。一次网络读取可能只有半行，也可能包含多行。

```jsonl
{"tool":"get_report_structure","stepId":"s1","stepState":"running"}
{"tool":"get_report_structure","stepId":"s1","stepState":"done","stepMs":18}
{"delta":"报告包含"}
{"delta":"数据概览。"}
{"done":true,"content":"报告包含数据概览。","toolsUsed":["get_report_structure"],"model":"demo-model","thinking_level":null}
```

| 事件字段 | 类型 | 接入方处理 |
|---|---|---|
| `tool` | string | 显示工具调用进度，可出现多次或不出现 |
| `stepId`、`stepState` | string | 同一轮按步骤 ID 更新。状态为 running、done 或 failed。校验被拒也会失败 |
| `stepMs`、`stepError` | number、string | 可选的耗时（毫秒）和失败原因 |
| `stepOutcome` | string | 可选终态类别：ok、validation_rejected、validation_failed、needs_profile、failed 或 error |
| `toolSteps` | object[] | 每项含 id、tool、state，可带 ms（毫秒）、error（失败原因）、summary（摘要）。历史消息的 steps 同形，旧记录可缺省可选字段。 |
| `delta` | string | 按到达顺序追加到当前回复 |
| `done`、`content` | boolean、string | `done=true` 时以 `content` 为最终全文，避免追加两次 |
| `toolsUsed` | string[] | 成功时记录实际工具名单，失败事件中也可能出现 |
| `error` | string | 终止本轮，展示失败原因。即使 HTTP 状态为 200 也要处理此事件 |
| `errorCode` | string | 错误事件可携带的安全类别码，仅用于定位阶段，不替代展示文案 |
| `notice` | object | `kind` 为 `retry` 或 `compact`。本轮进度可随更晚事件替换，终态另随 `done.notices` 返回 |

主动停止时中断流式请求并保留已显示的内容。上一轮仍在收尾时，同一会话可能收到包含 409 的错误事件。等待收尾后再发送，先核对已收到的提案。步骤完成不代表提案已经保存。

`notice` 反映实际发生的模型自动重试和上下文压缩。`retry.state` 为 `waiting`、`recovered`、`exhausted` 或 `stopped`，等待事件可带 `attempt`、`maxAttempts` 和 `delayMs`；`compact.state` 为 `running`、`done`、`failed` 或 `stopped`，并可带 `reason`、`willRetry`。只显示事件给出的次数和等待时间，不承诺一定恢复。等待或进行中的状态仅用于本轮进度，`done.notices` 只保存已落定的结果；历史刷新可显示这些结果。压缩摘要、内部错误原文和旧工具结果不得作为当前画布或试跑证据。

### 6.1 审阅 AI 草稿提案

同一轮按 stepId 合并工具事件。stepState 为 running、done 或 failed，可带 stepTarget、stepSummary、stepMs 和 stepError。台账工具运行时可用 stepStage 报告进度（metric、validate、existing、review）。停止时只标记未结束的步骤。按 draftOp.stepId 关联提案，工具完成不代表已应用。

设计新报告时，在 `context` 中设置 `planMode` 为 `new`，省略 `profile`。要继续补充，在 `planMode` 填 `extend`，并用 `profilePlan` 传入用户刚审阅的完整方案（见 4.2.1）。只传设计配置，勿附数据行、凭据或正式报告。服务端合并新增项并预检，仍用 `profilePlan` 提案返回完整候选方案。收到后核对会话与原草稿是否仍一致。用户可保留原方案或采纳补充，采纳后仍需手动确认创建。

用户选择引用后，只在本轮传 `context.trialId` 和对应的 `context.blockMetric`。服务端核对会话、方案、指标和配置版本。引用失效时请重新试跑。模型只收到统计范围、命中记录数、分组覆盖情况和可确认的首项，不附明细。分组截断时只能报告返回组数，不能推断全部组数。追问不触发取数。

`POST /api/chat` 的响应和 `POST /api/chat/stream` 的 `done` 事件仅在请求携带 `trialId` 时返回 `trialReceipt`。`status` 为 `attached` 表示本轮实际附加经核验的摘要；`not_attached` 表示未附加，`reason` 可为 `expired`、`stale`、`mismatch` 或 `invalid`。未携带 `trialId` 不返回该字段。客户端应在收到该回执前显示待核验，不将请求失败或中断标为已附。

context.draftReceipts 最多传 30 条相关操作回执。每条含 id、kind、targetId、source（ai 或 manual）和 status（待审、已应用、已拒绝、已撤销、已保存或无变化），可带 title 和 stepId。同一操作或工具调用只保留最新状态。

修改已有台账的列或追加工作表时，传 `context.ledgerSnapshot`。`profile` 须与请求一致。`status` 为 `ready` 时，`revision` 取自台账查询，`dirty` 表示有未保存的修改，`text` 是当前完整台账配置按台账名组织的 JSON 字符串。`loading` 或 `invalid` 时请先完成加载或修正草稿。

收到带 `baseText` 和 `baseRevision` 的提案后，分别与当前草稿文本和版本逐项比对。任一不符都应保留现有草稿，重新请求建议。正文编辑器使用的 `context.shortEdit` 只在当前方案、本轮对话和对应草稿内有效，切换后不要复用。

需要编辑建议时使用 `POST /api/chat/stream`。同一会话一次只发送一条请求。每轮在 `context` 中附上 `draftDirty` 和 `draftChapters`。章节和小节使用稳定的 `id`、`title`，小节的 `blocks` 可传数量，或按顺序传入仅含 `no`、`type`、`metric`、`title` 的块摘要数组。显式空数组代表空草稿。不要在上下文中附带原始明细和凭据。

```json
{"conversationId":"demo-edit-01","profile":"demo_sales_01",
 "text":"把区域分布改名为各区订单量",
 "context":{"draftDirty":true,"draftChapters":[
  {"id":"overview","title":"概览","sections":[
   {"id":"region","title":"区域分布","blocks":1}]}]}}
```

**提案事件示例**　流中出现 `draftOp` 时先展示待审项。`done` 表示回复结束，草稿是否生效、配置是否写入分别由接受操作和保存回执确认。

```json
{"draftOp":{"kind":"renameNode","targetType":"section",
 "chapterId":"overview","sectionId":"region","key":"sec:overview:region",
 "title":"各区订单量","summary":"将区域分布改为各区订单量"}}
```

| kind | 目标与主要字段 | 审阅要点 |
|---|---|---|
| renameNode | key、title | 章节键为 ch:章节ID，小节键为 sec:章节ID:小节ID。当前标题变化时保留手改 |
| addChapter、addSection | title，新增小节还需 chapterId | 独立分配新标识，逐项核对父章节和顺序 |
| deleteChapter、deleteSection | chapterId，删除小节还需 sectionId | 确认影响范围。目标或内容已变化时重新审阅 |
| addBlock | sectionId、blockType、metric、title | 核对目标小节和指标，接受时不自动生成报告 |
| moveSection | chapterId、sectionId、position | 核对所属章节和目标位置 |
| moveBlock、duplicateBlock | sectionId、blockIndex | 块序号从 1 开始。移动另含目标位置 position |
| updateBlock | sectionId、blockIndex、metric、patch | 核对新指标和配置差异。换绑后重新取数 |
| ledgerProposal | ledgerKey、config、isNew，可带 baseText 和 baseRevision | 在台账中独立审阅和保存 |
| profilePlan | plan、summary | 展示待审方案。按 4.2.1 确认创建后再打开 |

接入方应隔离会话、方案和草稿，忽略已切换方案的迟到事件。流中断后核对已有待审项，避免重复应用。全部接受时顺序计算，任一冲突均不提交该批。遇到手改或其他轮次阻隔，先逐步撤销或仅拒绝待审项，不要覆盖较新的编辑。保存方法见 4.3。

## 7 运维接口

| 请求信息 | 请求参数 | 响应参数 |
|---|---|---|
| `GET /api/health` | 无 | `ok`、`version`、`repo`（服务端路径）、`profiles`（方案目录是否存在）。另行确认数据源和模型可用性 |
| `GET /api/settings` | 无 | `settings` 为配置项，`groups` 为分组，`effective` 反映部分运行值。敏感项只用脱敏提示 |
| `PUT /api/settings` | `{"settings":{"LLM_TIMEOUT_SECONDS":"120"}}` | 管理端写入并触发重载，返回 `ok`、`written`（数量）、`applied`（提交的键名）。调用后读回实际生效值 |
| `POST /api/settings/test-connection` | `kind` 可选 `es`、`model` 或 `models`。`settings` 临时覆盖配置，不写盘 | 返回 `ok`、`kind`、`message`。`es` 探测端口。`models` 返回模型名列表 `models`。`model` 测试报告连接，附 `checkChat=true` 时另测带工具定义的流式对话。成功时返回 `latency_ms` |

只读写 `groups` 列出的选项。已有密钥时，更换或测试其他模型地址须同时提供新密钥。设置值须为单行文本，不能引用环境变量。进程环境覆盖所提交的模型设置或数据源地址时，API 拒绝保存。Elasticsearch 已启用账号密码时，请在部署端一并更换地址和凭据。

## 8 异常处理与验收

| HTTP 或业务信号 | 接入方处理 |
|---|---|
| 400 | 读取 `detail`，修正业务参数、字段名或文件格式。例 `{"detail":"显示名不能为空"}` |
| 404 | 区分方案不存在、没有已完成的成品、任务号失效或文件已移除。例 `{"detail":"job 不存在"}` |
| 409 | 名称占用或分组更新冲突。重新读取方案并确认当前状态后再操作 |
| 422 | 请求结构不符，按 `detail[].loc` 定位字段，读取 `msg` 和 `type` |
| 500 / 502 / 503 / 504 | 记录时间、接口和任务号。写入失败先读回；普通对话依次检查上游错误、服务可用性和超时 |
| 200 且业务未完成 | 检查 `mock`、`stale`、逐表 `error`、任务 `status` 或流式结束事件。避免重复提交已受理的任务 |

联调验收至少覆盖一次从 `jobId` 到实际文件的取回、一次未知任务号、一次模拟回退识别。接入在线预览时检查浏览器中可见的文件内容。接入配置写入时，只用隔离测试方案，重新读取并核对未编辑字段。
