# 报告引擎开发与维护指南

配置新方案看第 1–2 节，查指标依赖和模块契约看第 3–4 节，核对产物和维护分支看第 5–6 节。命令、环境变量与推送见[运行与配置](interfaces.md)，外部系统接入见[对接规范](integration.md)。

## 1. 配置一份 Profile

[加载器](../src/terminator/config/profile.py)优先用 `--profile` 指定的目录，其次读 `REPORT_PROFILE`，默认用 `profiles/mock_library`。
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

先筛选指标已返回的行，再按表格的 `table_order`（如 `{key: count, direction: desc}`）稳定排序，最后取 `limit` 并格式化。默认沿用数据顺序或已有趋势排序，空值排在最后。普通表默认最多 200 行，透视表默认 2000 行另保留汇总；勾选“不限”使用 `limit_unbounded: true` 展示全部已返回行。截断说明可用 `show_limit_note: false` 关闭；不重算分母、不扩大指标的 `size`，也不改变其他表。示例在三条借阅中只显示文学（66.67%）。普通台账工作表可独立配置同样的条件，不支持与 `nested` 合用。

普通分类计数表可配置 `province_column: {metric: province_metric, child: level2, parent: level1, top: 3}`。来源必须是现有 `subcategory_regions` 指标，并使用相同的查询范围和分类字段；二级名称跨一级重复时，两边均按一级和二级分组。可给省份指标设置 `parent_field`、`province_field`、足够的分类 `size` 与 `province_size`。编辑器选择来源后保存并获取真实数据；TOP3/5 在已取名单里切换，不重新跑计算。查不到分类或无可用省名显示“—”，范围、计数、排名或来源上限无法确认时明确提示；不改变已有表行及独立台账配置。

- `key` 是原始列名，可不显示；先按完整列名匹配，再按点路径读取（如 `top.0.share_pct`）。
- 数值比较用 `gt`、`gte`、`lt`、`lte`（大于、大于等于、小于、小于等于）。阈值与数据同单位：0–100 的 `share_pct` 用 40，0–1 的比值用 0.4。数字字符串可比较；布尔、缺失值、非有限数和带百分号的字符串不当作数值。
- 文本用 `row_filter: {key: key, op: contains, value: "文学"}`，按原文匹配子串，区分大小写，不解释正则。缺列或类型不符的行不入选。无匹配时正文沿用 `empty_text`；条件格式错误会报错，不退回全表。

## 2. 输入与样本范围

- [`--input`](../src/terminator/data/excel_loader.py) 指向单文件时直接读取。目录默认选 `.xlsx` 和 `.xlsm`，跳过 `~$` 临时文件。`excel` 可用 `input_glob` 筛选目录。`sheet_name` 省略时读首张表。
- `field_aliases` 把表头映射到内部名，`required_fields` 写内部名。普通适配器校验首个工作簿。`field_pool` 是默认适配器，使用[字段池](../src/terminator/data/field_pool.py)逐本校验，只导入所选列。
- `field_pool` 从 `required_fields` 读取选中列。可选的 `field_types`、`field_roles` 和 `field_aliases` 必须覆盖所选列。类型包括 `string`、`keyword`、`text`、`number`、`float`、`integer`、`date`、`datetime`、`boolean` 和 `string_list`。字符串分组列可用 `string` 和 `display`，数值计算列可用 `number` 和 `calculate`。
- [导入器](../src/terminator/data/importer.py)优先用 `es_index`，缺省用 `ES_INDEX`。新建索引时 `string` 映射为 ES 的 `keyword`。更改配置不会自动修改既有映射。方案宜使用独立索引，同一文档 ID 重导会覆盖原记录。
- [`_build_context()`](../src/terminator/agent_core.py)按 `date_field` 过滤，默认 `timestamp`。`--start-date` 和 `--end-date` 都含当天。设置 `target_month: "202610"` 后，还须匹配 `month_field`，默认 `data_month`。
- `scope: all` 将本指标的基础查询改为当前索引的 `match_all`。模块可追加过滤。上下游各用自己的范围。
- [`top_hits_by_term`](../src/terminator/analysis/metrics/standard/top_hits_by_term.py) 按 `group_field` 分组，`top_size` 控制每组条数，`source_fields` 限定返回字段。统计总量用 `count_total`。
- [日报排行](../src/terminator/analysis/metrics/standalone/configurable_daily_common.py)按标签选样。超过 `row_llm.max_briefs_per_label` 时等距抽取摘要，超过 `row_llm.max_samples_per_label` 时随机抽取引文候选。

