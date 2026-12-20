import { evidenceRefSlots, evidenceSheetRef, newEvidenceSheetId, numberedRefToken, numberedTableKinds, type TransferSection } from "./blockTransfer.ts";
import { patchBlock } from "./selection.ts";
import type { Block } from "./types";

type Config = Record<string, unknown>;
export type Destination = "body" | "both" | "ledger" | "hidden";
export type RouteDecision = "rewrite" | "hide";
export type RouteEdit = { id: string; mode: Destination; title: string; sheet: string };
type RouteBlock = { id: string; section: TransferSection; root: Block; child?: number; type: string; metric: string; cfg: Config };
type Copy = { slot: string; copy: string; item?: number };
export type CopyImpact = Copy & { section: string; id: string; after: string; workbookLink?: boolean };
const presets = new Set(["bar", "barh", "line", "area", "pie"]);
const scalarField = /^[A-Za-z][A-Za-z0-9_]{0,95}$/u;
const validField = (key: unknown) => typeof key === "string" && scalarField.test(key);

function records(value: unknown): Config[] {
  return Array.isArray(value) ? value.map(v => typeof v === "object" && v && !Array.isArray(v) ? v as Config : {}) : [];
}

export function routeBlocks(sections: TransferSection[], identify: (block: Block) => string): RouteBlock[] {
  return sections.flatMap(section => section.blocks.flatMap((root): RouteBlock[] => {
    const id = identify(root);
    const info = { id, section, root, type: root.type, metric: root.metric, cfg: root.config };
    if (root.type !== "row") return [info];
    return [info, ...records(root.config.blocks).map((cfg, child) => ({
      id: id + "/" + child, section, root, child, cfg, type: String(cfg.type || "table"), metric: String(cfg.metric || ""),
    }))];
  }));
}

export function routeMode(block: RouteBlock): Destination {
  const mode = block.cfg.delivery_mode;
  if (mode === "hidden" || mode === "both" || mode === "ledger") return mode;
  if (block.cfg.ledger_only) return block.cfg.ledger_sheet ? "ledger" : "hidden";
  const cross = block.cfg.cross_ledger as Config | undefined;
  return cross?.mode === "both" ? "both" : "body";
}

function targetKind(block: RouteBlock) {
  return block.type === "chart" || (numberedTableKinds.has(block.type) && block.cfg.kind === "figure") ? "figure"
    : numberedTableKinds.has(block.type) ? "table" : null;
}

function copies(block: RouteBlock): Copy[] {
  if (block.cfg.ledger_only || block.type === "row" || (block.child !== undefined && block.root.config.ledger_only)) return [];
  const result: Copy[] = [];
  for (const slot of ["lead", "note", "tail", ...(["text", "scope", "template"].includes(block.type) ? ["text"] : []),
    ...(block.type === "scope" ? ["empty_text"] : []),
    ...(block.type === "evidence_paragraphs" ? evidenceRefSlots : [])]) {
    const value = block.cfg[slot];
    if (typeof value === "string" && value) result.push({ slot, copy: value });
  }
  if (block.type === "findings") records(block.cfg.items).forEach((value, item) => {
    if (typeof value.text === "string" && value.text) result.push({ slot: "items", copy: value.text, item });
  });
  return result;
}

export function routeRefNames(block: RouteBlock) {
  return [...new Set(copies(block).flatMap(({ copy }) => [...copy.matchAll(numberedRefToken)].map(match =>
    (match[1] || match[3]) === "figure" ? "图：" + (match[2] || match[4]) : "表：" + (match[2] || match[4]))))];
}

