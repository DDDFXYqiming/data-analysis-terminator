/** Local, bounded OOXML inspection. Nothing from this file is sent to any endpoint. */
import JSZip from "jszip";

export type HeaderCell = { position: string; label: string };
export interface HeaderSource {
  sheets: string[];
  header(sheet: string, row: number): Promise<HeaderCell[]>;
}
// JSZip exposes this browser stream but its types only declare nodeStream.
interface BrowserZipStream {
  on(event:"data", action:(data:Uint8Array)=>void): BrowserZipStream;
  on(event:"error", action:(error:unknown)=>void): BrowserZipStream;
  on(event:"end", action:()=>void): BrowserZipStream;
  pause(): void;
  resume(): void;
}
const MiB = 1024 * 1024;
const children = (doc: Document | Element, key: string) => Array.from(doc.getElementsByTagNameNS("*", key));
const direct = (node: Element, key: string) => Array.from(node.children).filter(item => item.localName === key);
const hidden = (element: Element) => ["1", "true"].includes(element.getAttribute("hidden") ?? "");
const columnNumber = (name: string) => Array.from(name).reduce((i, ch) => i * 26 + ch.charCodeAt(0) - 64, 0);

export async function readHeaderWorkbook(file: File): Promise<HeaderSource> {
  if (!/\.xlsx$/i.test(file.name) || file.size > 8 * MiB) throw new Error("请选择不超过 8 MB 的 .xlsx 表头工作簿");
  const zip = await JSZip.loadAsync(await file.arrayBuffer());
  if (Object.keys(zip.files).length > 600) throw new Error("工作簿包结构超出安全读取上限");
  let expanded = 0;
  async function xml(path: string, max = 2 * MiB) {
    const entry = zip.file(path);
    if (!entry) throw new Error("工作簿部件缺失");
    const bytes = await new Promise<Uint8Array[]>((resolve, reject) => {
      let size = 0;
      const parts: Uint8Array[] = [];
      const stream = (entry as typeof entry & {internalStream(type:"uint8array"):BrowserZipStream}).internalStream("uint8array");
      stream.on("data", data => {
        size += data.byteLength;
        expanded += data.byteLength;
        if (size > max || expanded > 24 * MiB) {
          stream.pause();
          reject(new Error("工作簿解压总量或单个部件超出读取上限"));
        } else parts.push(data);
      }).on("error", reject).on("end", () => resolve(parts)).resume();
    });
    const decoder = new TextDecoder("utf-8", { fatal: true });
    const text = bytes.map(part => decoder.decode(part, {stream: true})).join("") + decoder.decode();
    if (/<!DOCTYPE/i.test(text)) throw new Error("工作簿 XML 声明不受支持");
    const doc = new DOMParser().parseFromString(text, "application/xml");
    if (doc.getElementsByTagName("parsererror").length) throw new Error("工作簿 XML 读取失败");
    return doc;
  }
  const book = await xml("xl/workbook.xml");
  const rels = await xml("xl/_rels/workbook.xml.rels");
  const names = children(book, "sheet");
  if (names.length > 100) throw new Error("最多读取 100 张工作表的工作簿");
  const paths = new Map<string,string>();
  for (const sheet of names) {
    const state = sheet.getAttribute("state");
    if (state && state !== "visible") continue;
    const name = sheet.getAttribute("name") ?? "";
    const id = Array.from(sheet.attributes).find(attr => attr.prefix && attr.localName === "id")?.value;
    if (!name || paths.has(name) || !id) continue;
    const rel = children(rels, "Relationship").find(node => node.getAttribute("Id") === id);
    const target = rel?.getAttribute("Target") ?? "";
    if (rel?.getAttribute("TargetMode") === "External" || !rel?.getAttribute("Type")?.endsWith("/worksheet")) continue;
    if (!/^(?:\/xl\/)?worksheets\/[A-Za-z0-9_.-]+\.xml$/.test(target)) continue;
    paths.set(name, target.startsWith("/") ? target.slice(1) : "xl/" + target);
  }
  if (!paths.size) throw new Error("没有可读的可见工作表");
  let strings: Promise<Element[]> | undefined;
  const cache = new Map<string, HeaderCell[]>();
  async function header(sheet: string, row: number) {
    const path = paths.get(sheet);
    if (!path || !Number.isInteger(row) || row < 1 || row > 30) throw new Error("请选择可见工作表和第 1 至 30 行");
    const key = JSON.stringify([sheet,row]);
    if (cache.has(key)) return cache.get(key)!;
    const doc = await xml(path);
    const data = children(doc, "sheetData")[0];
    const line = data && direct(data, "row").find(item => item.getAttribute("r") === String(row));
    if (!line || hidden(line)) return [];
    const cells = direct(line, "c");
    if (cells.length > 128) throw new Error("指定表头超过 128 列");
    const invisible = children(doc, "col").filter(hidden).map(item =>
      [Number(item.getAttribute("min")), Number(item.getAttribute("max"))]);
    const spans = children(doc,"mergeCell").map(item => item.getAttribute("ref") ?? "").flatMap(ref => {
      const m = /^([A-Z]+)(\d+):([A-Z]+)(\d+)$/.exec(ref);
      return m && m[1] !== m[3] && +m[2] <= row && row <= +m[4] ? [[columnNumber(m[1]), columnNumber(m[3])]] : [];
    });
    const result: HeaderCell[] = [];
    for (const cell of cells) {
      const ref = cell.getAttribute("r") ?? "", type = cell.getAttribute("t");
      const match = /^([A-Z]{1,3})([1-9][0-9]*)$/.exec(ref);
      if (!match || +match[2] !== row || direct(cell,"f").length || !["s","inlineStr"].includes(type ?? "")) continue;
      const col = columnNumber(match[1]);
      if (invisible.some(([start, end]) => start <= col && col <= end) ||
          spans.some(([start,end]) => start <= col && col <= end)) continue;
      let value: Element | undefined;
      if (type === "s") {
        const index = direct(cell,"v")[0]?.textContent ?? "";
        if (!/^\d{1,7}$/.test(index) || !zip.file("xl/sharedStrings.xml")) continue;
        strings ??= xml("xl/sharedStrings.xml", 4 * MiB).then(table => children(table,"si"));
        value = (await strings)[+index];
      } else value = direct(cell,"is")[0];
      const label = value && children(value,"t").filter(node => node.parentElement?.localName !== "rPh")
        .map(t => t.textContent ?? "").join("").trim();
      if (label && label.length <= 160 && !/[\x00-\x1f]/.test(label)) result.push({position:match[1],label});
    }
    result.sort((a,b) => columnNumber(a.position) - columnNumber(b.position));
    if (new Set(result.map(col => col.position)).size !== result.length) throw new Error("工作表包含重复列坐标");
    cache.set(key,result);
    return result;
  }
  return { sheets:[...paths.keys()], header };
}