### 派生字段与文档标识

需要对全文列做精确分组时，在 `data.yaml` 用 `keyword_subfields: [weekday_name]` 指定已声明的 `text` 字段，指标引用 `weekday_name.keyword`。普通导入和示例脚本共用建索引规则。既有索引不会自动补齐历史值，先在新索引验证分组和总数，保留原索引。

在 `data.yaml` 中按计算顺序声明 `derived_fields`。`source` 使用表头映射后的字段名。两种适配器都在写入前计算这些列。`identity_fields` 可由多列组成，缺少完整标识时按行内容计算摘要。

```yaml
identity_fields: [loan_id]
derived_fields:
  month_key: {op: date, source: timestamp, format: "%Y-%m"}
  weekday: {op: weekday, source: timestamp, labels: [一, 二, 三, 四, 五, 六, 日]}
  collection: {op: lookup, source: category, values: {文学: 文艺, 历史: 社科}, default: 其他}
```

另可用 `quarter` 取季度，用 `hour_range` 按 `ranges` 中的 `start`、`end`、`label` 分时段（含起点、不含终点），用 `elapsed_hours` 取 `source` 至 `end` 两列的小时差。`threshold` 在数值严格大于 `limit` 时为 1，否则为 0。字段值只在用户自己的方案中定义。

正文表格列可选 `data_bar: {mode: auto}` 或 `data_bar: {mode: fixed, min: -10, max: 20}`。固定范围包含零；自动范围只使用筛选和限行后的展示行（含展示的小计）。此项不改变指标或原始值。画布和 HTML 绘制共用零线，Word 与 Markdown 显示数值和超界说明，不绘制色条。

正文表格列可选 `cell_mark`。区间模式 `{mode: ranges, cuts: [{at: 60, equal: upper}], levels: [{label: 提醒, tone: bad}, {label: 达标, tone: good}]}`；分界严格递增，每个边界只能归低档（`lower`）或高档（`upper`），各档保留文字。箭头模式 `{mode: direction, good: down, tolerance: 0.1}`；`good` 可为 `up`、`down` 或 `none`，原数值与容差比较（不先舍入）。真实零、容差内变化、无可比值分别显示。HTML 可着色，Word 和 Markdown 保留数值、方向及文字。旧列的 `threshold` 行为不变。

正文表格列可选 `sparkline: {fields: [jan, feb, mar], scale: column, order: latest_desc}`。字段按期次顺序取同一行里的原数值，不补空期、不逐行查询。展示行共用刻度（`column`）可比绝对高低，逐行（`row`）只看形状。先应用既有行筛选，再按唯一一列的末次有效值可选倒序，空值在末尾、并列保持原序。画布/HTML 显示曲线与末值，Word/Markdown 保留首末有效值及对应期次。旧阈值、分档/箭头和数据条列仍用原显示，不叠加趋势。

## 3. 指标依赖与结果

ES 的 `sample_records` 未指定排序时按 `_doc` 取样，样本不保证最新或顺序稳定。需要最新记录时请显式配置 `sort: [{created_at: {order: desc}}]`。每次执行最多并行四个无上游依赖的独立普通查询，同组相同查询只取一次。滚动扫描、模型调用和归一化保留原执行顺序。

模块库默认不假定复杂参数能省略。时间嵌套聚合可显式选用字段池里的分类字段和每期数量，关闭细分时省略 `sub_agg`，原有配置不变。旧 ES 模块可在 `PARAM_SCHEMA` 用 `formOmit` 说明省略的后果；`formOmitChangesShape` 还会在卡片和表单上提示变化。省略项不会从表单写入方案，仍由原执行器处理。对需要复杂输入的枚举选项，可用 `formOptions` 限制表单范围，例如条件过滤计数只开放缺失或有值，原有精确匹配和范围配置不受影响。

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

