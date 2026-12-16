import type { PoolField } from "../useProfile";
import "./FileAnalysis.css";

type Values = Record<string, unknown>;
const numeric = (f: PoolField) => ["number", "integer", "float"].includes(f.type);
const dates = (f: PoolField) => ["date", "datetime"].includes(f.type);
const supported = (f: PoolField) => numeric(f) || dates(f) || ["string", "keyword", "boolean"].includes(f.type);
const choice = (f: PoolField) => [f.name, f.alias ? `${f.alias} · ${f.name}` : f.name];
const operations = [
  ["count", "记录数"], ["present", "有值的行数"], ["sum", "求和"], ["avg", "均值"], ["distinct", "精确去重数"],
];
const grains = [["month", "月"], ["day", "日"], ["week", "周（一至日）"], ["quarter", "季"], ["year", "年"]];

export function aggregateParams(fields: PoolField[], draft: Values): Values {
  const op = String(draft.op || "count");
  const field = op === "count" ? undefined : fields.find(f => f.name === draft.column);
  if ((op !== "count" && !field) || (field && ["sum", "avg"].includes(op) && !numeric(field))) return {};
  const group = fields.find(f => f.name === draft.group);
  const filter = fields.find(f => f.name === draft.filter);
  const filters = [];
  if (filter) {
    const raw = String(draft.filterValue ?? "");
    const value = numeric(filter) ? Number(raw) : filter.type === "boolean" ? raw === "true" : raw;
    if (!raw.trim() || typeof value === "number" && !Number.isFinite(value)) return {};
    filters.push({ field: filter.name, op: draft.comparison || "eq", value });
  }
  const label = String(draft.label || "").trim() || operations.find(pair => pair[0] === op)?.[1];
  const unit = String(draft.unit || "").trim();
  const grain = group && dates(group) ? (draft.grain || "month") : undefined;
  const result: Values = {
    measures: [{ key: "value", label, unit, op: op === "present" ? "count" : op, field: field?.name }],
  };
  if (group) {
    result.dimensions = [{ key: "group", field: group.name, label: group.alias || group.name, grain }];
    if (draft.order) result.sort = [{ key: "value", order: draft.order }];
  }
  if (filters.length) result.filters = filters;
  return result;
}

export function AggregateFields({ fields, draft, change, disabled }: {
  fields: PoolField[];
  draft: Values;
  change: (draft: Values) => void;
  disabled: boolean;
}) {
  const pool = fields.filter(supported);
  const op = String(draft.op || "count");
  const columns = ["sum", "avg"].includes(op) ? pool.filter(numeric) : pool;
  const filter = pool.find(f => f.name === draft.filter);
  const select = (key: string, label: string, options: string[][], fallback = "", reset: Values = {}) => (
    <label><span>{label}</span>
      <select aria-label={label} disabled={disabled} value={String(draft[key] || fallback)}
        onChange={e => change({ ...draft, ...reset, [key]: e.target.value })}>
        {options.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
      </select>
    </label>
  );
  const input = (key: string, label: string, hint: string) => (
    <label><span>{label}</span>
      <input aria-label={label} disabled={disabled} value={String(draft[key] ?? "")} placeholder={hint}
        maxLength={key === "filterValue" ? 256 : 40} onChange={e => change({ ...draft, [key]: e.target.value })} />
    </label>
  );
  return (
    <div className="file-analysis">
      <p>仅统计当前方案允许的数据。计数与去重排除空值，零计入均值。</p>
      <div className="file-analysis-grid aggregate-grid">
        {select("op", "统计方式", operations, "count", { column: "", unit: "" })}
        {op !== "count" && select("column", "统计字段", [["", columns.length ? "选择字段" : "没有可用字段"], ...columns.map(choice)])}
        {input("label", "结果名称", "默认使用统计方式")}
        {input("unit", "结果单位", "可选，如元")}
        {select("group", "按字段分组", [["", "不分组"], ...pool.map(choice)], "", { order: "" })}
        {pool.some(f => f.name === draft.group && dates(f)) && select("grain", "时间粒度", grains, "month")}
        {!!draft.group && select("order", "排序方式", [["", "按分组升序"], ["desc", "统计值从大到小"], ["asc", "统计值从小到大"]])}
        {select("filter", "筛选字段", [["", "不额外筛选"], ...pool.map(choice)], "", { comparison: "eq", filterValue: "" })}
        {filter && select("comparison", "筛选条件", [
          ["eq", "等于"], ["ne", "不等于"],
          ...(numeric(filter) || dates(filter) ? [["gte", "大于等于"], ["lt", "小于"]] : []),
        ], "eq")}
        {filter && (filter.type === "boolean" ? select("filterValue", "筛选值", [["", "请选择"], ["true", "是"], ["false", "否"]])
          : input("filterValue", "筛选值", dates(filter) ? "如 2026-01-01" : "请输入匹配值"))}
      </div>
    </div>
  );
}
