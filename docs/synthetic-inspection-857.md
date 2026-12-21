# 可复现合成设备巡检：工作簿与正文共用方案

这不是固定行业模板。下面的字段、复合键、文件名和规则都在 Profile 中配置；数据、回执和预期都是仓库内独立可再生的虚构案例。无需外部系统、凭据或模型。

## 生成、导入和阅读

从项目根目录（Linux/WSL，使用项目已有的 Python 和依赖）：

```sh
python profiles/synthetic_inspection/seed.py /tmp/dat-inspection-demo
python -m pytest tests/test_synthetic_inspection_857.py tests/test_synthetic_inspection_858.py
```

输出目录须尚不存在。自动回归先导入 6 行、保存与试跑；追加 4 行、重开后才生成唯一完整巡检任务。要保留测试下载件，可指定一个专用于测试的新 `--basetemp` 目录，四件在其巡检用例的 `delivered/appended` 下。`synthetic_inspection.zip` 只含四个配置文件。两份 CSV 及 `expected.json` 在 ZIP 外；不能将结果或资料 ID 当作可迁移配置。默认使用同一组 `data.yaml`、`metrics.yaml`、`workbook.yaml` 和正文片段。`--workbook-only` 用于独立工作簿回归，仍生成同次正文表作交叉核对，但**不能**当作完整文档布局验收。

1. 在「我的报告 → 新建报告 → 导入已有方案」选 ZIP，点击「预检方案」，核对数据源为本地数据集后确认并打开。此时没有巡检明细。在「数据来源 → 导入数据」导入 `initial.csv`，查看本地 v1/6 行，保留方案保存的自然全量范围。若需授权明细，先按下节登记严格许可再正式生成；从同一任务下载 DOCX、XLSX 及同批 HTML、Markdown。
2. 用相同入口按默认追加方式导入 `append.csv`，核对 4 行追加、合计 10 行。不要选择整表替换。切回默认全量范围，勿只选最新自然月。
3. 「编辑模板 → 台账」里把「分组数据」改为「新巡检分组」，把「温度合计」移到首列；把「设备巡检宽表」改为「新巡检宽表」。确认保存台账并刷新重开。生成第二次正式报告。业务目录应跳到改名后的实际表头 A3，不列隐藏中间页；技术目录继续存在。
4. 另存第二次 XLSX 的两份副本，用真实表格软件分别重算、保存；只修改其中一份。取消隐藏写入页，找到 `2026-01 / EAST / Pump` 这一行，只改温度合计 `4 → 5`，别改勾稽页。独立核对保存的结果缓存：三条规则原本分别是 `(10,10,0)`、`(4,4,0)`、`(0,0,0)`（控制、实际、差额），修改后只有第二条变成 `(4,5,+1)`。已用 Linux Gnumeric 1.12.57 的 `ssconvert --recalc --export-type=Gnumeric_Excel:xlsx` 实际重算并独立读取保存值；没有用公式字符串冒充数值验收，也没有宣称测试了桌面 Excel。


### 明细必须由服务器明确授权

ZIP 只定义指标和可交付列，绝不带许可、缓存或数据集 ID。部署管理员可在隔离示例服务的 `data/table_access.json` 为**实际导入后的方案名**与 `inspection_authorized_details` 指标登记许可。将 `dataset` 填为新方案实际绑定的数据集 ID（可在数据位置或方案详情查询），登记字段仅 `inspection_id, site, device_type, period, reading_c`（按 `{"字段":"显示名"}`），加 `"date_field":"inspection_day", "month_field":"period", "timezone":"+08:00"`。本例无需保存目标月份或行级过滤。不要覆盖其他方案的许可，也不授权任意范围。

普通试跑即使已授权也不公开原值。正式生成只使用已保存范围，不能手输 start/end 覆盖（即便日期相同也不在授权内）。初期只有一月的 6 行，默认追加后同范围为 10 行。「已授权原始读数」按 4 数据行分页，从 2 页到 3 页；I007 两条读数 6 和 2 都保留，真实零和缺读数分别写零与空。另页「明细权限和范围」列完整状态、匹配行和实际写入行；无权限或范围受限并非真零。以五列多重集对照输入，再读独立汇总核验 6→10、有效读数 5→9、合计 13→25，不拿预览当正式明细。