- 月度趋势把维度换为 `[{key: month, field: paid_at, grain: month}]`。支持 `day/week/month/quarter/year`，周一为周首。区间含起点、不含终点。时间按显式偏移解析，无偏移时按方案时区入库。分桶用定义或方案的固定偏移，默认 UTC。运行接口的结束日期仍包含当天。
- 字段来自方案字段池。方案 `row_filters`、统计月份、运行区间与指标条件取交集。支持 `eq/ne/in/gt/gte/lt/lte/is_null/not_null`，不等比较排除空值。空分组单列，零是有效数值。无有效数值时和与均值均为 `null`。`distinct` 只数不同非空值，跨组去重要按目标粒度重算。
- 在 [AnalysisSpec](../src/terminator/analysis/portable/definition.py) 定义通用参数，在 [执行器](../src/terminator/analysis/metrics/execution.py) 的既有依赖顺序中执行。新通用模块可参照 [aggregate](../src/terminator/analysis/metrics/standard/aggregate.py) 实现 `build_analysis(definition)`，返回 `AnalysisSpec`，在 `normalize` 处理标准结果。新运算须在两个引擎实现或明确报不支持。不要在渲染器拼查询。
- 结果的 `items` 可同时绑定表格、图表和台账。`total` 为匹配明细行数，`groups` 为截断前组数，`sampleCounts` 按输出行给出求和、均值的有效样本量。`units/precision` 标明单位与小数位。按原值排序，同值按维度升序、空值最后，再应用 `limit`，最后四舍五入。`complete` 表示是否展示全部组，`approximate` 表示有无近似。截断或近似结果不能充当完整派生输入。
- 本地每个数据集同一时刻只有一个写入者。通过项目 `data/datasets` 中的版本清单发布已校验的独立 DuckDB 文件。追加保留旧行，替换从空表开始，失败继续使用上次有效版本。同一批规范行重复追加会被拒绝。可选 `identity_fields` 是明细行唯一键，重复即报错，不能把订单号当作多商品明细的行键。读者在一次分析中固定版本。版本文件不放入方案目录，不随方案复制。
- 本地可运行通用聚合、重复分组（`duplicate_groups`）、主题事实（`topic_facts`）及明确支持的派生模块，ES 专用查询会报错，真实试跑和生成不回退示例。新增 AI 能力时仍需沿用既有试跑授权及提案确认，不把原始行交给模型。

#### 接入边界

- ZIP 预检按文件名确定基准表和记录顺序。并行解析也要共用整包解压预算、逐表回退并限制排队数量。只在选中全部列且无需额外非空检查时让字段池或 Excel 适配器分批读取预检流。保留字段转换、行标识、替换校验和失败回滚。按标识更新时必须保证后写覆盖前写。
- 增量导入先核对数据版本、旧文件路径与摘要、列映射和写入方式。保留跨表重复行的编号和主键覆盖顺序。整包行数与本次处理行数分开验收。部分成功或转换异常不发布复用记录。
- 画布与正式报告只复用同一范围、数据版本、访问条件和指标定义下的计算结果。预览跳过的模型步骤及其下游按正式流程补算。强制取数绕过缓存。重启、外部同量改写和增量写入都要验证。导入记录与最近一次成功取数只放在本机 `data/computed/`，按业务数据保护。
- 新引擎在 [数据源](../src/terminator/data/source.py) 声明能力，在 [执行入口](../src/terminator/analysis/portable/runtime.py) 绑定数据版本和执行器。接入聚合与明细读取时共用字段类型、可见范围和时间规则。缺少能力时明确拒绝，不让模块、画布或导出自行切换引擎。
- 明细模块声明需要的字段并逐页消费。只有同一次执行中范围相同、无上游依赖且能独立消费的模块才可合读。按原依赖顺序生成结果，取消或读到不完整分页时不发布预览。结构预览可预热进程，不查明细。
- 仅在可验证为相邻追加版本、字段与过滤条件相同且保留了完整分组时复用聚合中间值。先合并原始和与有效样本数，再求均值、排序、截断和舍入。跨批去重、分位数、替换、缓存缺失等情况全量计算。新增优化须在同一输入上逐项对照全量结果，并分别记录导入、扫描和整次取数耗时。

