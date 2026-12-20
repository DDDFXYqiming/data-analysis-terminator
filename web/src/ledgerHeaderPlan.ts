import type { Ledger, LedgerColumn } from "./api";
import type { HeaderCell } from "./ledgerHeaderWorkbook";
import type { FieldChoices } from "./ledgerFieldChoices";
import { inspectLedgerRowFilter } from "./ledgerRowFilter.ts";

export type ColumnMapping = { key?: string; unit?: string; note?: string; skip?: string };
export type HeaderMapping = {
  sheet: string; headerRow?: number; target?: string; metric?: string; rows?: string;
  range?: number | "all"; filter?: unknown; columns?: Record<string, ColumnMapping>; confirmed?: boolean;
};
export type HeaderSelection = { cells: HeaderCell[]; row: number; error?: string };
export type HeaderPlanRow = { sheet: string; target: string; selected: boolean; errors: string[]; gaps: string[]; ledger?: Ledger };
const object = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);
const text = (v: unknown) => typeof v === "string" ? v.trim() : "";

export function parseHeaderMappings(value: string, names: string[]): HeaderMapping[] {
  if (value.length > 400_000) throw new Error("映射清单过大");
  const input: unknown = JSON.parse(value);
  if (!Array.isArray(input) || input.length > names.length) throw new Error("映射清单应是每张可见工作表最多一项的 JSON 数组");
  const seen = new Set<string>();
  return input.map(row => {
    if (!object(row) || typeof row.sheet !== "string" || !names.includes(row.sheet) || seen.has(row.sheet))
      throw new Error("映射包含重复或不在工作簿中的工作表");
    if (Object.keys(row).some(key => !["sheet","headerRow","target","metric","rows","range","filter","columns","confirmed"].includes(key)))
      throw new Error("映射只接受明确字段，不接受样本值或额外数据");
    if (row.headerRow !== undefined && (typeof row.headerRow !== "number" || !Number.isInteger(row.headerRow)
        || row.headerRow < 1 || row.headerRow > 30)) throw new Error("表头行须为第 1 至 30 行");
    if (row.columns !== undefined && (!object(row.columns) || Object.keys(row.columns).length > 128 ||
        Object.entries(row.columns).some(([pos,col]) => !/^[A-Z]{1,3}$/.test(pos) || !object(col) ||
          Object.entries(col).some(([key,val]) => !["key","unit","note","skip"].includes(key) || typeof val !== "string"))))
      throw new Error("列映射按 Excel 物理列字母填写，只能提供字段键、单位、说明或不导出的原因");
    seen.add(row.sheet);
    return { ...row, confirmed:false } as HeaderMapping;  // Importing config is not approval.
  });
}

export function planHeaderLedgers(
  names: string[], heads: Map<string, HeaderSelection>, mappings: Map<string, HeaderMapping>, drafts: Ledger[],
  protectedNames: Set<string>, definitions: Record<string,unknown>, fields: (metric:string)=>FieldChoices,
): HeaderPlanRow[] {
  const reserved = new Set(protectedNames);
  for (const ledger of drafts) for (const sheet of ledger.sheets) {
    const legacy = text(sheet.sheetName) || text(sheet.options.title) || ledger.key.trim();
    reserved.add(Array.from(legacy).slice(0,31).join("").toLowerCase());
  }
  const ledgerKeys = new Set(drafts.map(ledger => ledger.key));
  const collisions = new Map<string, number>();
  for (const name of names) {
    const map = mappings.get(name);
    if (!map?.confirmed) continue;
    const key = (text(map.target) || name).toLowerCase();
    collisions.set(key, (collisions.get(key) ?? 0) + 1);
  }
  const choices = new Map<string, FieldChoices>();
  let sequence = 0;
  return names.map(sheet => {
    const map = mappings.get(sheet);
    const ref = heads.get(sheet);
    const name = text(map?.target) || sheet;
    const metric = text(map?.metric), rows = text(map?.rows);
    const errors: string[] = [], gaps: string[] = [], columns: LedgerColumn[] = [];
    if (!ref?.cells.length) errors.push(ref?.error || "未读取已选可见表头行");
    if (!name || name.length > 31 || /[\\/?*:[\]\x00-\x1f]|^'|'$|^目录\d*$| \(续\d+\)$/u.test(name))
      errors.push("目标表名不符合 Excel 规则或使用了保留名称");
    if (reserved.has(name.toLowerCase())) errors.push("目标与已有工作表或正文台账路由同名，不会覆盖");
    if ((collisions.get(name.toLowerCase()) ?? 0) > 1) errors.push("已确认清单中目标表名重复");
    if (!metric || !Object.prototype.hasOwnProperty.call(definitions,metric)) errors.push("未明确选择现有指标");
    if (!choices.has(metric)) choices.set(metric, fields(metric));
    const known = choices.get(metric)?.groups.get(rows);
    if (!known) errors.push("未发现该指标的指定结果集；需先取得字段依据");
    if (ref && ref.row !== (map?.headerRow ?? 1)) errors.push("表头行改过，需重新读取");
    if (Object.keys(map?.columns ?? {}).some(pos => !ref?.cells.some(cell => cell.position===pos)))
      errors.push("映射含不在已选表头中的列位置");
    for (const cell of ref?.cells ?? []) {
      const col = map?.columns?.[cell.position];
      const key = text(col?.key), skip = text(col?.skip);
      if (!key && skip) { gaps.push(`${cell.position} ${cell.label}：${skip}`); continue; }
      if (!key || skip || !known?.includes(key)) {
        errors.push(`${cell.position} ${cell.label}：${key ? "结果集未确认该字段或同时设置了跳过" : "未映射，也未记录缺项原因"}`);
        continue;
      }
      const note = [text(col?.unit) && "单位：" + text(col?.unit), text(col?.note)].filter(Boolean).join("；");
      if (note.length > 240) errors.push(`${cell.position}：单位和说明合计不得超过 240 字`);
      columns.push({key, label:cell.label, options:note?{note}:{}});
    }
    if (!columns.length) errors.push("未映射任何可写入字段，不生成表头空表");
    const range = map?.range ?? 500;
    if (range !== "all" && (!Number.isInteger(range) || range < 1 || range > 1_048_575)) errors.push("导出范围无效");
    if (map?.filter !== undefined && (!inspectLedgerRowFilter({row_filter:map.filter}).editable ||
        !known?.includes(text((map.filter as { key?:unknown } | null)?.key)))) errors.push("筛选条件或字段未确认");
    const row: HeaderPlanRow = {sheet,target:name,selected:map?.confirmed===true,errors,gaps};
    if (!errors.length && row.selected) {
      let key: string;
      do key = "template_" + ++sequence; while (ledgerKeys.has(key));
      ledgerKeys.add(key);
      row.ledger = {key, metric, options:{}, sheets:[{sheetName:name, rows, columns,
        options:{strict_row_source:true, ...(range==="all"?{limit_unbounded:true}:{limit:range}),
                 ...(map?.filter===undefined?{}:{row_filter:map.filter})}}]};
    }
    return row;
  });
}