### 可选：同方案资料版本

按上述导入第一期明细后，打开「数据来源 → 同方案辅助资料」，新增「反馈与回执」，选择 `feedback-v1.csv`，映射 `period/region/ref/state/feedback`；因为这些文件是此例的完整回执底表，勾选完整范围和脱敏确认，预览再保存。追加第二期时将 `feedback-v2.csv` 明确发布为**同一来源**的新版本，而不是新增另一来源。

在本方案绑定两个「同方案辅助资料」指标（回执模式）：一项固定 v1，另一项不填版本、在运行时冻结当前版。台账选择 `receipt_rows`，列依次是 `period,region,feedback_count,receipts,pending,source_version`。固定版始终为“一月 EAST，0 条反馈、1 条明确记录、0 待回复、v1”；当前版追加后为“一月 EAST：1、1、0、v2；二月 WEST：1、1、1、v2”。一月 WEST 无回执，并非 0；试图从另一份方案读取该来源必须失败，不得写成 0。ZIP 不携带任何资料 ID；新环境显式绑定。自动测试经正式预览/发布、保存指标与台账再生成；未将未授权资料绑定成默认值。

### 可选：版本字典、人工复核与双阈值

用相同的资料入口另建「两级分类」来源，先发布 `classification-v1.csv`，第二期将 `classification-v2.csv` 发布为同一来源的新版本。以 `period/parent/child` 对齐 `inspection_volume.items` 的 `period/site/device_type`，只选 `record_count`。一月 EAST/Pump 的名称换版而事实仍为 2，WEST/Pump 的独立名称和事实不变。「WEST/Meter」有字典但无事实，值留空；「WEST/Fan」有事实 1，但未维护字典。

另用 `review-v1.csv` 建「人工复核」，按 `period/kind/ref` 对齐专用 `inspection_review_facts.items` 的 `period/site/device_type` 和 `review_count`。第一期正式结果给出本次核对依据 `fact_basis`，真实观测 WEST/Pump 有 2 条。在同一资料中按这个依据做一次人工锁定；只改专用复核指标为“只计状态 complete”，不改原宽表。第二期成品中旧人工说明不被改写，当前量改为 1，出现「已锁定内容待重新核对」。不调用模型，不替人确认新结论。

「组合异常状态」独立绑定两份仅账期不同的同粒度聚合，并同时要求绝对变化至少 1 条、绝对环比至少 50%。WEST/Pump 从 2→1 刚好达到两项条件；EAST/Pump 不达标；WEST/Fan 缺二月不参与判定。页只显示最多 20 项可见状态，不冒称全部都可比。不要把同时发生的外部回执写成原因。

### 第二种结构：图书馆借阅

```sh
python profiles/synthetic_inspection/seed.py /tmp/dat-library-demo --library
```

导入 `synthetic_library.zip`，初始 3 条借阅，追加 1 条。这里行键是 `loan` 而不是馆藏码 `accession`，表以分馆和媒介分组，归还与巡检质量无关。改名「借阅量」为「借阅复核」，重开后正式 Word 与 XLSX 同次生成都应得到 `Harbor/Book 2借1还、Harbor/CD 1借1还、Hill/CD 1借0还`。这是对可复用链的一次小验收，不是另一份复杂工作簿。

## 交接表：已绑定的公开行集和独立预期