- 列定义与字段校验见 [definition.py](../src/terminator/analysis/portable/definition.py)。将模块注册到 [注册表](../src/terminator/analysis/metrics/_registry.py)，声明 `PARAM_SCHEMA`、`PARAM_KEYS` 和输出形状。引擎只接收 [bind](../src/terminator/analysis/portable/query.py) 校验过的定义。接入前检查两端同样本、空集和错误路径。不要将计数、求和、均值或去重当成可任意互换的数字。
- 统一结果带 `engine`、`dataset`、`version`、`columns`、`labels` 和 `filtered`。本地另含 `datasetId`。ES 的 `version` 为空，执行快照只在本次通用指标运行中有效。数据源与行级约束由方案控制，接口不能用指标参数更改它们。历史 ES 方案仍用原来的 msearch、独立搜索、scroll 和派生顺序。
- [DuckDB](../src/terminator/analysis/portable/duckdb.py) 只读本次固定的数据文件，外部文件和扩展自动加载均关闭。数值最多 26 位整数和 12 位小数，输入日期时间支持到毫秒。每次保存完整本地版本会使用额外磁盘空间。仅在同机、支持文件锁的本地文件系统使用。共享同一数据集的配置只读，更新由首个写入方案发起。备份和迁移需要同时保留方案与数据目录。
- [Elasticsearch](../src/terminator/analysis/portable/elasticsearch.py) 使用单索引的时间点快照（PIT）。先核对映射、匹配总数和字段单值性，再用 composite 遍历维度与度量的组合键。每个非空值桶贡献一次精确去重，求和与均值按桶内记录数加权。文本使用未归一化的 keyword，数值使用 double 或兼容整数，日期使用 date。数值以引擎实际保存的值为准。禁止把估算的 cardinality 或部分分桶当成精确结果。每字段最多 100 万组合键、每指标最多 10 万组，分页预算 120 秒。超限、分片错误、超时或分页不完整均停止返回统计值。
- 扩展度量由两端按维度和所需字段联合分桶，再用 [statistics.py](../src/terminator/analysis/portable/statistics.py) 按频次计算。每条查询最多 100 万个组合桶。先执行方案与指标筛选，再执行度量自身的 `where`。仅检查字段存在性时 ES 可按文档有无索引值统计多值字段。组合去重、分位数、方差和加权统计必须在目标粒度重算，不能累加分组结果。
- [纯派生检查](../src/terminator/analysis/portable/derived.py)验证上游完整性、列和粒度。例如将两份按 `group` 分组、`count` 计行且区间不同的通用指标，传给 `period_decomposition` 的 `inputs.before` 和 `inputs.after`。两期各读一次，派生本身不再取数。`target_attainment`、`direct_standardization` 和 `region_flags` 只支持符合其输入形状的完整结果。接入新的派生时在同一处声明约束，缺少上游或不支持的参数必须报错。

### 原有接口与渲染扩展

1. 新数据源实现 [`DataAdapter`](../src/terminator/data/adapters.py)，在 `ADAPTERS` 注册类。`validate_source(path)` 返回 `ValidationResult`，`load(path)` 返回总行数和可迭代记录。
2. 新指标按 [`MetricModule`](../src/terminator/analysis/metrics/_protocol.py) 编写 `Module` 类，声明 `module` 和 `PARAM_KEYS`。在 [`_discover_modules()`](../src/terminator/analysis/metrics/_registry.py) 中导入文件并加入实例化列表。
3. `build_query(definition, context)` 在 `context["query"]` 上加条件和聚合。普通查询由 `_msearch` 批量提交，各自保留响应。纯派生指标返回 `None`，执行器传入空响应。
4. `__standalone__: true` 或 `size > 0` 且没有 `aggs` 时单独查询。完整明细用 `__scroll__: true`。大批量数据可实现 [`normalize_pages(definition, pages, context)`](../src/terminator/analysis/metrics/standalone/topic_facts.py) 逐页处理。日报和预警的 `fetch_size` 只控制每页条数。取数和归一化共用同一日期截止点，运行结束日计入当天。按原始命中数校验完整性，不能用过滤后的有效行数判断是否翻页。验收时让首页含无效行、预警窗口跨页，对照单页与多页结果，并验证空尾页异常不会产出成功备份或完成进度。
5. `normalize(definition, response, context)` 在上游完成后读取 `metric_inputs`，返回含 `id` 和 `items`、`rows` 或 `total` 等字段的字典。可参照[分布指标](../src/terminator/analysis/metrics/standard/terms_distribution.py)。
6. 调用模型的模块标记 `REQUIRES_LLM = True`。同步检查[指标库与单项试跑](../src/terminator/api/modules.py)的 `_LLM_MODULES`、输出字段和参数表单。可用 `PARAM_SCHEMA` 补充类型。
7. 通用度量从 measure_catalog 读取参数规则。结果契约见 [result_contract.py](../src/terminator/analysis/metrics/result_contract.py)。模块目录和试跑共用 describe。已知输入冲突在依赖排序后、请求构造前检查，动态列保留运行时校验。投影只读上游行，不重查数据源，零行保留声明列。
8. 新正文渲染器实现 `renderer(report_data, narratives, section, profile_config) -> str`。在[入口](../src/terminator/render/renderers.py)导出并加入 [Markdown 小节注册表](../src/terminator/render/markdown.py)。DOCX 复用 Markdown，[HTML 分派](../src/terminator/render/html_report.py)需另外接入。
9. 自定义叙事实现 `NarrativeEngine.render(prompt_path, fields, llm, fallback_path, llm_config)`，返回文本。注册到 `NARRATIVE_ENGINES` 后还需修改 `generate_narratives()` 的调用处，当前固定选择 `default`。指标内的摘要和研判由各模块处理。

