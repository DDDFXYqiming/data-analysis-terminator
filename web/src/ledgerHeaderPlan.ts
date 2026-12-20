import type { Ledger, LedgerColumn } from "./api";
import type { HeaderCell } from "./ledgerHeaderWorkbook";
import type { FieldChoices } from "./ledgerFieldChoices";
import { headerReviewMarker } from "./ledgerHeaderReview.ts";
import { inspectLedgerRowFilter } from "./ledgerRowFilter.ts";

export type ColumnMapping = { key?: string; unit?: string; note?: string; skip?: string };
export type HeaderMapping = {
  sheet: string; headerRow?: number; target?: string; replaceLedger?: string; metric?: string; rows?: string;
  range?: number | "all"; filter?: unknown; columns?: Record<string, ColumnMapping>; confirmed?: boolean;
};
export type HeaderSelection = { cells: HeaderCell[]; row: number; error?: string };
export type HeaderPlanRow = { sheet: string; target: string; selected: boolean; errors: string[]; gaps: string[]; ledger?: Ledger; previous?: Ledger };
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
    if (Object.keys(row).some(key => !["sheet","headerRow","target","replaceLedger","metric","rows","range","filter","columns","confirmed"].includes(key)))
      throw new Error("映射只接受明确字段，不接受样本值或额外数据");
    if (row.replaceLedger !== undefined && (typeof row.replaceLedger !== "string" || !row.replaceLedger.trim()))
      throw new Error("替换须指定保存的台账标识");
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

const nameKey = (name:string) => name.toLowerCase();
const displayName = (ledger:Ledger, sheet:Ledger["sheets"][number]) =>
  Array.from(text(sheet.sheetName) || text(sheet.options.title) || ledger.key.trim()).slice(0,31).join("");

export function headerReplacementTargets(drafts:Ledger[], protectedNames:Set<string>, savedKeys:Set<string>) {
  const counts = new Map<string,number>();
  const referenced = new Set<string>();
  for (const ledger of drafts) for (const sheet of ledger.sheets) {
    const rules=sheet.options.reconciliation;
    if (!Array.isArray(rules)) continue;
    for (const rule of rules) {
      if (rule?.control?.kind==="cell" && typeof rule.control.table==="string") referenced.add(rule.control.table);
      const terms=rule?.actual?.terms;
      if (!Array.isArray(terms)) continue;
      for (const term of terms) if (typeof term?.table==="string") referenced.add(term.table);
    }
  }
  for (const ledger of drafts) for (const sheet of ledger.sheets) {
    const key = nameKey(displayName(ledger,sheet));
    counts.set(key,(counts.get(key) ?? 0) + 1);
  }
  return drafts.map(ledger => {
    const sheet = ledger.sheets[0];
    const name = sheet ? displayName(ledger,sheet) : ledger.key;
    const reason = !savedKeys.has(ledger.key) || headerReviewMarker(ledger) ? "请先保存此前的新增或批量修改" :
      ledger.sheets.length !== 1 || !text(sheet?.sheetName) || counts.get(nameKey(name)) !== 1 ? "不是身份明确的单工作表台账" :
      protectedNames.has(nameKey(name)) ? "被正文核对、分流或另一张合并表引用" :
      ["compose","nested","group_by","table_display"].some(key=>key in sheet.options) ? "不是普通独立工作表" :
      typeof sheet.options.reconciliation_id==="string" && referenced.has(sheet.options.reconciliation_id) ? "被另一张表的数字勾稽引用" :
      (Array.isArray(sheet.options.reconciliation) ? sheet.options.reconciliation.length > 0 : !!sheet.options.reconciliation)
       ? "已有数字勾稽规则" : "";
    return {ledger,name,reason};
  });
}

/** An old configured key is a candidate, not proof of current source data. */
export function headerReplacementFields(known: string[] | undefined, original: Ledger["sheets"][number] | undefined) {
  if (!original) return known;
  const old = original.columns.map(column=>text(column.key)).filter(Boolean);
  const keys = [...new Set([...(known ?? []),...old])];
  return keys.length ? keys : undefined;
}

/** A replacement has the same ledger key and retains its original position. */
export function applyHeaderLedgers(drafts:Ledger[], candidates:Ledger[]) {
  const before = new Set(drafts.map(item=>item.key));
  const updates = new Map(candidates.map(item=>[item.key,item]));
  return [...drafts.map(item=>updates.get(item.key) ?? item),...candidates.filter(item=>!before.has(item.key))];
}