export function sheetProblem(block: RouteBlock): string | undefined {
  if (!block.metric) return "请先为这个块绑定指标";
  const c = block.cfg;
  if (block.type === "pairs" || block.type === "pairs_long") {
    if (c.nested) return "旧专用交叉表先改为明确父子键的普通长交叉表，不会猜字段";
    return undefined;
  }
  if (block.type === "chart") {
    const type = String(c.chart_type ?? "bar");
    const options = typeof c.chart_options === "object" && c.chart_options ? c.chart_options as Config : {};
    const current = typeof options.series_field === "string" ? options.series_field.trim() : "";
    const legacy = typeof c.group === "string" ? c.group.trim() : "";
    if (!presets.has(type) || c.nested || options.numerator || options.denominator)
      return "特种图的换算不写成原始图表数据；可另建普通表，选择同一指标的明确行集";
    if (current && legacy && current !== legacy || type !== "line" && legacy)
      return "请先在图表属性核对旧分组与系列字段";
    const series = current || legacy;
    const values = typeof c.value === "string" ? c.value.split(",") : Array.isArray(c.value) ? c.value : [];
    const fields = [c.label, ...(series ? [series] : []), ...values];
    if (!validField(c.rows) || !fields.every(validField) || new Set(fields).size !== fields.length
      || values.length < 1 || values.length > 12 || !!series && (values.length !== 1 || !["line", "bar", "barh"].includes(type)))
      return "在图表属性明确选择数据行、标签和数值；拆系列时选择一个数值字段";
    return undefined;
  }
  if (block.type === "table" || block.type === "catalog") {
    if (["nested", "table_view", "table_rank_window", "province_column", "business_rank", "business_sample_id"].some(key => c[key]))
      return "这张表含专用展示配置；请用相同指标的明确原始行集另建普通独立台账";
    if (typeof c.rows === "string" && c.rows && records(c.columns).some(col => col.key)) return undefined;
  }
  return "此块没有可无损投影的行与列；可保留正文或用明确行集新建普通台账";
}

const physical = (s: string) => Array.from(s).slice(0, 31).join("").toLowerCase();
function validSheet(s: string) {
  return s.trim() === s && Array.from(s).length <= 31 && s.length > 0
    && !/[\\/?*:[\]{}\u0000-\u001f]|^'|'$|^目录\d*$| \(续\d+\)$/u.test(s);
}

function matches(raw: string, kind: string, title: string) {
  return [...raw.matchAll(numberedRefToken)].some(m => (m[1] || m[3]) === kind && (m[2] || m[4]).trim() === title);
}

function patchRoute(cfg: Config, edit: RouteEdit, type: string): Config {
  const cross = type === "pairs_long" || type === "pairs";
  if (edit.mode === "hidden") return { ...cfg, title: edit.title || undefined, delivery_mode: "hidden", ledger_only: true };
  const workbook = edit.mode === "both" || edit.mode === "ledger";
  return { ...cfg, title: edit.title || undefined, delivery_mode: workbook ? edit.mode : undefined,
    ledger_only: edit.mode === "ledger", ledger_sheet: workbook ? edit.sheet : undefined,
    ledger_append: undefined,
    ...(cross ? { cross_ledger: workbook ? { ...((cfg.cross_ledger as Config) ?? {}), mode: edit.mode } : undefined } : {}),
  };
}