## 5. 正文画布与实际产物

- 章节、章内小节和小节内的块都能用[排序手柄](../web/src/components/SortableList.tsx)拖动。键盘操作时聚焦手柄，按空格提起，用上下键移动，再按空格放下或按 Esc 取消。保存后顺序才会写入方案。
- [表格块](../web/src/tableData.ts)未配置列或配置空数组时，按各行字段首次出现的顺序补列，嵌套字段用点号连接。对外交付时显式列出需要的字段，避免新增数据列自动出现在成品中。通用图表指定 `value_order: asc` 或 `desc` 时，先合计同名标签再排序并截取前 N 项。
- [刷新画布](../web/src/useEditorStructure.tsx)会重新取数，保留编辑草稿，不生成文件。`/api/reports/preview` 跳过标有 `REQUIRES_LLM` 的指标及其下游。检查 `mock`、`mock_reason` 和 `blocks[].data._error`。
- 先保存，再点「运行报告」。[网页任务](../src/terminator/api/app.py)在 Elasticsearch（ES）不可达时也能用示例数据生成文件。交付前核对本次任务的 `logs`、索引和样本量。
- [预览成品](../web/src/components/ArtifactPreview.tsx)打开当前 Profile 最近完成的文件。配置变动或文件缺失时检查 `staleReason`。服务重启会清空任务记录。
- [`generate_report()`](../src/terminator/agent_core.py)先分析再生成叙事。[表格小节](../src/terminator/render/table_section.py)在 Markdown 中写入图表占位。[HTML](../src/terminator/render/html_report.py)可嵌入 [matplotlib 图片](../src/terminator/render/chart_docx.py)。[DOCX](../src/terminator/render/docx_report.py)将内存中的 Markdown 转成块，用 `python-docx` 按 `render.yaml` 的 `docx` 设置排版。
- [XLSX 台账](../src/terminator/render/xlsx_ledger.py)用 `openpyxl` 把指标结果写入工作表。`rows` 默认取 `items`，`limit` 默认 500。网页保存每张表时需填 `rows` 和至少一列。未配 `ledgers` 也可在正文表格属性中选“只在 Excel 台账中展示”。该块不进正文，按当前列、排序和展示条数写入 `ledger_sheet`，完整明细请选“不限”。新路由使用 `ledger_only: true`、`ledger_append: true`，已有同名工作表则空一行追加，不改原行和其他工作表；旧配置不追加重复工作表。缺少已声明的指标结果时报错。

在 `render.yaml` 的 `content_templates` 中设置 `html_footer_note`、`html_total_template`、`count_label`、`region_unit`。`chart_defaults: {pie: {unit: 册}}` 统一 Word 和 HTML 饼图的计量单位，单个内容块里的 `chart_options` 优先。

## 6. 维护与评审