|目标|输入、上游及主要选项|成品位置和独立预期|
|---|---|---|
|复合键、多来源、分母|两项 `aggregate.items` 同粒度 `period/site/device_type`，经 `inspection_wide.rows` 三键连接；`inspection_hit_rate.rows` 用明确标记做分母|宽表 E/G 都叫“样本”，E 是有效温度读数，G 是明示标记数。EAST/Fan 一月 E=1、G=0、温度 3℃，命中率空；WEST/Fan 一月命中率是真 0。全期有效读数/总和/均值 5/13/2.6 → 9/25/约2.78，不平均组均值|
|业务期与事件时点|筛选用 `inspection_day`，分组用 `period`；`inspection_quality.quality_detail_rows / quality_summary_rows` 按起止实际时刻、完成状态，时区 +08，严格超过 24 小时|全量 6→10、完成 5→8、有效时长 4→6、超时 1→2；同一时刻和倒挂各 1、无效 1、缺失 0→1；有效评分 5→8、低分（≤2，含真实 0）2→4。一月 EAST/Fan 的逆序时点跨自然月，不能把业务行自动移到二月|
|层级、月列与全量分母|`inspection_assets.items` 使用站点内设备码；`inspection_adjacent.adjacent_month_rows`、`inspection_pivot.rows`、`inspection_concentration.detail_rows/rows`|EAST/WEST 都有 `007`，EAST 可改显示名。二月 WEST/Fan 无事实、显示「仅上期」并留空；WEST/Pump 的实测温度 0；EAST/Pump 有真实环比 0，WEST/Pump 为 -50%。透视总行 6、4、10；EAST/Pump 同类型份额 4/7、同站点份额 4/6，不能互换。泵类 HHI=25/49|
|组合异常候选|`inspection_january_anomaly.items / inspection_february_anomaly.items` → `inspection_anomaly.rows`|页「组合异常状态」C–G 列：WEST/Pump 2、1、-1、-50、`fall`；零变化 `below_threshold`；缺期 `not_evaluated`|
|脱敏重叠证据|`inspection_note_review.text_review_summary_rows/text_review_word_rows`，按业务期/站点/类型选择公开标签，原文只用于计算|有效文本 5→8，整句命中 1→2，任一词位命中记录 3→5；一月 WEST/Pump 词位 1 命中 1 条、出现 2 次，词位 2 命中 1 条、出现 1 次，不把它们相加为工单。二月 EAST/Fan 全无原文，只给空次数。不输出原文或词表|
|来源版本与拒绝|回执 `auxiliary_evidence.receipt_rows`，分类/人工 `auxiliary_evidence.rows` 由实际用户选定版本和独立统计键，第二行业未授权负例|一月 EAST 明确零、WEST 无记录，固定 v1 不随 v2 改；同名跨站版本分开，字典缺值与事实缺值分别保留。人工锁定依赖真实 `fact_basis`，修改事实规则后维持原意见但提示重审|
|精确计数|`inspection_exact_intake.intake_summary_rows/intake_month_rows`，`inspection_id` 和 `row_id` 含义不同，使用 #853 已发布接口|反查生成 CSV：初期 6 条/6 号/0 余量/0 缺号；追加后 10 条/9 号/1 余量/0 缺号；二月两个原始事件都用 I007，而原始事件数不减少。逐期为 6/3 个不同号。在此小样例不复验百万规模，不把候选当精确组|
|授权原始行|`inspection_authorized_details.detail_rows / detail_scope_rows` 与独立 `inspection_all_readings.items`|每页 4 行；I007 保留二月两条不同读数，原值、真零、空值与范围状态分列；不会进正文或模型|
|相似预算和展示|`inspection_similar_whole / inspection_similar_monthly` 绑定 `similar_dimension_rows`；`similar_review_summary` 单列覆盖与样例预算|初始 EAST/Pump 有 1 组；追加后全期 EAST/Pump 和 WEST/Pump 各 1 组，逐期 WEST/Pump 没有候选。样例预算 1 不截掉两对统计；匿名分区不是跨期键，真零最高分空|
|精确跨期与逐期|`inspection_exact_whole / inspection_exact_monthly` 诊断汇总、脱敏样例及逐期分层|追加后 10 观察／8 纳入／2 空文本排除。全期 2 组／4 涉及／2 留一余量，逐期为 0；最多展示一组，不泄露原文或业务号|
|动作覆盖不是实际减少|`inspection_actions.rows / summaryRows`，两条布尔标志分别来自合成明确 yes 和完成状态；资产键 `site+device_code`，`period` 是单期键|追加后标记/完成分别覆盖 3、8，交叠 2，联合 9；完成动作逐期资产留一为 1，按 50% 假设得到 0.5，实测减少无回执留空。与原文精确或相似候选不用同一个余量口径|
|目录、独立控制、条件和续页|`full_checks` 以稳定表 ID `source_readings/period_counts` 引用真正写入区域；独立 `count_total.total`、固定手核 4、两个真实写入区相减|目录跳到 A3，隐藏分组页 2→4（每页 2 个数据行，最后一页不足），无重复表头入公式。改页名和列位置后比较公式真实区域，副本改格的重算结果见上|

