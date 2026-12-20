# 共享数值规则（本地原始数据）

现有「更多 → 业务规则 → 共享数值规则」对同一方案已显式登记的阈值做试算和确认。修改只影响跟随该规则的计数度量：实际分母始终使用同一筛选范围里的原始有效值；原始 0 是有效值，完全未报告的组不显示命中数。也可以在同一处显式登记本地汇总度量的绑定：选择真实原始字段、单位和命中/有效度量，先核对本次变更的实算与引用，再确认。跟随目标改变后旧批准不继承；需要在原版本审阅入口重新确认。暂不支持跨方案管理员授权或从 ES 预计算标签换口径。

配置入口是方案 `metrics` 的 `shared_thresholds`，每项声明业务标签、原始数值字段、单位、基准条件与明确的指标/度量/分母。字段必须是该方案本地数据的数值列；当前条件仅支持 `gt/gte/lt/lte`。目标是现有 `aggregate` 的行计数与同底集 `present` 度量。其它权限筛选仍生效。模式为 `follow`（跟随已确认版本）、`baseline`（始终保留方案基准）和 `fixed`（引用同一条已确认规则的一个历史版本）。改变跟随目标范围必须重新审阅。固定版仍需属于当前获批的目标范围；调整导致不匹配时，预览会拒绝，而不是悄悄启用历史条件。旧有绑定不能因值相同自动加入。已交付报告不会重写。

## 两份独立样例

```bash
PYTHONPATH=src:. python scripts/seed_shared_thresholds_sample.py device
PYTHONPATH=src:. python scripts/seed_shared_thresholds_sample.py orders
PYTHONPATH=src:. python scripts/seed_shared_thresholds_sample.py device --append-csv /tmp/dat-807-device-feb.csv
PYTHONPATH=src:. python scripts/seed_shared_thresholds_sample.py orders --append-csv /tmp/dat-807-orders-feb.csv
PYTHONPATH=src:. python -m pytest -q tests/test_shared_thresholds_807.py
```

两条造数命令可分别加 `--unbound`，得到没有预登记绑定的方案。进入「业务规则 → 共享数值规则 → 新增共享规则绑定」，用下文的阈值，选择设备的 `wait_hours` 或订单的 `order_amount`，先手选 `overall/hit` 和 `regions/hit` 为跟随、两项 `baseline` 为基准（有效分母均为 `valid`）。取消并重开时无任何绑定；重新预览确认后才会出现。已有规则可用「调整所选规则绑定」，例如切换 `regions/hit` 为基准、增加 `months/hit` 跟随；预览会注明旧批准不会继承，确认后需重新核对规则版本。

分别打开 `?profile=shared_threshold_device` 或 `?profile=shared_threshold_orders`。设备用 24 小时、订单用 10 元。预览并确认严格大于（2/5），预览含等于后先取消，再确认（4/5）。追加各自的二月 CSV 后应为 5/6，基准对照仍是 2/6。恢复先前版本后，当前和基准均为 2/6；旧 Word/Excel 存档仍保留当时结果。按地区表中「真零」为 0/1，「缺报」命中为空、有效数为 0。「未绑定旧项」不随共享条件改变。Excel 命中列表头批注和 Word 表注显示规则与实际数据版本；历史规则详情列出使用过该版的产物。

### 既有 Elasticsearch 方案

同一个「共享数值规则」入口支持已保存在当前方案中的单个具体 ES 索引，不从默认索引、别名、通配符或其他方案推断来源。已连接的只读来源仍受部署原授权约束。选用真实可查询的数值列和已有通用聚合中的同底集命中/有效分母；只有预计算标签、展示字段、映射不符或无法核实来源版本时，不能把旧结果当作重新计算。

审阅两种条件共用一次 Elasticsearch 读取快照，同时保留方案已有行级和时间筛选。数据或配置改动使确认凭据失效；需要重新预览。跟随、基准对照和固定版本仍通过同一规则历史维护，追加期间不会改写旧 Word/Excel。报告表注、Excel 列批注和规则使用历史显示实际采用的规则版本及短 ES 来源指纹，不公布连接或索引内部标识。下游公式/投影与正文的明确引用会列入影响清单，不从相同数字或自由文本推断关联。