每轮检查新增的工作记录、调试日志和临时验收文件。开发过程和单次测试结果留在 PR 中，代码及文档只保留当前行为、约束和可复用的验收条件。清理本地文件前先核对归属和占用，保留运行日志、业务方案、审阅稿和正式产物。

- 运行外部改动前检查工作流、安装脚本、依赖锁定和新增读写。核对生成工具版本、问答服务实际启用的工具及发给模型的字段。遇到用途不明的外连先请作者说明。
- 合并前在目标分支和候选分支复现同一用例，区分原有失败和新增回归。重构对话时要实际验证刷新、换方案、迟到事件和重试。只匹配函数名、源码片段或 HTTP 200 的测试不能作为合并依据。
- 除了审查增量，每轮选一条用户操作跨模块检查。大报告取数后连续改标题，观察缓存读取、目录和无关块的渲染次数。用同一方案对照优化前后，验证选区、撤销重做和保存重开，区分开发模式计时与生产表现。
- 用两个虚构 Profile 验收生产构建。核对同一次操作的页面、请求路径和后端日志，记录示例数据或回退。新增小节后打开、编辑、保存再重开，检查 `blocks`。切换时分别验证取消、丢弃草稿和迟到的响应。
- [保存配置](../src/terminator/api/profiles_io.py)后分别用正式读取器重读 YAML 和 JSON。改名时核对列表、画布和成品标题，覆盖原名确认、大小写重名及 `{report_period}` 前后缀。
- 复制时把来源和目标都限制在 Profile 目录内，保留子目录里的提示词。失败时只回滚本次创建的目录。
- 台账用一张显式设置 `limit`、一张采用默认值的表验证删除首项和换序。检查隐藏字段归属、重名提示和失败后的草稿。完整提交用 `replace: true`，另验旧客户端的部分更新。
- 切换表格与图表时，用带旧类型的真实预览数据保存，再重开并转回原形态。检查磁盘类型、方向、指标和列定义。工具参数用错误类型测试，不能只验证合法字符串。
- 只读最新配置用 `read_profile()`。写回后清理相关缓存。连做「正文、台账、正文」三次读取，检查[预览缓存](../src/terminator/api/preview_cache.py)能否复用，再确认换序后命中、统计口径改变后失效。
- WSL 加载问答服务慢时先查跨盘依赖和符号链接。`PI_SIDECAR_URL` 定位对话服务，`PI_SIDECAR_API` 必须回到本轮发起请求的同一 API 进程。

### 新增功能前先确定职责

评审时从一次用户操作追到最终结果。PR 写清谁持有状态、谁执行读写，以及哪些模块应保持不动。文件长度和修改频率用于定位问题，不设拆文件配额。新增一层时说明它消除了哪项重复、隔离了哪种变化或限制了哪项权限。只有转发参数的层可以省掉。

- **画布**　`App.tsx` 协调方案、选区和保存。输入中的文本、菜单与弹窗留在所属组件。内容块按稳定标识复用，移动后用当前顺序执行操作。修改标题应更新目标块，切换编辑模式只更新依赖该模式的控件、提示和内容。校验拒绝、取消和异常后都要能再次操作。
- **后端**　`app.py` 组装服务和注册路由。按领域归拢请求模型、校验与处理逻辑，领域模块不得反向导入应用入口。同一操作的普通请求、流式请求和重试共用授权与数据口径，单独处理传输差异。修改后核对实际 OpenAPI 和错误响应。
- **AI**　[会话](../tools/pi-sidecar/sessions.mjs)管理生命周期，[上下文](../tools/pi-sidecar/turn-context.mjs)决定本轮可见数据，[工具注册](../tools/pi-sidecar/editor-tools.mjs)按职责传递能力。查询工具不接收提案发送器。新增工具同时核对实际注册、各模式白名单和拒绝路径。正式写入仍由用户确认。
- **样式**　组件专用规则随组件引入。全局保留主题、共享布局和通用交互。先定位已有规则再改，避免依靠加载顺序或不断提高选择器优先级覆盖旧样式。移动样式后对照同一数据、视口和交互状态，包含弹层与键盘焦点。
- **性能**　用同一输入对照请求数、整表读取、无关组件渲染和最终产物。只合并授权、数据版本与取消范围都一致的在途读取，结束即释放。分页只构造命中页的明细。并行前确认没有写入顺序或共享状态依赖，并验证旧请求迟到时不会覆盖新结果。

