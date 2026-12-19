import type { Block } from "./types";

export type TransferRequest = {
  source: string;
  block: string;
  destination: string;
  mode: "move" | "copy";
  atStart: boolean;
};
export type TransferSection = { id: string; chapter: string; title: string; blocks: Block[] };

type Config = Record<string, unknown>;
const asRecords = (value: unknown): Config[] => Array.isArray(value)
  ? value.filter((item): item is Config => !!item && typeof item === "object" && !Array.isArray(item))
  : [];

const tableKinds = new Set(["table", "stats", "matrix", "count", "ranked", "pairs", "pairs_long", "fields", "filters", "catalog"]);
// Keep the chapter-local configured-title rules aligned with render/finding_references.py.
const token = /\{\{(table|figure)_(?:ref|no)\s*:\s*([^{}]+?)\s*\}\}|\{(table|figure)_(?:ref|no)\s*:\s*([^{}]+?)\s*\}/g;
const key = (chapter: string, kind: string, title: string) => JSON.stringify([chapter, kind, title]);

function referenceGraph(sections: TransferSection[], identify: (block: Block) => string) {
  const targets = new Map<string, string[]>();
  const refs: { id: string; section: string; title: string; kind: string; targetKey: string }[] = [];
  function visit(config: Config, type: string, section: TransferSection, id: string) {
    if (config.ledger_only) return;
    if (type === "row") {
      asRecords(config.blocks).forEach((child, i) => visit(child, String(child.type || "table"), section, id + "/" + i));
      return;
    }
    const title = typeof config.title === "string" ? config.title : "";
    if (title && (type === "chart" || tableKinds.has(type))) {
      const k = key(section.chapter, type === "chart" || config.kind === "figure" ? "figure" : "table", title);
      targets.set(k, [...(targets.get(k) ?? []), id]);
    }
    const text = ["text", "template", "scope"].includes(type) ?
      [config.text || (type === "scope" ? config.empty_text : "")] :
      type === "findings" ? asRecords(config.items).map(item => item.text) : [];
    text.forEach((value, i) => {
      if (typeof value !== "string") return;
      for (const match of value.matchAll(token)) {
        const kind = match[1] || match[3];
        const title = match[2] || match[4];
        refs.push({ id: id + "/" + i + "/" + match.index, section: section.title, kind, title, targetKey: key(section.chapter, kind, title) });
      }
    });
  }
  for (const section of sections)
    for (const block of section.blocks) visit(block.config, block.type, section, identify(block));
  return refs.map(ref => ({ ...ref, targets: targets.get(ref.targetKey) ?? [] }));
}

function walkSheets(config: Config, type: string, visit: (config: Config) => void) {
  if (type === "row") {
    for (const child of asRecords(config.blocks)) walkSheets(child, String(child.type || "table"), visit);
  } else if (config.ledger_only && typeof config.ledger_sheet === "string" && config.ledger_sheet.trim()) visit(config);
}

export function routedLedgerSheets(block: Block): string[] {
  const sheets: string[] = [];
  walkSheets(block.config, block.type, config => sheets.push(String(config.ledger_sheet)));
  return sheets;
}

export function planBlockTransfer(
  sections: TransferSection[],
  request: TransferRequest,
  identify: (block: Block) => string,
  reservedSheetNames: string[] = [],
): { error: string } | { transferred: Block; index: number; updates: Record<string, Block[]>; newSheets: string[] } {
  const source = sections.find(section => section.id === request.source);
  const destination = sections.find(section => section.id === request.destination);
  const block = source?.blocks.find(item => identify(item) === request.block);
  if (!source || !destination || !block || source === destination)
    return { error: "内容块或目标小节已变化，请关闭后重新选择" };

  const copy = request.mode === "copy";
  const transferred = copy ? { ...block, config: structuredClone(block.config) } : block;
  const newSheets: string[] = [];
  if (copy) {
    const normalize = (name: string) => name.slice(0, 31).toLowerCase();
    const taken = new Set([...reservedSheetNames,
      ...sections.flatMap(section => section.blocks.flatMap(routedLedgerSheets))].map(normalize));
    walkSheets(transferred.config, transferred.type, config => {
      const stem = String(config.ledger_sheet).replace(/[\\/?*:[\]']/g, "").trim() || "台账";
      let name = "";
      for (let i = 1; ; i++) {
        const suffix = i === 1 ? "（副本）" : `（副本${i}）`;
        name = stem.slice(0, 31 - suffix.length) + suffix;
        if (!taken.has(normalize(name))) break;
      }
      taken.add(normalize(name));
      config.ledger_sheet = name;
      newSheets.push(name);
    });
  }
  const index = request.atStart ? 0 : destination.blocks.length;
  const next = destination.blocks.slice();
  next.splice(index, 0, transferred);
  const updates: Record<string, Block[]> = { [destination.id]: next };
  if (!copy) updates[source.id] = source.blocks.filter(item => item !== block);

  const affected = sections.filter(section => section.chapter === source.chapter || section.chapter === destination.chapter);
  const before = new Map(referenceGraph(affected, identify).map(ref => [ref.id, ref]));
  const after = referenceGraph(affected.map(section => ({ ...section, blocks: updates[section.id] ?? section.blocks })), identify);
  const copyId = copy ? identify(transferred) : "";
  const origin = (id: string) => copyId && (id === copyId || id.startsWith(copyId + "/"))
    ? request.block + id.slice(copyId.length) : id;
  for (const ref of after) {
    const prior = before.get(origin(ref.id));
    const newReference = origin(ref.id) !== ref.id;
    const kind = ref.kind === "figure" ? "图" : "表";
    const context = `「${ref.section}」对${kind}「${ref.title}」的编号引用`;
    if (!ref.targets.length && (newReference || prior?.targets.length))
      return { error: `${context}会失效。编号引用只在同一章节中生效，请先修改引用或选择同章小节。` };
    if (ref.targets.length > 1 && (newReference || (prior?.targets.length ?? 0) < ref.targets.length))
      return { error: `${context}会遇到同名图表。请先使用唯一标题并更新引用。` };
    if (ref.targets.length === 1 && prior?.targets.length === 1 && prior.targets[0] !== origin(ref.targets[0]))
      return { error: `${context}会指向另一块同名内容。请先核对并更新引用。` };
  }
  return { transferred, index, updates, newSheets };
}