export function planHeaderLedgers(
  names: string[], heads: Map<string, HeaderSelection>, mappings: Map<string, HeaderMapping>, drafts: Ledger[],
  protectedNames: Set<string>, definitions: Record<string,unknown>, fields: (metric:string)=>FieldChoices,
  savedKeys = new Set(drafts.map(item=>item.key)),
): HeaderPlanRow[] {
  const reserved = new Set(protectedNames);
  for (const ledger of drafts) for (const sheet of ledger.sheets) {
    const legacy = text(sheet.sheetName) || text(sheet.options.title) || ledger.key.trim();
    reserved.add(Array.from(legacy).slice(0,31).join("").toLowerCase());
  }
  const ledgerKeys = new Set(drafts.map(ledger => ledger.key));
  const replacementTargets = new Map(headerReplacementTargets(drafts,protectedNames,savedKeys).map(x=>[x.ledger.key,x]));
  const collisions = new Map<string, number>();
  for (const name of names) {
    const map = mappings.get(name);
    if (!map?.confirmed) continue;
    const key = nameKey(replacementTargets.get(map.replaceLedger ?? "")?.name ?? (text(map.target) || name));
    collisions.set(key, (collisions.get(key) ?? 0) + 1);
  }
  const choices = new Map<string, FieldChoices>();
  let sequence = 0;
  return names.map(sheet => {
    const map = mappings.get(sheet);
    const ref = heads.get(sheet);
    const replacement = map?.replaceLedger ? replacementTargets.get(map.replaceLedger) : undefined;
    const previous = replacement?.ledger;
    const original = previous?.sheets[0];
    const name = replacement?.name ?? (text(map?.target) || sheet);
    const metric = previous?.metric ?? text(map?.metric), rows = original?.rows ?? text(map?.rows);
    const errors: string[] = [], gaps: string[] = [], columns: LedgerColumn[] = [];
    if (!ref?.cells.length) errors.push(ref?.error || "未读取已选可见表头行");
    if (!name || name.length > 31 || /[\\/?*:[\]\x00-\x1f]|^'|'$|^目录\d*$| \(续\d+\)$/u.test(name))
      errors.push("目标表名不符合 Excel 规则或使用了保留名称");
    if (map?.replaceLedger) {
      if (!replacement) errors.push("找不到已指定的原台账");
      else if (replacement.reason) errors.push(replacement.reason);
      if (previous && original && ((map.metric !== undefined && map.metric !== metric) ||
          (map.rows !== undefined && map.rows !== rows) || (map.target !== undefined && map.target !== name) ||
          map.range !== undefined || map.filter !== undefined)) errors.push("替换只改列，不接收改名、来源、范围或筛选设置");
    } else if (reserved.has(nameKey(name))) errors.push("目标与已有工作表或正文台账路由同名，不会覆盖");
    if ((collisions.get(name.toLowerCase()) ?? 0) > 1) errors.push("已确认清单中目标表名重复");
    if (!metric || !Object.prototype.hasOwnProperty.call(definitions,metric)) errors.push("未明确选择现有指标");
    if (!choices.has(metric)) choices.set(metric, fields(metric));
    const known = headerReplacementFields(choices.get(metric)?.groups.get(rows), original);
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
      // Retain original formatting only when the original binding is unique.
      // Duplicate display labels with different field keys remain independent.
      const matches = original?.columns.filter(old=>old.key.trim()===key) ?? [];
      if (matches.length > 1) errors.push(`${cell.position}：原表字段「${key}」重复，无法确认原列设置`);
      columns.push({key, label:cell.label, options:{...(matches.length === 1 ? matches[0].options : {}),...(note ? {note} : {})}});
    }
    if (!columns.length) errors.push("未映射任何可写入字段，不生成表头空表");
    const range = map?.range ?? 500;
    if (range !== "all" && (!Number.isInteger(range) || range < 1 || range > 1_048_575)) errors.push("导出范围无效");
    if (map?.filter !== undefined && (!inspectLedgerRowFilter({row_filter:map.filter}).editable ||
        !known?.includes(text((map.filter as { key?:unknown } | null)?.key)))) errors.push("筛选条件或字段未确认");
    const row: HeaderPlanRow = {sheet,target:name,selected:map?.confirmed===true,errors,gaps,previous};
    if (!errors.length && row.selected && original && previous) {
      row.ledger = {...previous,sheets:[{...original,columns}]};
    } else if (!errors.length && row.selected) {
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