### 处理非阻塞 CI 的结果

[基础检查](../.github/workflows/advisory-ci.yml)只在向 `main` 提交或更新 PR 时运行，纯文档改动跳过。Linux 并行检查 Python、Web 生产构建与 Pi、PR 密钥，每项最多 3 分钟，新提交替换旧运行。检查仅提供反馈，不要求等待、额外审批或重跑才能合并和发版。请查看各步骤的结果，工作流成功也可能包含警告。

- 涉及后端、启动脚本、Pi 侧车、Python 依赖、方案或本检查本身时，追加 Windows 兼容性检查（最多 5 分钟）。通过 CMD 启动 CLI，在中文空格路径读取含 Excel 与 CSV 的 ZIP，生成、改名、回读并删除 Word 示例。仅改 Web 时跳过 Windows。此项不覆盖真实桌面、ES 和模型服务。
- 先读失败步骤。用同一最小用例对照目标分支和 PR，区分本次回归、历史问题和网络或依赖故障。后两类记录原因，交给维护轮次跟进，不为无关问题改业务代码或反复推送。
- 本次引入的可复现错误应先修复。对同一失败最多修复并复测两次，仍未解决就停止重试，在 PR 记录复现方式、已尝试的办法和剩余风险。确认的密钥泄露或数据破坏风险应暂停合并并通知维护者，日志和评论中不得贴出密钥原文。
- 不为变绿删除有效测试、放宽断言、扩大忽略范围或绕过检查。测试过时时，先复现它要防的错误。已有流程能覆盖的，删除重复的源码断言。确有缺口时，优先在现有流程核对用户能看到的结果。
- 新检查优先覆盖稳定、可重复的行为。真实 ES、外部模型和浏览器验收按改动范围单独执行。维护时回看漏报、误报和耗时，避免长期保留只检查实现写法的规则。

### 每轮维护时核对接入规范

以 [integration.md](integration.md) 为唯一内容源，[integration.docx](integration.docx) 为同版交付件。每轮对照主线的路由、请求响应模型和实际行为，检查两版的版本、字段、示例和时序图。接口有实质变化时，先更新 Markdown 和变更记录，再按原版式同步 Word，在同一 PR 提交。打开 Word 检查目录、分页和图表。文件名固定，历史版本从 Git 查阅。

### AI 草稿的合并条件

- 预检和创建共用校验规则。分别传入数组形式的 `inputs`、两端带空格的上游 ID、无效的小节引用和未绑定的嵌套块。预检应指出错误位置，创建失败不得留下目录。成功后用正式读取器核对依赖顺序、别名和渲染结果。
- 在高级编辑框中将指标设为 `null`、章节设为 `[null]`。两段 JSON 均可解析，但结构不符。分别只修正其中一项，确认另一项仍阻止提交。工具被业务规则拒绝时，步骤应显示失败。
- 对话读取当前草稿，显式空数组也代表有效状态。打开和保存回读用 `structure=true`。按块识别 `sample`，示意数据和标记不得写入配置。
- 用真实模型一次提议新增两章，检查顺序、唯一标识、整批接受和撤销。同字段冲突应阻止整批应用，保留逐项处理能力。接受后手动改名再撤销，不能覆盖手改。切换方案后忽略迟到的提案。
- 用虚构数据检查发给模型的完整消息。勾选试跑摘要后，本轮及工具返回后的请求应各带一份。下一轮不勾选、重试或引用过期时，旧摘要不得随历史重发。若临时上下文写入会话历史，先修复再合并。
- 核对实际工具清单、会话重入、断流和过期回执。分别验证工具执行、提案送达、人工接受和保存。保存前不得发送配置 PUT。只记录必要的工具名和状态，不保留模型原文或业务明细。
- 流式回复要单独验证只在结束事件中返回的结果。对照当前气泡、刷新后的历史和普通对话接口，区分终态列表为空、字段缺失、网络中断和用户主动停止。

### 保存、重建与回执的合并条件