export function planDeliveryRoute(sections: TransferSection[], edit: RouteEdit, identify: (block: Block) => string,
    sheetNames: string[], decision?: RouteDecision) {
  const blocks = routeBlocks(sections, identify);
  const current = blocks.find(b => b.id === edit.id);
  const empty = { impacts: [] as CopyImpact[], updates: {} as Record<string, Block[]>, manualSheets: [] as string[] };
  if (!current) return { ...empty, error: "内容块已变化，请重开交付去向" };
  if (current.child !== undefined && current.root.config.ledger_only)
    return { ...empty, error: "并排组已隐藏；请先恢复整个组，再调整其中内容" };
  if (current.type === "row" && edit.mode === "hidden" && blocks.some(b => b.root === current.root && b.child !== undefined
      && ["both", "ledger"].includes(routeMode(b))))
    return { ...empty, error: "并排组有单独的台账去向；请先逐块调整，不能一起隐藏它们" };
  if (/[\u0000-\u001f{}]/u.test(edit.title) || edit.title.length > 200)
    return { ...empty, error: "标题须为 200 字以内的普通文字，不含花括号" };
  const workbook = edit.mode === "ledger" || edit.mode === "both";
  if (workbook) {
    const problem = sheetProblem(current);
    if (problem) return { ...empty, error: problem };
    const reserved = [...sheetNames, ...blocks.filter(b => b.id !== current.id && ["both", "ledger"].includes(routeMode(b)))
      .map(b => String(b.cfg.ledger_sheet || ""))];
    if (!validSheet(edit.sheet) || reserved.some(name => physical(name) === physical(edit.sheet)))
      return { ...empty, error: "请填写不重名且有效的 Excel 工作表名（最多 31 字符）" };
  }
  const siblings = blocks.filter(b => b.section.chapter === current.section.chapter);
  const affected = current.type === "row" && edit.mode === "hidden"
    ? siblings.filter(b => b.root === current.root && b.child !== undefined) : [current];
  const hideBody = edit.mode === "ledger" || edit.mode === "hidden";
  const targetUpdates = new Map<string, Config>([[current.id, patchRoute(current.cfg, edit, current.type)]]);
  const impacts: CopyImpact[] = [];
  const manualSheets: string[] = [];
  const stableId = typeof current.cfg.delivery_sheet_ref_id === "string" ? current.cfg.delivery_sheet_ref_id : undefined;
  const oldSheet = typeof current.cfg.ledger_sheet === "string" ? current.cfg.ledger_sheet : undefined;
  const hideWorkbookLink = "（此逐项说明暂不输出）";
  const label = (name: string) => "Excel 工作表「" + name + "」";
  if (oldSheet && (!workbook || oldSheet !== edit.sheet)) {
    for (const from of blocks) {
      if (from.type !== "evidence_paragraphs" || from.id === current.id) continue;
      for (const slot of copies(from)) {
        if (slot.copy.includes(label(oldSheet)) && !manualSheets.includes(from.section.title))
          manualSheets.push(from.section.title);
        if (!stableId || ![...slot.copy.matchAll(evidenceSheetRef)].some(match => match[1] === stableId)) continue;
        const nextNumber = edit.mode === "body" && from.section.chapter === current.section.chapter && edit.title
          && !siblings.some(b => b.id !== current.id && !b.cfg.ledger_only && targetKind(b) === targetKind(current)
            && String(b.cfg.title || "").trim() === edit.title)
          ? "{" + targetKind(current) + "_ref:" + edit.title + "}" : undefined;
        const rewrite = (copy: string, replacement: string) => copy.replace(evidenceSheetRef,
          (token, id) => id === stableId ? replacement : token);
        impacts.push({ ...slot, id: from.id, section: from.section.title, workbookLink: true,
          copy: rewrite(slot.copy, label(oldSheet)), after: decision === "hide" || !workbook && !nextNumber
            ? hideWorkbookLink : rewrite(slot.copy, workbook ? label(edit.sheet) : nextNumber!) });
        if (decision === "rewrite" && !workbook && !nextNumber)
          return { ...empty, impacts, manualSheets, error: "该 Excel 不再交付；先选择暂不输出，或手动改为有效引用" };
        if (decision === "hide" || decision === "rewrite" && nextNumber) {
          const updated = targetUpdates.get(from.id) ?? { ...from.cfg };
          if (decision === "hide") {
            updated.ledger_only = true;
            updated.delivery_mode = "hidden";
          } else {
            updated[slot.slot] = rewrite(String(updated[slot.slot] || ""), nextNumber!);
          }
          targetUpdates.set(from.id, updated);
        }
      }
    }
  }
  for (const target of affected) {
    const kind = targetKind(target), title = String(target.cfg.title || "").trim();
    if (!kind || !title || target.cfg.ledger_only || !hideBody && edit.title === title) continue;
    const matching = siblings.filter(b => {
      if (hideBody && affected.some(item => item.id === b.id)) return false;
      return copies(b).some(slot => matches(slot.copy, kind, title));
    });
    if (!matching.length) continue;
    if (siblings.filter(b => !b.cfg.ledger_only && targetKind(b) === kind && String(b.cfg.title || "").trim() === title).length !== 1)
      return { ...empty, error: "同章编号标题不唯一；请先核对同名对象，不能自动改指" };
    if (!hideBody && (!edit.title || siblings.some(b => b.id !== current.id && !b.cfg.ledger_only
      && targetKind(b) === kind && String(b.cfg.title || "").trim() === edit.title)))
      return { ...empty, error: "正文仍引用这个对象，请为它选择唯一的新标题" };
    for (const from of matching) {
      if (!targetUpdates.has(from.id)) targetUpdates.set(from.id, { ...from.cfg });
      const updated = targetUpdates.get(from.id)!;
      for (const slot of copies(from).filter(slot => matches(slot.copy, kind, title))) {
        const replace = (copy: string) => copy.replace(numberedRefToken, (token, k1, t1, k2, t2) => {
          if ((k1 || k2) !== kind || (t1 || t2).trim() !== title) return token;
          if (workbook && hideBody) {
            if (decision === "rewrite" && from.type === "evidence_paragraphs") {
              const targetCfg = targetUpdates.get(target.id)!;
              const id = String(targetCfg.delivery_sheet_ref_id || newEvidenceSheetId());
              targetCfg.delivery_sheet_ref_id = id;
              return "{sheet_ref:" + id + "}";
            }
            return label(edit.sheet);
          }
          if (hideBody) return token;
          const index = token.lastIndexOf(t1 || t2);
          return token.slice(0, index) + edit.title + token.slice(index + (t1 || t2).length);
        });
        const rewrite = replace(slot.copy).replace(evidenceSheetRef, () => label(edit.sheet));
        const hide = decision === "hide";
        impacts.push({ ...slot, id: from.id, section: from.section.title, after: hide || hideBody && !workbook ? "（此段或说明暂不输出）" : rewrite });
        if (!decision) continue;
        if (hide && ["text", "template", "scope", "evidence_paragraphs"].includes(from.type)) {
          updated.ledger_only = true; updated.delivery_mode = "hidden";
        } else if (slot.item !== undefined) {
          const values = records(updated.items).map(it => ({ ...it }));
          if (hide) values[slot.item]._hide_delivery_item = true;
          else values[slot.item].text = replace(String(values[slot.item].text || ""));
          updated.items = values;
        } else {
          updated[slot.slot] = hide ? "" : replace(String(updated[slot.slot] || ""));
        }
      }
    }
  }
  if (decision === "rewrite" && hideBody && !workbook && impacts.length)
    return { ...empty, impacts, error: "没有目标工作表；先选择暂不输出这些关联文字，或手动改写" };
  const updates: Record<string, Block[]> = {};
  for (const [id, value] of targetUpdates) {
    if (Array.isArray(value.items) && (value.items as Config[]).some(it => it._hide_delivery_item)) {
      value.items = records(value.items).filter(item => !item._hide_delivery_item);
      if (!(value.items as unknown[]).length) { value.delivery_mode = "hidden"; value.ledger_only = true; }
    }
    const item = blocks.find(b => b.id === id)!;
    const base = updates[item.section.id] ?? item.section.blocks.slice();
    const index = item.section.blocks.indexOf(item.root);
    const root = base[index];
    if (item.child === undefined) {
      base[index] = patchBlock(root, { config: { ...root.config, ...value } });
    } else {
      const children = records(root.config.blocks);
      children[item.child] = value;
      base[index] = patchBlock(root, { config: { ...root.config, blocks: children } });
    }
    updates[item.section.id] = base;
  }
  return { impacts, updates, manualSheets, error: undefined };
}
