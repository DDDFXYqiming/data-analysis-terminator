# 报告引擎开发与维护指南

配置示例见第 1–2 节，指标与扩展见第 3–4 节，输出见第 5 节。提交改动前看[维护与评审](#6-维护与评审)，跨模块改动对照[设计矩阵](#7-mit-公理设计矩阵)。另见[运行与配置](interfaces.md)、[对接规范](integration.md)和[界面设计](../DESIGN.md)。

## 1. 配置一份 Profile

[加载器](../src/terminator/config/profile.py)按 `--profile`、`REPORT_PROFILE` 的顺序选择。源码默认用 `profiles/mock_library`，缺少时尝试包内的 `mock_story_rail`。
`data`、`metrics`、`report` 必填，`render`、`narrative` 可选。每部分按 `.yaml`、`.yml`、`.json` 的顺序查找。

在 `profiles/demo_loans/` 创建以下四个文件。在仓库根目录准备 `loans.xlsx`，工作表名为「借阅」，首行依次填写「编号」「日期」「类别」。录入三条编号各异、日期有效的记录，类别依次为文学、文学、历史。

确认 ES 可用并使用新的 `demo_loans` 索引，执行 `python -m terminator run --profile profiles/demo_loans --input loans.xlsx`。核对导入成功 3 行、失败 0 行。章小结应为 3 册次，正文和台账应列出文学 2 册次、历史 1 册次。HTML 页脚说明可由方案设置。

```yaml
# data.yaml
adapter: field_pool
es_index: demo_loans
sheet_name: 借阅
field_aliases: {编号: loan_id, 日期: timestamp, 类别: category}
required_fields: [loan_id, timestamp, category]
field_types: {loan_id: string, timestamp: datetime, category: string}
```

```yaml
# metrics.yaml
metrics:
  - {id: total, module: count_total}
  - {id: by_kind, module: terms_distribution, field: category, size: 10}
```

```yaml
# report.yaml
title: 借阅统计
outputs:
  markdown: [{key: md, filename: loans.md, chapter: null}]
  html: [{key: web, filename: loans.html}]
  docx: [{key: word, filename: loans.docx}]
chapters:
  - id: overview
    number: 1
    title: 借阅概况
    sections:
      - {id: kinds, title: 分类统计, renderer: table_section, metrics: [by_kind]}
```

```yaml
# render.yaml
content_templates:
  html_show_hero_badges: false
  html_show_footer_meta: false
  chapter_summaries:
    overview: [{metric: total, text: "共借阅 {total} 册次"}]
  sections:
    kinds:
      blocks:
        - type: table
          metric: by_kind
          rows: items
          columns: [{key: key, label: 类别}, {key: count, label: 册次}]
        - {type: chart, metric: by_kind, rows: items, chart_type: bar, label: key, value: count, unit: 册次}
ledger_filename: loans.xlsx
ledgers:
  loans:
    metric: by_kind
    sheets:
      - sheet_name: 分类统计
        rows: items
        columns: [{key: key, label: 类别}, {key: count, label: 册次}]
```

各输出用不同的 `key`。`chapter` 留空输出全篇，填章 ID 输出单章。小节 ID 要与 `content_templates.sections` 下的键一致。
`narrative.yaml` 用顶层 `metrics` 声明所需指标。在 `chapters.<章 ID>` 下填 `prompt_path`、`fields` 和 `fallback_path`。
路径相对 Profile 目录。`fields: [total]` 让[叙事引擎](../src/terminator/narrative/builder.py)用 `ReportData.total` 替换提示词中的 `{total}`。模型不可用或重试耗尽时读取兜底文本。

### 只在子表中筛选行

同一指标可以同时输出全表和条件子表。在 `render.yaml` 的 `content_templates.sections.kinds.blocks` 中追加下面的块，保留前面的全表：

```yaml
- type: table
  metric: by_kind
  rows: items
  title: 占比至少四成的类别
  row_filter: {key: share_pct, op: gte, value: 40}
  limit: 5
  columns: [{key: key, label: 类别}, {key: share_pct, label: 占比, format: percent}]
  empty_text: 没有达到四成的类别。
```

先筛选已返回行，再按 `table_order`（如 `{key: count, direction: desc}`）稳定排序，最后限行、格式化。默认沿用原序或趋势排序，空值最后。上例只显示文学（66.67%），分母、指标的 `size` 和其他表不变。普通台账工作表也可独立筛选，不能与 `nested` 合用。

- `key` 先匹配完整列名，再读点路径（如 `top.0.share_pct`），可用隐藏列。
- 数值比较用 `gt/gte/lt/lte`，阈值与原值同单位。四成在百分数列填 40，在比值列填 0.4。接受数字字符串，排除布尔、缺失、非有限值和带百分号的字符串。
- 文本用 `{key: key, op: contains, value: "文学"}`，区分大小写，按子串匹配。缺列或类型不符的行不入选。无匹配时显示 `empty_text`，无效条件报错。

这类筛选只改变显示。要另算统计范围，见[独立样本子表](business-rule-subtables.md)。

## 2. 输入与样本范围

- [文件读取](../src/terminator/data/excel_loader.py)支持单个 Excel 或 CSV。目录默认读 `.xlsx`、`.xlsm`，忽略 `~$` 临时文件，可用 `input_glob` 限定。未指定 `sheet_name` 时读首张表。
- `field_aliases` 从表头映射到内部名。`excel` 预检首本，默认的[字段池](../src/terminator/data/field_pool.py)逐本校验，只取 `required_fields` 声明的内部列。若提供 `field_types`、`field_roles`、`field_aliases`，必须覆盖选中列。分类可用 `string/display`，数值可用 `number/calculate`。
- [ES 导入](../src/terminator/data/importer.py)优先用方案 `es_index`，缺省用 `ES_INDEX`。方案宜独占索引。同 ID 后写覆盖前写。新建索引把 `string` 映射为 `keyword`，改配置不更新存量映射。
- [传统 ES 查询](../src/terminator/data/query_scope.py)按 `date_field`（默认 `timestamp`）包含起止日。指定 `target_month` 时再匹配 `month_field`（默认 `data_month`）。`scope: all` 仅将本指标的基础查询改为 `match_all`，模块仍可追加过滤。上下游各用自己的范围。
- [分组取样](../src/terminator/analysis/metrics/standard/top_hits_by_term.py)用 `group_field`、`top_size`、`source_fields` 控制分组、条数和返回列。总数用 `count_total`。[日报排行](../src/terminator/analysis/metrics/standalone/configurable_daily_common.py)超过每标签上限时等距抽摘要、随机抽引文候选。

### 派生字段与文档标识

需要对全文列做精确分组时，在 `data.yaml` 用 `keyword_subfields: [weekday_name]` 指定已声明的 `text` 字段，指标引用 `weekday_name.keyword`。普通导入和示例脚本共用建索引规则。既有索引不会自动补齐历史值，先在新索引验证分组和总数，保留原索引。

在 `data.yaml` 中按计算顺序声明 `derived_fields`。`source` 使用表头映射后的字段名。两种适配器都在写入前计算这些列。`identity_fields` 可由多列组成，ES 缺少完整标识时按行内容计算摘要。本地数据集的唯一键约束见[接入边界](#接入边界)。

```yaml
identity_fields: [loan_id]
derived_fields:
  month_key: {op: date, source: timestamp, format: "%Y-%m"}
  weekday: {op: weekday, source: timestamp, labels: [一, 二, 三, 四, 五, 六, 日]}
  collection: {op: lookup, source: category, values: {文学: 文艺, 历史: 社科}, default: 其他}
```

另可用 `quarter` 取季度，用 `hour_range` 按 `ranges` 中的 `start`、`end`、`label` 分时段（含起点、不含终点），用 `elapsed_hours` 取 `source` 至 `end` 两列的小时差。`threshold` 在数值严格大于 `limit` 时为 1，否则为 0。字段值只在用户自己的方案中定义。

## 3. 指标依赖与结果

ES 的 `sample_records` 默认按 `_doc` 取样，取最新记录须显式指定 `sort: [{created_at: {order: desc}}]`。

模块库表单用 `PARAM_SCHEMA.formOmit` 说明省略参数的后果，`formOmitChangesShape` 提示输出形状变化，`formOptions` 限制可编辑选项。关闭时间细分时省略 `sub_agg`。表单未开放的复杂选项仍按原配置执行。

[`load_metric_requirements()`](../src/terminator/config/profile.py)按首次引用顺序合并下列声明。各类引用仍保留原来的位置和写法，无须迁移旧方案。

| 文件 | 触发计算的字段 |
|---|---|
| `report.yaml` | `chapters[].sections[].metrics` 和顶层 `metrics` |
| `render.yaml` | `content_templates.chapter_summaries.<章 ID>[].metric`、`content_templates.chapter_overviews.<章 ID>` 中已定义的 `{指标.字段}`、小节表格（含并排子表）的 `province_column.metric`、`ledgers.<组名>.metric` |
| `narrative.yaml` | 顶层 `metrics` |

- `blocks[].metric` 供渲染时取数。新增块时把指标写入小节的 `metrics`。删掉正文表格后，台账引用的指标仍会计算。
- `metrics.yaml` 中 `id` 唯一，`module` 选择实现，`inputs` 把本地名映射到上游 ID。其余字段进入 [`MetricDefinition.params`](../src/terminator/config/schema.py)。
- 例如，把 `topic_facts` 的实例命名为 `theme_facts`。给 [`topic_coverage`](../src/terminator/analysis/metrics/standalone/topic_coverage.py) 配置 `inputs: {facts: theme_facts}`，它就能从 `context["metric_inputs"]["facts"]` 取数。
- `validate_profile()` 检查必填项和指标引用。[执行器](../src/terminator/analysis/metrics/execution.py)拒绝重复 ID，沿 `inputs` [展开依赖](../src/terminator/analysis/metrics/_query_plan.py)。遇到未知 ID 或循环时，执行器在查询前报错。
- [归一化结果](../src/terminator/analysis/normalize.py)按 ID 存入 `ReportData.metric_results`。`raw` 保留按章组织的兼容视图。`terms_distribution` 的行在 `items`，`date_histogram` 的点在 `points`。

区域异常和分组摘要通过 `category_field`、`target_value`、`reference_value` 区分目标组和对照组。`province_field` 可指向任意区域或组织字段。`anomaly_province` 可用 `allowed_regions` 限定参与比较的值。`daily_two_chapter_summary` 可独立启用 `llm_enrich`、`quote_llm`、`overall_llm_enrich`，默认仅按统计值和模板生成。

## 4. 扩展模块

### 通用指标与数据源

既有方案没有 `data.engine` 时继续使用 Elasticsearch 和原来的模块、索引、查询与口径。新建文件方案可选择 `duckdb`，由 DAT 分配 `data.dataset_id`，无需配置 ES 服务。`elasticsearch` 方案使用当前方案绑定的索引。指标只能读 `current`，不得传入路径、索引、SQL 或 ES DSL。

通用聚合在 `metrics.yaml` 声明一次。以下示例要求字段池声明 `store`、`order_id`、`status` 为文本，`paid_amount` 为数值，`paid_at` 为日期时间。每行金额是明细分摊金额，订单号保留前导零。

```yaml
metrics:
  - id: store_sales
    module: aggregate
    dataset: current
    timezone: "+08:00"
    dimensions: [{key: store, field: store}]
    measures:
      - {key: records, op: count}
      - {key: valid, op: count, field: paid_amount}
      - {key: revenue, op: sum, field: paid_amount, unit: 元, precision: 2}
      - {key: average, op: avg, field: paid_amount, unit: 元, precision: 2}
      - {key: orders, op: distinct, field: order_id, unit: 单}
    filters: [{field: status, op: eq, value: paid}]
    period: {field: paid_at, start: "2026-01-01", end: "2026-03-01"}
    sort: [{key: revenue, order: desc}]
```

- 月度维度用 `{key: month, field: paid_at, grain: month}`。粒度有 `day/week/month/quarter/year`，周一为周首。`period` 含起点、不含终点，运行接口的结束日则包含当天。时间优先按显式偏移解析，无偏移按方案时区入库。分桶用定义或方案的固定偏移，默认 UTC。
- 字段来自方案字段池。`row_filters`、月份、运行区间与指标条件取交集，度量自身的 `where` 再筛一次。支持 `eq/ne/in/gt/gte/lt/lte/is_null/not_null`，不等比较排除空值。空分组单列，零有效。没有有效值时和与均值为 `null`，`distinct` 仅数不同非空值。
- `items` 供表格、图表和台账复用。`total` 是匹配明细数，`groups` 是截断前组数，`sampleCounts` 是各行度量的有效样本数。按原值排序，同值按维度升序、空值最后，再限行和舍入。`units/precision` 标注单位与精度。`complete/approximate` 标注完整性与近似性，截断或近似结果不能当完整派生输入。
- 统一结果带 `engine`、`dataset`、`version`、`columns`、`labels` 和 `filtered`。本地另含 `datasetId`，ES 的 `version` 为空。

#### 接入边界

**文件与版本**

- 新文件适配器实现 [DataAdapter](../src/terminator/data/adapters.py) 并注册到 `ADAPTERS`。`validate_source(path)` 返回 `ValidationResult`，`load(path)` 返回总行数和可迭代记录。
- ZIP 按文件名确定基准表与记录顺序。并行解析须限制排队数量、共用解压预算、支持逐表回退。仅在全选列且无额外非空检查时直读预检流。保留类型转换、跨表重复行编号和按键覆盖顺序。
- 增量导入核对版本、旧文件路径与摘要、列映射和写入方式。整包行数与本次处理行数分开核对，部分成功或转换失败不发布复用记录。
- 本地数据集只允许首个写入方案更新，同一时间一个写入者。在 `data/datasets` 校验新文件后发布清单，失败保留旧版。追加保留旧行并拒绝整批重复，替换从空表开始。`identity_fields` 必须能区分明细，多商品订单不能只用订单号。复制方案不复制版本，备份须同时保留方案和数据目录。

**计算引擎**

- 在[数据源](../src/terminator/data/source.py)声明能力，在[执行入口](../src/terminator/analysis/portable/runtime.py)绑定版本和执行器。一次分析固定同一版本，明细与聚合共用字段类型、权限和时间规则。新运算须在两端核对同样本、空集和错误路径。不支持时明确拒绝，禁止自动换引擎。
- [DuckDB](../src/terminator/analysis/portable/duckdb.py) 只读固定版本，禁用外部文件与扩展自动加载。使用支持文件锁的本地磁盘，为完整版本预留空间。数值至多 26 位整数、12 位小数，日期时间到毫秒。本地可执行通用聚合、`duplicate_groups`、`topic_facts` 及已适配的派生模块。
- [ES 通用聚合](../src/terminator/analysis/portable/elasticsearch.py)使用单索引 PIT。核对映射、总数与单值性，再用 composite 遍历组合键。文本用未归一化的 keyword，数值用 double 或兼容整数，日期用 date。按引擎存值计算，每个非空值桶贡献一次精确去重，和与均值按频次加权。不能用估算替代精确去重。遵守[组合键与分组上限](../src/terminator/analysis/portable/query.py)，超限、超时、分片失败或缺页时停止返回统计值。
- 扩展度量按维度与所需字段联合分桶，交给[统计函数](../src/terminator/analysis/portable/statistics.py)按频次计算。仅检查字段存在性时 ES 可按文档统计多值字段。组合去重、分位数、方差和加权统计按目标粒度重算。

**扫描与复用**

- 只有同次执行、范围相同、无上游依赖且能独立消费的模块可合读明细。声明所需字段，逐页处理，按依赖顺序返回。取消或分页不完整不发布预览。
- 画布与正式报告仅复用范围、版本、访问条件和统计定义一致的结果。正式生成补算预览跳过的模型步骤与下游，强制取数绕过缓存。验证重启、外部同量改写和增量写入。导入记录与最近成功取数仅存本机 `data/computed/`，按业务数据保护。
- 仅相邻追加版本、相同字段与过滤条件、完整分组可复用聚合中间值。合并原始和与有效样本数后再求均值、排序、截断和舍入。跨批去重、分位数、替换或缺缓存走全量。优化后逐项对照同输入全量结果，分别记录导入、扫描和整次取数耗时。

### 指标与渲染扩展

1. 按 [MetricModule](../src/terminator/analysis/metrics/_protocol.py) 实现 `Module`，声明 `module`、`PARAM_KEYS`、表单参数及输出形状，加入[注册表](../src/terminator/analysis/metrics/_registry.py)的 `_discover_modules()`。目录与试跑共用[结果契约](../src/terminator/analysis/metrics/result_contract.py)的 `describe`。已知输入冲突在构造请求前拦截，动态列在运行时校验。
2. 新通用指标参照 [aggregate](../src/terminator/analysis/metrics/standard/aggregate.py)，由 `build_analysis(definition)` 返回 [AnalysisSpec](../src/terminator/analysis/portable/definition.py)。度量规则来自 `measure_catalog()`，引擎只收经 [bind](../src/terminator/analysis/portable/query.py) 校验的查询。渲染器不拼查询。
3. 传统 ES 指标在 `build_query` 中基于 `context["query"]` 追加条件。普通查询走 `_msearch`，`__standalone__: true` 或有正数 `size` 且无 `aggs` 时单查。符合条件的独立查询最多四路并行，同组相同查询只取一次。
4. 完整明细用 `__scroll__: true`，大批量实现 [normalize_pages](../src/terminator/analysis/metrics/standalone/topic_facts.py)。日报和预警的 `fetch_size` 只管页大小。按原始命中数校验完整性，取数与归一化共用截止日。用含无效行的首页、跨页窗口和异常空尾页验证。
5. `normalize` 从 `metric_inputs` 读取上游，输出 `id` 及 `items`、`rows` 或 `total`。[纯派生](../src/terminator/analysis/portable/derived.py)的 `build_query` 返回 `None`，校验上游完整性、列与粒度，不另发查询。投影即使零行也保留声明列。
6. 必须调用模型的模块标记 `REQUIRES_LLM = True`。可选增强按实际开关更新 [metric_uses_llm](../src/terminator/analysis/metrics/_llm_usage.py)，核对目录、试跑确认和执行行为。
7. 新正文渲染器实现 `renderer(report_data, narratives, section, profile_config) -> str`，在[入口](../src/terminator/render/renderers.py)导出，注册到 [Markdown](../src/terminator/render/markdown.py) 和 [HTML](../src/terminator/render/html_report.py)。DOCX 复用 Markdown。
8. 自定义叙事实现 `NarrativeEngine.render(prompt_path, fields, llm, fallback_path, llm_config)`，返回文本。注册到 `NARRATIVE_ENGINES` 后同步调整 `generate_narratives()`，当前默认选 `default`。指标内的摘要和研判由模块处理。

## 5. 正文画布与实际产物

### 从打开到交付

| 操作 | 核对结果 |
|---|---|
| 打开方案 | [结构预览](../web/src/useEditorStructure.tsx)可复用已核实的结果。没有匹配结果时不扫描明细。示意块不得当作真实数据或写回方案。 |
| 获取真实数据、重新取数 | 保留草稿，不生成文件。预览跳过必须调用模型的指标及其下游。核对 `mock`、`mock_reason` 和 `blocks[].data._error`。 |
| 生成报告 | 先核对保存结果和运行范围。内置故事使用虚构数据，传统 ES 方案在连通性探测失败时可能用示例生成。[须用真实数据的方案](../src/terminator/data/source.py)禁止这种回退。交付前核对任务日志、数据来源、版本与样本量。 |
| [预览成品](../web/src/components/ArtifactPreview.tsx) | 核对方案、任务和 `staleReason`。进程重启会清空内存任务列表，先查历史成品再决定是否重跑。 |

[生成入口](../src/terminator/agent_core.py)先分析再生成叙事。[Markdown 表格小节](../src/terminator/render/table_section.py)写入图表占位，[HTML](../src/terminator/render/html_report.py) 可嵌图，[DOCX](../src/terminator/render/docx_report.py) 按 `render.yaml` 的 `docx` 设置排版。`content_templates` 可配置 `html_footer_note`、`html_total_template`、`count_label`、`region_unit` 及 `chart_defaults`，块级 `chart_options` 优先。

### 表格与台账

- [正文表格](../web/src/tableData.ts)无列定义时按字段首次出现顺序补列，嵌套字段用点号连接。交付时显式列出允许输出的字段。普通表默认 200 行，透视表默认 2000 行另保留汇总。`limit_unbounded: true` 展示全部已返回行，`show_limit_note: false` 隐藏截断说明。图表设 `value_order` 时先合计同名标签再排序取前 N 项。
- `province_column: {metric: province_metric, child: level2, parent: level1, top: 3}` 引用同范围、同分类的 `subcategory_regions`。二级名称重名时两边都按父子分组。切换 TOP3/5 只用已取名单。查无分类或省名显示“—”，范围、排名、计数或上限无法核实须提示。
- [XLSX 台账](../src/terminator/render/xlsx_ledger.py)默认 `rows: items`、`limit: 500`。网页保存时须填 `rows` 和至少一列。即使未配 `ledgers`，正文块也可设 `ledger_only: true`，按当前列、排序和限行写入 `ledger_sheet`。新配置用 `ledger_append: true` 在同名表空一行追加，旧配置不追加重复表。缺少声明的指标结果时报错。

### 列显示

数字格式与继承顺序见[编辑器入口](editor-capabilities.md)。以下设置只影响展示，旧列的 `threshold` 保持原义。

| 列配置示例 | 计算与输出 |
|---|---|
| `data_bar: {mode: fixed, min: -10, max: 20}` | 固定范围须含零，`mode: auto` 用展示行（含小计）。画布与 HTML 共用零线，Word 与 Markdown 保留数值及超界说明。 |
| `cell_mark: {mode: ranges, cuts: [{at: 60, equal: upper}], levels: [{label: 提醒, tone: bad}, {label: 达标, tone: good}]}` | 边界严格递增，每个边界只能归低档或高档。各端保留文字。 |
| `cell_mark: {mode: direction, good: down, tolerance: 0.1}` | `good` 可选 `up/down/none`。按未舍入的值比较，区分真实零、容差内变化和无可比值。 |
| `sparkline: {fields: [jan, feb, mar], scale: column, order: latest_desc}` | 同行按期次取值，不补空期、不逐行查询。共用刻度可比大小，`row` 只看形状。筛选后可按一列末次有效值稳定倒序，空值最后。画布与 HTML 画线，Word 与 Markdown 保留首末值与期次。 |

## 6. 维护与评审

每轮从新增代码和外部 PR 开始，另选一条日常操作跨模块检查。运行外部改动前先审工作流、安装脚本、依赖锁、新增读写和外连。用途不明先核实。

用虚构数据和隔离的数据源。在目标分支与候选分支复现同一操作，区分历史问题和新增回归。PR 记录输入、实际结果、验证范围和剩余风险。规范只留有效约束和可复用的判断标准。已有规则就地更新，易变参数链接到定义处，过程日志留在 PR。清理文件前核实归属和占用，保护运行日志、业务档案、评审草稿和正式交付件。

### 按改动范围验收

按风险选用以下检查。跨模块时用同一次操作核对页面、请求、日志、磁盘和成品，只报告已验证的结果。

**编辑、保存与服务连接**

- 用两个虚构 Profile 验收生产构建。新建小节后保存、重开并核对 `blocks`。验证[排序手柄](../web/src/components/SortableList.tsx)的拖动、键盘操作、取消和焦点。换方案时检查丢弃草稿与迟到响应。
- 详情与结构预览分开加载。提前进入字段页不能误写空表或误报改动。改别名、改名和复制后用正式读取器核对 YAML、JSON 与实际表头。检查同名、大小写、路径与日期占位符，复制失败只回滚本次新建目录。
- 连改两次标题、撤销一步、保存再重开。核对撤销重做与落盘内容。写入失败保留草稿和历史，已保存但预览失败须分开提示，旧回执不得清空新编辑。
- 台账用一张显式限行、一张默认限行的表验证删除和换序。核对隐藏字段归属、重名及失败草稿。完整提交用 `replace: true`，另验旧客户端的部分更新。
- 切换表格与图表时，用带旧类型的真实预览数据保存，再重开并转回原形态。检查磁盘类型、方向、指标和列定义。工具参数用错误类型测试，不能只验证合法字符串。
- 只读最新配置用 `read_profile()`。写回后清理相关缓存。连做「正文、台账、正文」三次读取，检查[预览缓存](../src/terminator/api/preview_cache.py)能否复用，再确认换序后命中、统计口径改变后失效。
- WSL 加载问答服务慢时先查跨盘依赖和符号链接。`PI_SIDECAR_URL` 定位对话服务，`PI_SIDECAR_API` 必须回到本轮发起请求的同一 API 进程。

**导入、备份与恢复**

- 各格式分别核对预检、实际入库行数、字段映射、日期与派生值、聚合结果。让全局索引和方案索引不同，覆盖分页、补查、取样和 `text` 与 `keyword` 分组。用仓库样例检查 `float` 和 `integer`。故障用例独立声明所需列，先确认旧数据存在。
- 修改既有映射前先备份，再用完整源文件重建。覆盖空文件、超时、部分或全部拒写及中途失败，核对旧记录、残留索引和恢复映射。备份不完整不得删原索引，清理失败不触发回滚。
- 下载备份时模拟首批后断页，失败响应不得带附件。成功文件逐条核对 ID 和原文，另验空索引。

**模型、对话与试跑**

- [模型服务](../src/terminator/api/model_service.py)按 DAT 的 `LLM_*` 固定本轮模型与协议。用虚构凭据和本地接收器验证进程、项目与上级配置冲突，以及同名模型换地址。核对实际请求去向，新地址不能收到旧密钥，保存失败不能改变原文件。
- 核对工具白名单、拒绝路径和过期回执。用空用户目录和冲突的 Pi 环境验证配置隔离。日志只留必要标识和状态。勾选试跑摘要后，本轮和工具续轮各带一份。下一轮未勾选、重试或过期时不得从历史重发。
- 预检与创建共用规则。用错误参数类型、歧义引用、空数组和未绑定嵌套块验证，拒绝时指出位置且不留目录。读取当前草稿，区分显式空值与缺失。整批提案冲突时阻止整批应用，保留逐项处理。撤销不能覆盖后续手改。
- 流式回复分别验证仅终态返回、显式空列表、缺失、断流和停止。对照当前气泡、刷新历史和普通接口，检查重入、重试、迟到事件和业务拒绝。
- 试跑确认和执行共用依赖计划。检查共享上游去重、缺失、循环和仅上游用模型的情况。区分可能用模型的指标数与实际请求次数。取消、连点、切块或修改依赖后，旧确认不得生效。试跑不保存配置、不生成报告。
- 已保存和草稿状态都要验证回填。分享试跑须另验权限，临时分组只能选本方案候选。来源、有效索引、账号或指标变化应使旧引用失效，默认索引变化不能误伤专属索引。

**成品与归档**

- 用含竖线的表头、重复父子分组和小计行对照画布与 HTML、Word、Markdown。筛选后核对行数和金额。长表观察行访问次数，宽表检查并排、整页和打印版首尾列。示例报告逐章核对引用，示例、模型跳过提示和错误不能冒充真实结果。
- 从空目录导入无归属报告，核对原时间和筛选结果。认领时独占创建清单，保护已有或损坏的原件。并发导入同名不同内容时，默认只允许一份成功，自动改名须保全两份。暂存目录按请求隔离，检查内部链接和资源目录边界。
- [邮件订阅](interfaces.md#6-本机邮件订阅)用本机接收器验证附件、去重和失败状态。外部收件须另行核实。涉及跨环境服务时核对 Windows 与 WSL 端口和进程归属。

### 新增功能前先确定职责

PR 说明谁持有状态、谁执行读写、哪些模块不应受影响。新增一层须说明它消除的重复、隔离的变化或限制的权限。不按文件长度拆分，不加纯转发层。

- **画布与样式**　`App.tsx` 协调方案、选区和保存。输入、菜单与弹窗状态留在所属组件，组件样式随组件引入。按稳定标识追踪同名块，移动后按当前顺序操作。按[界面规范](../DESIGN.md#二三级界面验收)对照相同数据、视口和交互状态。
- **后端**　`app.py` 组装服务、注册路由。请求模型、校验与处理逻辑按领域归拢，领域模块不反向导入应用入口。普通、流式与重试请求共用授权和数据口径。
- **AI**　[会话](../tools/pi-sidecar/sessions.mjs)管生命周期，[上下文](../tools/pi-sidecar/turn-context.mjs)管本轮可见信息，[工具注册](../tools/pi-sidecar/editor-tools.mjs)按模式授权。只读工具不接收提案发送器。区分工具执行、提案送达、人工接受和保存，写入须经确认。
- **性能**　对照一次操作的请求、整表读取、渲染次数和最终产物，区分开发与生产表现。改标题时观察无关块和目录。只有授权、数据版本和取消范围一致才能合并在途请求，完成后释放。迟到结果不得覆盖新状态。

### 哪些测试值得保留

- 新增测试前，先说清它能抓住哪种具体错误，再查现有用例。相同场景优先补断言或参数，已有覆盖就不再写。不同的权限、失败路径和数据边界要分别验证。
- 优先验证统计口径、旧 Profile 兼容、导入回滚、权限和成品内容。修复回归时，尽量用同一输入确认修复前能复现、修复后结果正确。例如停止对话要确认上游请求断开，刷新后要能看到原来的失败原因。
- 不靠搜索源码锁定变量名、JSX 写法、CSS 像素或提示文案。布局、动效和键盘操作在真实页面验收，涉及取数或保存时核对同一次操作的请求、后端日志和实际结果。
- 只约束写法或完全重复的用例可直接删除，无需逐条补回。保留独有约束，在 PR 简述删留理由。

### 处理非阻塞 CI 的结果

[工作流](../.github/workflows/advisory-ci.yml)定义触发范围、检查项和超时。非阻塞 CI 不增加合并或发版门槛。查看失败步骤和警告，不能只看总状态。历史问题或环境故障单独跟进，不为此反复推送。

- 本次引入的可复现错误应先修复。对同一失败最多修复并复测两次，仍未解决就停止重试，在 PR 记录复现方式、已尝试的办法和剩余风险。确认的密钥泄露或数据破坏风险应暂停合并并通知维护者，日志和评论中不得贴出密钥原文。
- 不为变绿删除有效测试、放宽断言、扩大忽略范围或绕过检查。测试过时时，先复现它要防的错误。已有流程能覆盖的，删除重复的源码断言。确有缺口时，优先在现有流程核对用户能看到的结果。
- 新检查优先覆盖稳定、可重复的行为。真实 ES、外部模型和浏览器验收按改动范围单独执行。维护时回看漏报、误报和耗时，避免长期保留只检查实现写法的规则。

### 每轮维护时核对接入规范

对照主线路由、请求响应模型和实际行为，核对 [Markdown](integration.md) 与 [Word](integration.docx) 的版本、字段、示例和时序图。生成客户端前比对运行时 `/openapi.json` 与仓库定义。对外接入契约有实质变化时，先改 Markdown 和变更记录，再按原版式同步 Word，同一 PR 提交。打开 Word 检查目录、分页和图表。文件名固定，旧版从 Git 查阅。

### 工单与 PR 配图

- README 配图随代码提交到 `.github/assets/`。Issue 和 PR 的设计图、交互样稿统一放在 [issue-assets](https://github.com/DDDFXYqiming/data-analysis-terminator/tree/issue-assets) 的 `design/<编号>-<主题>/`，验收截图放在 `qa/<编号>-<主题>/`。只用可公开的虚构数据。
- 从最新的 `issue-assets` 追加素材，用完整提交号引用文件。遇到并发更新先取回并整合，保留旧路径和提交历史。不要为每批素材另开分支，也不要把素材分支合入主线。

### 每轮维护时清理分支

1. 用 `gh api --paginate` 读取远端分支、开放 PR 的来源和目标、已合并 PR 的来源提交和目标分支。同步远端引用，检查本地工作树。
2. 保留默认分支、受保护分支、开放 PR 两端、`issue-assets` 等资源分支、在用分支和用途不明的改动。
3. 核对来源仓库和主线合并记录。远端分支当前提交须与合并时的来源提交一致。压缩合并会改变主线提交号。对仅关闭的 PR，另查分支末次提交是否随其他 PR 合入。证据不足就保留。
4. 删除远端分支时用 `--force-with-lease=<完整引用>:<已核对的提交>` 限定条件。有新推送就停止并复查。清理本地分支前另查独有提交和工作树占用，最后回读远端分支列表。

## 7. MIT 公理设计矩阵

按[独立性公理](https://web.mit.edu/2.882/www/chapter1/chapter1.htm)，一次运行以已确认的方案和数据版本为边界。行是功能需求（FR），列是同编号的设计参数（DP）。`×` 表示会影响该需求，`△` 表示启用相应能力时才影响。

| FR | 对应 DP | 01 | 02 | 03 | 04 | 05 | 06 | 07 | 08 | 09 | 10 | 11 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 01 管理方案和版本 | Profile 快照 | × | | | | | | | | | | |
| 02 限定可用数据 | 数据源、权限与范围 | × | × | | | | | | | | | |
| 03 声明所需事实 | 指标引用与使用位置 | × | | × | | | | | | | | |
| 04 计算统计结果 | 依赖计划、引擎与业务规则 | × | × | × | × | | | | | | | |
| 05 解读事实 | 叙事规则与模板 | × | | × | × | × | | | | | | |
| 06 排版正文 | 章节、内容块和样式 | × | | × | × | △ | × | | | | | |
| 07 编制台账 | 工作表与列映射 | × | | × | × | | △ | × | | | | |
| 08 核实可复用结果 | 计算指纹与完整性校验 | × | × | × | × | | | | × | | | |
| 09 展示画布 | 当前视图与结果回填 | × | × | × | △ | | × | △ | △ | × | | |
| 10 提供可审阅的 AI 提案 | 本轮上下文与工具权限 | × | △ | △ | △ | | △ | △ | | △ | × | |
| 11 复核并交付 | 成品版本与交付确认 | × | × | × | × | △ | △ | △ | | | | × |

该分解下，主对角线上方没有依赖，属于按序可解耦的下三角设计。表中描述的是功能影响，不规定调用先后。缓存可以先查，命中与重算须得到相同事实。首次导入推断字段、采纳 AI 提案或确认修订都会产生下一版输入，不能在本次计算中途改口径。

### 新增指标或展示能力时

1. **声明一次。** 旧 Profile 仍在小节、章节小结与概览、地区列、报告、叙事和台账中填写引用。[配置层](../src/terminator/config/profile.py)统一解析为 `MetricRequirements`。改变引用属于 DP03，纯排版属于 DP06 或 DP07。预检和执行共享这份声明。渲染器只消费已有结果，配置层和计算层不得导入渲染器来发现指标或决定查询。
2. **分清三种顺序。** [执行计划](../src/terminator/analysis/metrics/_query_plan.py)按首次引用顺序展开 `inputs`，上游先算、共享只算一次。缺失、重名和循环不能用缓存掩盖。只有计算指纹按标识归一化，画布和导出始终按当前方案排序。不要排序度量、分组、筛选序列或工作表来凑缓存命中。
3. **分开核对版本和统计口径。** 完整方案版本用于并发检查、草稿和交付。[可验证结果](../src/terminator/analysis/result_store.py)在内存和磁盘共用计算指纹，覆盖实际引用及上游定义、业务绑定、范围、数据与辅助输入版本、规则、设置和实现。无法验证实现时保守比对完整指标配置，无法验证数据时不得在重开画布时回填。正式生成仍按当次规则重建业务展示，补算必要的模型与下游指标。

用[回归测试](../tests/test_metric_bindings.py)同时验证两个方向。换序、改标题或编辑无关指标后重开，在不重算的情况下检查新顺序和原值。再改一项上游定义、撤销引用或切换数据版本，确认拒绝旧结果。台账须从写回后的文件生成并读回工作表及单元格。
