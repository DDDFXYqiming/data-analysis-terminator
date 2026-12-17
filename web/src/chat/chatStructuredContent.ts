import { csvParseRows } from "d3-dsv";

type Language = "json" | "yaml" | "csv";
type Node = {type: string; lang?: string | null; value?: string; children?: Node[]};
const maxSize = 60_000;
const headerName = /^[\p{L}_][\p{L}\p{N}_. %/-]{0,31}$/u;
const scalar = /^(?:-?\d+(?:\.\d+)?%?|true|false|null|\d{4}-\d{2}-\d{2})$/i;

export function chatCsv(text: string): string[][] | undefined {
  if (text.length >= maxSize) return;
  const [headers,...rows] = csvParseRows(text);
  if (headers?.length && headers.length <= 50 && rows.length <= 250 &&
      rows.every(row => row.length === headers.length)) return [headers,...rows];
}

// Identify narrow, common structures to choose a highlighter, not to evaluate YAML.
function isYaml(text: string, fenced: boolean): boolean {
  let entries = 0, nested = false, typed = false, document = false;
  const lines = text.split(/\r?\n/);
  if (lines.length > 500) return false;
  for (const [i,line] of lines.entries()) {
    if (!line.trim() || /^ *#/.test(line)) continue;
    if ((i === 0 && line === "---") || (i === lines.length - 1 && line === "...")) {
      document = true;
      continue;
    }
    const match = /^( *)(- )?([\p{L}_][\p{L}\p{N}_. -]{0,31}):(?: +(.+)|)$/u.exec(line);
    if (match) {
      entries++;
      nested ||= Boolean(match[1] || match[2]);
      typed ||= scalar.test(match[4]?.trim() ?? "");
      continue;
    }
    if (entries && /^ +-[ \t]+[^\s]/.test(line)) {
      nested = true;
      continue;
    }
    return false;
  }
  return entries >= 2 && (fenced || document || (nested && typed));
}

function infer(text: string, fenced: boolean): Language | undefined {
  if (text.length >= maxSize) return;
  const trimmed = text.trim();
  if (/^[\[{]/.test(trimmed) && /[}\]]$/.test(trimmed)) {
    try {
      JSON.parse(trimmed);
      return "json";
    } catch { /* An unfinished or ambiguous block stays as written. */ }
  }
  if (isYaml(trimmed, fenced)) return "yaml";
  // Require a rectangular header and evidence of tabular values in a bare reply.
  if (!trimmed.includes(",") || !trimmed.includes("\n")) return;
  const csv = chatCsv(trimmed);
  if (!csv) return;
  const [headers,...rows] = csv;
  if (headers.length > 1 && rows.length > 0 && new Set(headers).size === headers.length &&
      headers.every(header => headerName.test(header)) &&
      (fenced || rows.some(row => row.some(cell => scalar.test(cell))))) return "csv";
}

export function remarkStructuredContent({enabled = true}: {enabled?: boolean} = {}) {
  return (root: Node, file: {value?: unknown}) => {
    if (!enabled) return;
    if (typeof file.value === "string") {
      const lang = infer(file.value, false);
      if (lang) {
        root.children = [{type: "code", lang, value: file.value.replace(/\r?\n$/, "")}];
        return;
      }
    }
    const stack: Node[] = [root];
    let remaining = 16;
    while (stack.length && remaining) {
      const node = stack.pop()!;
      if (node.type === "code" && !node.lang && node.value) {
        remaining--;
        const lang = infer(node.value, true);
        if (lang) node.lang = lang;
      } else if (node.children) {
        for (let i = node.children.length - 1; i >= 0; i--) stack.push(node.children[i]);
      }
    }
  };
}
