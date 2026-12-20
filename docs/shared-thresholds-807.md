# 共享数值规则（本地原始数据）

现有「更多 → 业务规则 → 共享数值规则」对同一方案已显式登记的阈值做试算和确认。修改只影响跟随该规则的计数度量：实际分母始终使用同一筛选范围里的原始有效值；原始 0 是有效值，完全未报告的组不显示命中数。暂未提供在浏览器创建任意绑定、跨方案管理员授权和从 ES 预计算标签换口径。

配置入口是方案 `metrics` 的 `shared_thresholds`，每项声明业务标签、原始数值字段、单位、基准条件与明确的指标/度量/分母。字段必须是该方案本地数据的数值列；当前条件仅支持 `gt/gte/lt/lte`。目标是现有 `aggregate` 的行计数与同底集 `present` 度量。其它权限筛选仍生效。模式为 `follow`（跟随已确认版本）、`baseline`（始终保留方案基准）和 `fixed`（引用同一条已确认规则的一个历史版本）。扩大跟随目标范围必须重新审阅，旧有绑定不能因值相同自动加入。已交付报告不会重写。

## 两份独立样例

```bash
PYTHONPATH=src:. python scripts/seed_shared_thresholds_sample.py device
PYTHONPATH=src:. python scripts/seed_shared_thresholds_sample.py orders
PYTHONPATH=src:. python scripts/seed_shared_thresholds_sample.py device --append-csv /tmp/dat-807-device-feb.csv
PYTHONPATH=src:. python scripts/seed_shared_thresholds_sample.py orders --append-csv /tmp/dat-807-orders-feb.csv
PYTHONPATH=src:. python -m pytest -q tests/test_shared_thresholds_807.py
```

分别打开 `?profile=shared_threshold_device` 或 `?profile=shared_threshold_orders`。设备用 24 小时、订单用 10 元。预览并确认严格大于（2/5），预览含等于后先取消，再确认（4/5）。追加各自的二月 CSV 后应为 5/6，基准对照仍是 2/6。恢复先前版本后，当前和基准均为 2/6；旧 Word/Excel 存档仍保留当时结果。按地区表中「真零」为 0/1，「缺报」命中为空、有效数为 0。「未绑定旧项」不随共享条件改变。Excel 命中列表头批注和 Word 表注显示规则与实际数据版本；历史规则详情列出使用过该版的产物。