### 集成边界

- 常规回归使用真实小样例，无 ES、生产数据或模型。#852 原始行超过查询窗、#853 百万键、#854 预算受限分区、#855 跨页乱序仍用各子单的独立公开基准，不在每次生成中跑压力负载。
- 此例不包含版本基数/历史资料、词表与分层抽样联动，也不把按期说明认定为因果。小样例不等同于所有跨模块配置。
- 成品回读是实际文件校验；配置预检、浏览器操作、真实桌面重算与 Word 物理分页有各自边界。

### 时长分箱的独立勾稽（8 条 → 9 条）

```sh
python profiles/synthetic_inspection/duration_reconciliation.py /tmp/dat-inspection-duration
python -m pytest tests/test_duration_reconciliation_857.py
```

这个窄案例复用巡检公共字段和方案打包脚本，不会改变默认 6→10 示例的值。两个用例所需的台账和指标也能由 `duration_reconciliation.extend(parts)` 加到同一共享方案；后者默认使用原方案的 `complete` 状态，而 8→9 案例用 UTC 和 `done`。导入案例 ZIP，再导入 `initial.csv`，走日常「生成报告」。两个台账都使用本次方案授权范围，都只对整数计数求和；控制量是独立 `count_total.total`。

|运行|站点 A / B（有效数）|五档：0、(0,2]、(2,6]、>6、无效|两个应有／实际／差额|
|---|---|---|---|
|首跑|4(3) / 4(2)|1、1、2、1、3|各 8 / 8 / 0|
|只改一份 XLSX 副本中的 (2,6] 计数 2→3|4(3) / 4(2)|1、1、3、1、3|站点 8 / 8 / 0；分箱 8 / 9 / +1|
|追加 `append.csv`|4(3) / 5(3)|1、2、2、1、3|各 9 / 9 / 0|
|新增切点 7|4(3) / 5(3)|1、2、2、**0**、1、3|各 9 / 9 / 0|

首次「数字勾稽」B2:D3；两个 C 列分别引用「站点时长质量」B2:B3 和「记录时长分箱」B2:B6，两个 D 列是差额公式。将分箱页改名为「重新命名的分箱」、加一行说明且每页容纳两行；复跑 C3 应改为主表、续2、续3 的 B3:B4、B3:B4 和 B3:B3，D3 仍仅依赖本行 B/C，后台应复用已验统计并重新写公式。副本中的改格迁到续2 B3；用 Excel 或 LibreOffice Calc 重算该副本及未改副本，保存重开读值，原始下载件不改。

只有真实读取器穷尽分页、同一授权范围精确输入数与全档计数逐一回和才签分箱覆盖。只导出前两行、筛掉无效档、上游未知／部分／拒绝或样本时，分箱 C/D 留空并附原因；工作表的合法续页本身不会截断。缺少数值也不当作零；无独立总数不出差额。已证实的空范围才可给 0 / 0 / 0，分母为零的比例仍为空。用 `--basetemp` 可保留自动回归下载件和后端日志，独立用真实电子表格引擎核对缓存值。

已在 Linux 用 Gnumeric 1.12.57 实际执行 `ssconvert --recalc --export-type=Gnumeric_Excel:xlsx 输入副本.xlsx 重算件.xlsx`，不是 Excel 或 Calc。首次、普通改名并分页、两种改格副本、追加、改切点、真空及两种截取共九份；重算另存后重新读取的值与上表一致，两个截取案例则仅分箱实际与差额留空。保存后的 C/D 引用与原公式落点等价（Gnumeric 将单格范围 `B3:B3` 规约为 `B3`）；所有正式下载件的 SHA-256 在改副本前后相同。以上不是 Excel/Calc 的兼容性声明。
