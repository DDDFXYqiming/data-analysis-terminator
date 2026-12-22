# 治理动作的集合选入、完整分母与双窗口核对

配置 `action_plan` 时，动作二选一：原布尔 `field`，或单个 `condition`。新增的 `in` 直接使用同类型的取值数组；`eq` 与字面 `contains` 沿用原语义。优先级分流时后面的动作要排除前面动作的**整个**条件。没有命中且每个条件都可判断才算“其余”；缺值时显示未知，不能把未判断的量算成零。

```yaml
governance_assignment: first
governance_breakdown: true
governance_record_field: serial
governance_repeat_fields: [station, device, note]
governance_window_field: period
governance_actions:
  - key: calibrate
    label: 校准
    condition: {field: note, op: contains, value: 校准}
    fraction: 0.5
    priority: 1
    basis: whole
  - key: colors
    label: 蓝金
    condition: {field: tag, op: in, value: [Blue, Gold]}
    fraction: 0.5
    priority: 2
    basis: window
```

- `covered` 是动作单独判定的候选数；`assigned` 是按优先级去重后选入的行数。两者使用同一个明确的 `coverage_denominator`（当前授权的实际行数），比例分别在 `coverage_pct`、`assigned_pct`。缺条件时只保留已见独立候选，不发布完整分流、比例或重复余量。
- `coverageRows` 包含动作和 `_other` 其余桶。`whole_groups/members/extra` 是全期重复组、这些组涉及的行数、每组留一余量；`window_groups/members/extra` 用额外的账期键计算。某窗口缺重复键时，该窗口的分组和余量留空，`excluded_*_keys` 仍报告明确的排除行数。完整结果的稳定动作键和数值列可给行公式复用，不公开说明文字、来源标识或原文。
- 情景按配置的余量 × 比例推算。未设置 `basis` 仍用原来的 `window`；`whole` 选全期。“其余”没有默认情景收益。实际减少仍要求有效回执，不用情景或余量补实际。
- `governance_record_field` 绑定非空、互异的**源行流水**，不要用可重复的业务编号。不具备可证行身份时可显式用 `governance_identity_mode: physical`，不要再配置流水或回执，成品只统计物理行及其配置键分组，不声称识别业务对象或归属收益。
- Elasticsearch 仍要求同一授权 PIT、精确总量和相符的单值字段。支持原有可落盘计数类度量的新窗口配置共用一次分页，使用有界的精确键暂存；带回执小数求和的旧路径不改变。超出行数、字节、磁盘或时间预算时停止，不发布部分结果。缺统计键不等于源扫描未完成。

复跑小例：`python -m tests.test_action_breakdown_907 ./governance-demo` 生成可导入的 ZIP 和 CSV；`python -m pytest -q tests/test_action_breakdown_907.py` 走 ZIP→导入→预检→正式 Word/Excel。另见仅接命名环回实例的 `scripts/benchmark_governance_907.py`。