- 模型连接以 DAT 的 `LLM_*` 设置为准。[模型服务](../src/terminator/api/model_service.py)在单轮请求期间授权固定的协议与模型，调用端复用报告客户端的地址和鉴权。对话服务使用独立内存配置，协议版本为 3。验收时用空用户目录和冲突的 Pi 环境分别执行，核对测试、下一轮工具调用和报告成品。改地址但保留模型名时也要验证新密钥生效。
- 保存服务地址时，用虚构凭据覆盖进程环境、上级目录和项目配置三种来源。分别验证地址和密钥被覆盖的情况，并用本地接收器核对重载后的实际去向。若旧凭据可能发往新地址，或保存失败改动了原文件，先修复再合并。
- 方案详情和结构预览分别返回。提前打开数据结构时，不能保存空表或误报未保存。用不同的表头和字段名建档，改别名后保存、重开、读 Excel，检查磁盘映射方向为来源表头到内部字段名。
- 改两次标题，撤销一步后保存，再尝试撤销、重做和重开。核对页面、实际 PUT 和磁盘标题。写入失败保留草稿和历史，写入成功但预览失败须提示已保存。迟到回执不得清空新编辑。
- 用独立的虚构索引验证日期列、派生值、字段映射和聚合计数，排除模拟回退。修改既有映射前先备份，再用完整源文件重建。
- 重建、备份和恢复分别检查超时、失败项、条数和字段映射。备份不完整不得删除原索引。验收空文件、部分拒写、全部拒写和中途失败，确认旧记录完整。清理失败不触发回滚。
- 下载备份要在首批记录已读取后中断分页。失败响应不得带附件。正常下载的文件须逐条核对 ID 和原文，另验空索引。仅凭下载开始或首批条数不能确认备份完整。
- 生成客户端前逐项比对运行中 `/openapi.json` 与仓库定义的方法、路径和字段。

### 导入与归档的合并条件

- 故障测试独立声明所需列，确认旧数据已写入再触发失败，核对行数和残留索引。另用仓库样例核对字段池、度量和模板，覆盖 `float` 与 `integer`。根据注册表定位模块实现，文件名不同不得跳过整组检查。
- 按文件格式分别验证表头预检、成功行数和实际入库结果。仅检查扩展名或 HTTP 状态码无法确认导入成功。
- 从空目录导入第一份无归属的报告，核对文件、原目录时间和筛选结果，再确认归属并刷新。认领时独占创建清单，保护已有或损坏的原件。资源目录不得认作方案。
- 并发导入两份同名、内容不同的报告。默认只允许一份成功，自动改名要保留两份完整内容。暂存目录须按请求隔离，检查格式目录及内部链接的来源边界。

### 指标试跑与交付的合并条件

- 表格用含竖线的表头和明细、重复父子分组、小计行逐列核对画布与生成的 HTML、Word、Markdown。筛选后重新核对行数和金额。用连续合并的长表观察行访问次数，宽表同时检查整页和并排容器，打开实际打印版确认首尾列可见。
- 分别从已保存和有草稿的状态建块、换指标、试跑。验证真实回填和失败回退。数据源不可达时，逐章对照示例报告与方案声明的指标，不能让异常处理把缺失的章节悄悄归入共享指标。示例、模型跳过提示和派生说明不得回填为真实数据，也不得改变保存状态。
- 试跑可预览不等于可以分享。未保存的分组字段须属于当前方案的分组候选。更换实际数据源、索引、账号或指标配置后，旧引用必须失效。用方案专属索引验证全局默认值变化不会误伤。
- 确认和执行共用依赖计划。用仅上游调用模型的指标核对共享依赖去重、循环和缺失拦截。区分可能调用模型的指标数和实际请求次数。
- 分别验证取消、确认、连点、切换内容块及弹窗打开后修改上游。旧确认不得继续执行。核对后端调用、用量和回填。试跑不得启动报告或保存配置。
- 让全局默认索引与方案索引不同，覆盖分页、补查和模型取样。分别验证全文读取、`text` 父字段分组及 `keyword` 子字段分组。仅沿实际引用和 `inputs` 追踪依赖。
- 邮件订阅用本机接收器验证附件、去重和失败状态，不能据此声称外部邮箱已收到。服务说明并入[运行指南](interfaces.md)。
- 收尾分别检查 Windows 和 WSL 的监听端口与进程归属。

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
