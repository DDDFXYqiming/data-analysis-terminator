import { useState } from "react";
import { Button, Checkbox, Select } from "antd";
import type { components } from "../api-types.gen";

type Preview = components["schemas"]["SheetPreview"];
type Check = components["schemas"]["LedgerColumnCheck"];
type ApplyColumn = (column: Check, candidate: string) => void;

const upstream = {
  limited: "上游只返部分结果，不代表业务全量",
  declared: "源指标声明结果完整，仍受统计口径限制",
  unknown: "上游覆盖未知，不代表业务全量",
};

function LedgerColumnReview({ check, onChange }: { check: Check; onChange?: ApplyColumn }) {
  const [candidate, setCandidate] = useState<string>();
  return <li>
    <strong>第 {check.column} 列「{check.label}」</strong> · <code>{check.key}</code>：
    {check.status === "missing" ? "非空行集完全缺键" :
      check.status === "all_null" ? `键存在，${check.nulls} 行均为明确空值` :
      check.status === "partial" ? `${check.missing} 行缺键，${check.nulls} 行明确空值，${check.zeros} 行为数值零` :
      `${check.zeros} 行是真零，按数值写入`}
    {check.candidates.length > 0 && <div>
      {!onChange ? <>候选字段：{check.candidates.join("、")}</> : <>
        <Select<string> size="small" aria-label={`为第 ${check.column} 列选择候选字段`}
          placeholder="选择候选字段" options={check.candidates.map(key => ({ value: key, label: key }))}
          value={candidate} onChange={setCandidate} />
        <Button size="small" disabled={!candidate} onClick={() => candidate && onChange(check, candidate)}>
          确认改绑到草稿
        </Button>
      </>}
      <div className="dry-run-meta">候选只是已返回的字段；请核对含义、分母、列名和单位，再保存</div>
    </div>}
  </li>;
}

export function LedgerScopeReview({ sheet, onChange }: { sheet: Preview; onChange?: ApplyColumn }) {
  const scope = sheet.exportScope;
  const columns = sheet.columnChecks ?? [];
  if (!scope && !columns.length) return null;
  return <div className="dry-run-note">
    {scope && <p>
      行集：{scope.source} · 上游实际返回 {scope.returned ?? "未知"} · 筛选后 {scope.filtered ?? "未知"}
      {" · "}预计写入 {sheet.totalRows ?? "未知"} · 筛选后剩余 {scope.remaining ?? "未知"}
      {scope.implicitLimit && Boolean(scope.remaining) && " · 旧版默认最多写入 500 行"}
      {" · "}{upstream[scope.upstream]}
    </p>}
    {scope?.filtered === 0 && !sheet.mock && <p>{scope.upstream === "limited" ?
      "当前返回范围没有数据行；上游已裁剪，不能断言业务为空" :
      "所选范围没有数据行，保留表头；没有数据行可核对字段值"}</p>}
    {sheet.columnError && <p role="status">有列在结果中已找不到，请核对改绑后再正式生成</p>}
    {!!columns.length && <ul>{columns.map(check => <LedgerColumnReview
      key={JSON.stringify([scope?.source, check.column, check.key])} check={check} onChange={onChange}/>)}</ul>}
  </div>;
}

export function LedgerScopeBatch({ sheets, onApply }: {
  sheets: Preview[];
  onApply: (sheets: Preview[]) => void;
}) {
  const [selection, setSelection] = useState<{ sheets: Preview[]; picked: Set<Preview> }>();
  const picked = selection?.sheets === sheets ? selection.picked : new Set<Preview>();
  const eligible = sheets.filter(sheet => sheet.exportScope?.canExpand);
  const selected = eligible.filter(sheet => picked.has(sheet));
  if (!eligible.length) return null;
  return <details className="dry-run-note">
    <summary>批量审核可解除的工作表行数限制（{eligible.length} 张）</summary>
    <p>逐张勾选后才会应用到草稿。保留指标、筛选、列和续表，只改为写入全部已返回且筛选命中的行</p>
    <Button size="small" onClick={() => setSelection({ sheets, picked: new Set(eligible) })}>全选可切换表</Button>
    <ul>{eligible.map(sheet => <li key={JSON.stringify([sheet.ledger, sheet.sheetIndex])}>
      <Checkbox checked={picked.has(sheet)} onChange={event => {
        const next = new Set(picked);
        if (event.target.checked) next.add(sheet);
        else next.delete(sheet);
        setSelection({ sheets, picked: next });
      }}>
        {sheet.ledger} · {sheet.sheetName}：{sheet.totalRows} → {sheet.exportScope?.filtered} 行
        {sheet.exportScope && `（${upstream[sheet.exportScope.upstream]}）`}
      </Checkbox>
    </li>)}</ul>
    <Button size="small" disabled={!selected.length} onClick={() => onApply(selected)}>
      将所选表切换为全部返回行 ({selected.length})
    </Button>
  </details>;
}
