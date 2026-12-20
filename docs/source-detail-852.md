# 逐行明细只绑定到受控工作簿

一般聚合或旧低分脱敏证据不能代替原始行。保留一个独立的统计指标，对照同一范围内的行数、有效读数与均值；再给同一台账绑定原始明细：

    - id: original
      module: source_detail
      detail_fields: [inspection_id, site, device_type, period, reading_c]

在独立台账选该指标的 detail_rows，一列对应一个已授权的原始字段名。全量工作表配置 limit_unbounded: true，按需要配置 page_rows；页签超出设置时自动续表。原始行的顺序是当前固定快照读取顺序，不以业务键排序或去重。空读数留空，零保留，长整数按 Excel 原有保真规则写成文本。公式样式的字符串按文本写，不执行。

detail_scope_rows 有 status、matched、returned、reason，建议同册增加范围说明表。complete 是已经完整读取；empty 是授权范围内确无记录；limited 是超过受控预算，没有偷偷交付前一部分；denied 是授权无法证明；preview_only 表示普通预览不读取原始值。只需要样本时可另设 detail_sample_size 为 1–200，在授权的工作簿中仍明确显示 sample，不充当全量。普通预览不生成、不持久化原始样本。

## 部署许可

使用已有的服务端 data/table_access.json，而不是让方案自行授权。由部署管理员仅在方案名下给这个指标 ID 许可，如：

    {
      "synthetic_inspection": {
        "original": {
          "dataset": "替换为此方案已绑定的数据集 ID",
          "fields": {"inspection_id":"巡检编号","site":"站点","device_type":"设备类型","period":"账期","reading_c":"读数"},
          "month_field": "period",
          "target_month": "2026-02"
        }
      }
    }

字段列表必须全部在授权表内，同时与固定数据集类型相符。按方案提供与许可相符的 date_field、month_field、target_month、timezone 以及 row_filters；也可以保持原方案未配置的项目为空。只连接 Elasticsearch 当前具体索引时，以 index 与已核对的 index_uuid 替代 dataset，不授权通配符、别名、未验证的只读连接或带行级限制的旧查询。如果要用其它范围，先由管理端独立核对并登记；不能从上传、方案包或缓存继承授权。这不是已交付文件的撤回功能：已经获得的 XLSX 应按原资料权限保管。

正式结果只送同次 XLSX 写入，不给通用预览、正文、模型、其他指标或可复用结果缓存；读完及写入前复查许可。已有公式可按台账自身的授权数据区核算，不能把逐行指标当作分析上游。存储按当前报告使用独立的私有临时目录，有单格/总量及磁盘预算，结束后清理；不改旧低分证据上限。

## 可复跑验收

    PYTHONPATH=src python -m pytest -q tests/test_source_detail_852.py
    DAT_TEST_852_LARGE_DUCK=yes PYTHONPATH=src python -m pytest -q -s tests/test_source_detail_852.py -k true_over_fetch_batch

普通回归用小型可再生传感器事实比较真实工作簿的原始投影多重集和独立汇总，包含遗漏空值、零、相同键、完全相同原始行、连续页、拒绝／撤权、样本和资源限制。旧质量明细仍单独以调小的硬上限夹具复现其 over_limit，未移除该保护。需项目维护者另行调度固定名的隔离本地 ES 8.17.4 实例时，可显式提供 DAT_TEST_852_ES_URL=http://127.0.0.1:27752，再用 -k shared_aggregate；真 ES 用保留下来的超过 10,000 行验证跨查询窗口并共享报告 PIT，不改变 ES 的窗口配置。
