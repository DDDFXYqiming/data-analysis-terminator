# 双引擎能力收口：本地分析与 Elasticsearch 对账

口径基线：[v1.6.238](https://github.com/DDDFXYqiming/data-analysis-terminator/releases/tag/v1.6.238)（[bd78a597](https://github.com/DDDFXYqiming/data-analysis-terminator/commit/bd78a597b9943e0a31babc8d03d97dd4703d437c)）。对应 [#665](https://github.com/DDDFXYqiming/data-analysis-terminator/issues/665)。

93 个模块中，DuckDB **26 项可直接用、13 项有条件、10 项需绑定、44 项不可用**。原 60 项本地拒绝项中已有 16 项在验证边界内开放：11 个旧适配、2 个固定快照读取、3 个绑定同范围可信主题事实的派生能力。余 44 项分为 15 个替代候选、13 个当前保留引擎／模型专属、16 个缺算法或业务证据。这不是 44 项新的开发承诺。

- 前端、Pi、试算、正式生成、迁移预检共用注册表及执行约束。能执行不等于能迁移；预检通过后仍要在同数据、同范围核对真实成品，不会静默更改既有 ES 来源。
- 无本地执行路径时默认不开放本地。收口测试在现有 Python 检查中要求新增模块声明可识别的本地路径，或明确 ES 专属；两边冲突会报错。历史原生路径没有因此改变，也没有新增分支保护。
- 可信事实不等于模型已运行或原文已获授权分享。原有 33 个模块也不都具备双端等价。

## 原 60 个 ID 的发布态和去向

| 原模块 ID | v1.6.238 去向 | 转换边界或替代损失 |
|---|---|---|
| action_plan | 算法／业务待证 | 待适配纯消费：按 rows 配置辨识实际绑定，有任何来源不可用都不能合成已核计划 |
| anomaly_province | 算法／业务待证 | 待适配：分地区底数、异常量与阈值，不能只迁异常量 |
| category_anomaly_series | 算法／业务待证 | 待适配纯消费：先证 board 的生成范围与坐标完整，否则不能外推零 |
| category_concentration | 算法／业务待证 | 待复用两级精确聚合：专项对照 HHI/CR/LQ、完整分母、TopN 截断和缺地区 |
| chapter_summary | 当前保留专属 | 原模型/术语路径保留；模型和核查未执行不能呈现为完成 |
| checklist | 当前保留专属 | 原生标签取数后生成模型核对清单；不把计数当完成、不跳模型冒充实证 |
| classification_matrix | 已发布·条件 [#716](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/716) | 纯计数；三个独立分母，固定域的真零与缺分类区分；一致性/明细/截断不转换 |
| classified_distribution | 替代候选，待证明 | 待复用计数过滤与分类选择；对照指定分类、其他和缺失 |
| cohort_retention | 替代候选，待证明 | 待验逐对象跨期明细，只有每期汇总不能替代 |
| configurable_daily_overall | 替代候选，待证明 | 待复用配置化日聚合；逐参数保留日期与底数 |
| configurable_ranked_group | 替代候选，待证明 | 待复用 aggregate/within_group_rank；并列、原分母及输出行截断须分别验 |
| count_total | 已发布·条件 [#689](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/689) | 按授权范围计所有记录，不因业务号重复吞行 |
| daily_anomaly_warning | 算法／业务待证 | 待复用偏差检测事实；零分母、连续窗口及阈值用例 |
| daily_top_problems | 替代候选，待证明 | 待复用 topic_facts/时期筛选；支持同范围才做榜单，不截断后算整体 |
| daily_two_chapter_summary | 当前保留专属 | 保留模型阶段与两章事实依赖；模型不可用不显示已总结 |
| date_histogram | 已发布·条件 [#693](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/693) | UTC 日、周、月、季、年及内部零桶；其他时区/额外映射单独核对 |
| date_histogram_nested | 已发布·条件 [#707](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/707) | 纯日期 UTC 月＋一层完整关键词；不是 ES nested。缺分类仍进月计数；超限拒绝 |
| date_range | 已发布·条件 [#700](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/700) | 固定快照、授权及纯日期；ES 默认 UTC 毫秒值和显示已对齐；不转换时间戳/自定义映射 |
| duration_percentiles | 算法／业务待证 | 候选通用精确分位；与 ES pctl 算法的差异须声明排序、样本量、容差和翻转影响 |
| emotion_dist | 替代候选，待证明 | 待用已分类原字段分布；缺标签与真实负面不能混作同类 |
| entity_scale | 算法／业务待证 | 候选精确对象去重；核业务键/跨分组联合键及现有 ES 近似语义 |
| filter_count | 已发布·条件 [#689](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/689) | 声明单值有值／缺失／匹配／范围；额外原生 DSL 不转换 |
| filtered_share | 已发布·条件 [#693](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/693) | 命中与授权全量两份分母各自完整，排除/截断不混分母 |
| filters | 已发布·条件 [#697](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/697) | 单值明确的关键词/布尔/整数/纯日期；重叠分组共享全量；浮点只支持缺失/有值 |
| group_quality | 替代候选，待证明 | 待用通用计数/质量；对照重复、缺失和交叉分组后的分母 |
| group_share | 替代候选，待证明 | 两层计数是候选，原有按组带原文实例与取样顺序未验证，不能删示例 |
| history_compare | 当前保留专属 | 保留原生短语/通配符语义，不把本地 substring 当同一命中 |
| issue_summary | 算法／业务待证 | 依赖完整 grounded facts 与同源 assessment；尚未开本地，不能拿人工空白冒充模型意见 |
| low_volume_catalog | 算法／业务待证 | 有额外真实 ES 查询，不是纯结果后处理；须先移植完整底数或明确另走可比榜单 |
| monthly_comparison | 已发布·条件 [#693](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/693) | UTC、无月内子分组；期界、空月不偷偷改口径 |
| multi_level_anomaly | 算法／业务待证 | 待复用完整多维聚合；不把缺失子组当零或无异常 |
| multidimensional_breakdown | 替代候选，待证明 | 候选聚合或透视；证明交叉维度、独立分母与小计口径 |
| nested_terms | 当前保留专属 | 保留对同一个嵌套子文档的匹配；真实标量才改用普通分组 |
| nested_top_hits | 当前保留专属 | 保留嵌套明细的文档身份及显式排序；不能将父表中任意一行作为替代 |
| ordered_funnel | 替代候选，待证明 | 待用有序事件明细；需要同对象、稳定时间与并列处理，不用阶段计数代替 |
| pairwise_correlation | 算法／业务待证 | 候选同一批成对完整数值；Pearson 不是 Spearman，明确原 query 且量化误差 |
| period_quality | 替代候选，待证明 | 待用同一期的授权行质量；没跑的期不显示为达标 |
| period_summary | 算法／业务待证 | 待保留历史期间与模型叙事界限；对照原口径取得真事实 |
| region_catalog | 算法／业务待证 | 待用真实地区分类与别名表；不自动猜跨地区合并 |
| region_month | 替代候选，待证明 | 候选时间×地区同范围计数，不把显式跨月固定窗口改成本期 |
| root_causes | 当前保留专属 | 保留真实样本与模型归因链；缺模型时不能用规则文本冒充 |
| sample_records | 已发布·条件 [#700](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/700) | 显式展示字段、业务末键经当前授权全集证实非空唯一，再排序截断；不兜底 _doc |
| sliding_window_warning | 算法／业务待证 | 待接连续周期；闰日、部分窗口、空桶和阈值须验 |
| stats_range | 当前保留专属 | 实证阈值翻转：ES 10026.385400000001、通用 DuckDB 10026.3854；阈值取前者时达标相反。保留原生，通用 aggregate 只做人工对账 |
| subcategory_objects | 算法／业务待证 | 待消费已验证 l2 与 facts，检查粒度和关联键，不能把未绑定当空结果 |
| subcategory_regions | 算法／业务待证 | 依赖真实范围证明、地区默认过滤和合计；不由可视筛选近似造数 |
| subcategory_series | 替代候选，待证明 | 待复用跨月事实；同比/环比基期缺失与原有排序须对齐 |
| subcategory_topics | 已发布·需绑定 [#693](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/693) | 完整同范围 topic_facts 的次级主题；原推断/治理输入不能降低成只计数 |
| suggestions | 当前保留专属 | 保留归因源与人审状态；模型失败时不冒充建议已生成 |
| summary_overall_analysis | 当前保留专属 | 含额外 ES 检索，需明确独立取数路径后才能考虑本地 |
| terminology_check | 当前保留专属 | 原生文本术语检索/核查；未命中、未核和失败三个状态须区别 |
| terms_distribution | 已发布·条件 [#689](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/689) | 单值文本或整数；缺分组仍进全量，排序/显示截断不改变分母 |
| terms_nested | 已发布·条件 [#712](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/712) | 两层完整标量关键词/整数，缺父只在全量，缺子只在父；超限/原生 nested 和 DSL 不转换 |
| time_slot_distribution | 替代候选，待证明 | 待支持业务时区下小时；不将 UTC 小时移作本地小时 |
| top_hits_by_term | 替代候选，待证明 | 待用明确分组内排序及稳定主键的明细选择；保留原生查询特性 |
| top_topics | 当前保留专属 | 依赖同源 assessment 与组成明细，不能暗降成仅计数；原模型内容尚未开放 |
| topic_assessment | 当前保留专属 | 需原示例分享与既有模型授权；未查清前仅保留 ES，不能静默扩大本地原文发送 |
| topic_coverage | 已发布·需绑定 [#693](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/693) | 完整同范围 topic_facts，区分实际命中与 TOP N，不调用模型/不另发原文 |
| topic_hotspots | 已发布·需绑定 [#693](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/693) | 完整同范围 topic_facts；不省略已有模型含义或治理输入换取可跑 |
| trend_stats | 已发布·条件 [#707](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/707) | 纯日期 UTC 不分组计数；无当期不回退；不接均值、分组/父级/地区趋势 |

## 本地 6 项及归档反查

| 本地能力 | ES 端可对账范围及缺口 |
|---|---|
| source_key_audit | 仅明确完整标量键的重复／缺失局部复核；候选键治理、组合关系不同合同。 |
| latest_key_rows | 需可靠原键、时间及稳定并列规则，不能拿 _doc 或任意前一条替代。 |
| column_quality | 有值／缺失等通用计数可复核；完整列类型、解析规则、质量状态未证等价。 |
| explicit_distinct | 明确 exact、同键／范围／缺失语义时对照精确去重；估算算法/误差不可互换。 |
| lookup_reconcile | 保持字典、稳定键、证据版本；不静默用 ES 原生查询替代。 |
| source_cleaning | 保持行身份、清洗输入、版本及权限，不跨源默认重算或推定字典。 |
| archive_rollforward_series | 只接可信历史交接、原范围／期次；缺历史同版不能从正文、名字或当前数据补，迁移预检不自动复制。 |

## 可核验的端到端证据

[#689](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/689)：Chromium 正常走 DuckDB（ES 不可达）以及真实 ES；HTML、DOCX、Markdown、XLSX 下载/回读；真实空值、重复、排序、冷重开。[#693](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/693)／[#697](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/697)／[#700](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/700)：授权范围、零月/跨月、重叠、同范围事实、分页及缺/重复排序键、贴线反例。 [#707](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/707)／[#712](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/712)／[#716](https://github.com/DDDFXYqiming/data-analysis-terminator/pull/716)：双分片的完整两端形状，原生近似／截断和本地拒绝的对照，真实 HTML／XLSX 显示值和单元格。上述是固定合成业务，不是真实模型能力实测；只核同范围主题事实，不称无模型情形等同 AI 文字质量。分位数与近似去重仍无适用算法容差，不用全局误差百分比，未被当成等价能力开放。


## 同规模复跑：10 万初始行加 1 万追加行

使用新的 DuckDB 文件数据集（应用不依赖可达的 ES）及独立 Elasticsearch 8.17.4 中的空测试索引。ES 使用一主分片、零副本，at 为默认 date 映射，其余为普通 keyword；不配置自定义格式、归一化或覆盖值。不要使用业务索引或数据。

在空目录执行下面的 Python 3 代码。两边导入同一份初始 CSV，再追加同一份增量 CSV。

~~~python
import csv
from datetime import date, timedelta

columns = ("line", "at", "topic", "flag", "object", "region", "category", "subcategory", "content")
themes = ("检索", "登录", "归档", "用量", "审批", "核对", "待分类")
start = date(2026, 1, 1)

for name, begin, end in (
    ("synthetic_100000.csv", 0, 100_000),
    ("synthetic_append_10000.csv", 100_000, 110_000),
):
    with open(name, "w", encoding="utf-8", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(columns)
        for i in range(begin, end):
            group = i % 7
            theme = themes[group]
            writer.writerow((
                f"{i:07d}", (start + timedelta(days=i % 75)).isoformat(),
                theme, "超时" if i % 4 == 0 else "", f"项{group}",
                f"区{i % 4}", "工单", f"分类{theme}", f"示例{theme}",
            ))
~~~

- synthetic_100000.csv SHA256：3cff502a096095ebe05f0eab79ad2d7f0d856e725e85bb243757294f7e0f7317
- synthetic_append_10000.csv SHA256：5fdc33328f65b1c90ae4e06592edfcb91e2d375c30385bee7f6b36c7a34c4952
### 配置与实跑

两方案仅换数据源：字段池选全部九列，line 作为业务标识，at 为纯日期，其余列声明为文本；UTC、完整 2026 年 1–3 月，不指定目标月或额外行过滤。主题回退值为“待分类”。八个确定性指标：

~~~yaml
metrics:
  - {id: c, module: count_total}
  - {id: f, module: filter_count, field: topic, operator: term, value: 检索}
  - {id: r, module: terms_distribution, field: topic, size: 4}
  - {id: monthly, module: monthly_comparison, field: at}
  - {id: verified_topics, module: topic_facts}
  - id: coverage
    module: topic_coverage
    inputs: {facts: verified_topics}
    display_top_n: 1
  - id: hotspots
    module: topic_hotspots
    inputs: {facts: verified_topics}
  - id: subcategories
    module: subcategory_topics
    inputs: {facts: verified_topics}
~~~

启用 HTML，报告节引用八项指标，正文展示总量（c.total）、入榜覆盖（coverage.covered_count）和月份表（monthly.buckets 的 key_as_string／doc_count）。两引擎各准备普通方案和一份指向同来源、未预览的独立正式对照方案。

1. 普通方案读取表头、按同名映射、确认导入 10 万行，记录表头读取至导入完成的墙钟时间。
2. 强制刷新普通方案预览，确认没有用示例；API 路径为 GET /api/reports/preview，指定 refresh=true。
3. 在未预览的独立方案确认正式生成，等任务 done，下载并读回 HTML；计时包括确认、生成和下载读回。没有该报告的结果缓存，但底层数据库、ES、OS 缓存不保证冷。
4. 普通方案使用追加（不重建）导入增量 1 万行；追加结束后再强制刷新。追加、追加后取数分开记录。
5. 从刚刷新过的方案正式生成一次并核成品；只有日志确认 8/8 复用时标作热生成，不能写作冷查询。

正确对照为全量 100,000→110,000，入榜覆盖 14,286→15,715；1–3 月分别是 41,348／37,324／21,328，追加后是 45,477／41,067／23,456。读回的 HTML 应与数据对应。换版本或环境复跑时另列结果，不能覆盖旧基准。

### 历史观测值

下表是 #665 较早阶段同一隔离云 Linux 环境经真实应用 API 测得的流程墙钟秒，不是 v1.6.238 性能重测、某优化的前后收益或生产保证。最右是核实真正 ES JVM PID 的独立测回。

| 阶段（秒） | 同批 DuckDB | 同批 Elasticsearch | 另一轮 ES 真 JVM 采样 |
|---|---:|---:|---:|
| 首次导入 10 万行 | 2.086 | 18.671 | 17.419 |
| 强制刷新预览 | 1.127 | 1.859 | 2.220 |
| 不复用该报告结果的正式生成与下载 | 1.250 | 1.365 | 1.685 |
| 追加导入 1 万行 | 0.313 | 2.358 | 1.901 |
| 追加后刷新取数 | 1.083 | 1.960 | 1.386 |
| 刷新后复用 8/8 项的热生成 | 0.269 | 0.242 | 0.259 |

在同一 Linux PID namespace 读取应用进程以及隔离 ES 的 GET /_nodes/_local/process 返回的 JVM PID；按 /proc/PID/status 中的 VmRSS 约每 35 ms 采样，记最大观测值。联合 RSS 在同一采样点相加，不能相加不同时间的单进程最大值。

- DuckDB 应用 RSS 最大观测 235.7 MiB，此路径无需外置 ES。
- 另一次 ES 真 JVM 核验：API 225.2 MiB、JVM 1040.6 MiB，同一采样点之和最大 1259.5 MiB。早期误采启动器的 RSS 无效。
- RSS 不是瞬时峰值、容器/全机用量或 PSS；共享页可能重复计入。样本、单分片和观测条件不能外推生产。

## 何处停止

原 60 项已逐项给出去向，并反查六个本地能力及可信归档。只开放真实证据、参数和授权范围都明确的路径；特殊 ES 检索、贴线翻转、未证分位／近似算法、未知模型或历史来源保持原语义。后续只有出现明确用户流程和可验证证据，才扩大对应能力，不继续逐模块穷举，不把候选当成开发承诺。
