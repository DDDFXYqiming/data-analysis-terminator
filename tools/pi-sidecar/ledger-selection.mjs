function plain(value) {
  return Boolean(value) && typeof value === "object" && !Array.isArray(value);
}

function snapshotConfig(snapshot) {
  if (!plain(snapshot) || snapshot.status !== "ready" || snapshot.profileMismatch) {
    return { error: "当前台账草稿尚未读取完整，请打开台账页并确认加载成功后重试。" };
  }
  if (typeof snapshot.text !== "string") return { error: "当前台账草稿缺少可靠快照，请重新打开台账页。" };
  let config;
  try {
    config = JSON.parse(snapshot.text);
  } catch {
    return { error: "当前台账草稿快照无法读取，请重新打开台账页。" };
  }
  if (!plain(config)) return { error: "当前台账草稿快照格式无效。" };
  return { config };
}

export function newLedgerBase(snapshot, key, saved) {
  const read = snapshotConfig(snapshot);
  if (read.error) return read;
  if (!Array.isArray(saved?.ledgers) || saved.ledgers.some(ledger => typeof ledger?.key !== "string")
      || typeof snapshot.revision !== "string" || !/^[a-f0-9]{64}$/.test(snapshot.revision)
      || typeof saved.revision !== "string") {
    return { error: "当前工作簿或保存版本无法核对，没有生成建议。请重新打开台账页。" };
  }
  if (Object.hasOwn(read.config, key) || saved.ledgers.some(ledger => ledger.key.trim() === key)) {
    return { error: `台账「${key}」已存在。新建不能覆盖已有台账；改单表请用 select_ledger_columns，复制追加请用 add_ledger_sheet，整本高级配置请手动编辑。` };
  }
  if (snapshot.revision !== saved.revision) {
    return { error: "台账保存版本已变化。请重新读取或核对当前草稿，再新建台账。" };
  }
  return { baseText: snapshot.text, baseRevision: snapshot.revision };
}

export function ledgerDirectoryLines(snapshot) {
  if (!plain(snapshot)) return ["- 台账草稿未载入。修改现有台账前先打开台账页，不能假设没有台账。"];
  const read = snapshotConfig(snapshot);
  if (read.error) return [`- ${read.error}`];
  const entries = Object.entries(read.config);
  if (!entries.length) return ["- 当前台账草稿：没有台账。"];
  const lines = [`- 当前台账草稿（${snapshot.dirty ? "含未保存改动" : "与磁盘一致"}；只列候选，不含数据行）：`];
  for (const [key, ledger] of entries) {
    if (!plain(ledger)) continue;
    const sheets = Array.isArray(ledger.sheets) ? ledger.sheets : [];
    const directory = sheets.map((sheet, index) => ({
      sheet: plain(sheet) ? String(sheet.sheet_name ?? "") : "",
      index: index + 1,
      rows: plain(sheet) ? String(sheet.rows ?? "") : "",
      columns: plain(sheet) && Array.isArray(sheet.columns)
        ? sheet.columns.filter(plain).map(column => ({ key: String(column.key ?? ""), label: String(column.label ?? "") }))
        : [],
    }));
    lines.push(`  · 台账 ${key}，指标 ${String(ledger.metric ?? "")}：${JSON.stringify(directory)}`);
  }
  lines.push("- 只调整某张已有工作表的列时，用 select_ledger_columns 选择并排列已有列键；程序保留其他表、选项、行来源和标签。propose_ledger 仅用于新建，不能重写整本。");
  lines.push("- 要在已有台账中追加工作表时，可用 add_ledger_sheet 从该台账的一张已有工作表复制结构、另起表名并选择要保留的列。它不能换指标、行来源或创建新台账。");
  return lines;
}

export function selectLedgerColumns(snapshot, params = {}) {
  const read = snapshotConfig(snapshot);
  if (read.error) return { error: read.error };
  const config = read.config;
  const ledgerKey = typeof params?.ledgerKey === "string" ? params.ledgerKey.trim() : "";
  const sheetName = typeof params?.sheetName === "string" ? params.sheetName.trim() : "";
  const keys = Array.isArray(params?.columns) ? params.columns : [];
  if (!ledgerKey) return { error: `缺少台账键名。现有台账：${Object.keys(config).join("、") || "（无）"}。` };
  const ledger = config[ledgerKey];
  if (!plain(ledger) || !Array.isArray(ledger.sheets)) {
    return { error: `找不到台账「${ledgerKey}」。现有台账：${Object.keys(config).join("、") || "（无）"}。` };
  }
  if (!sheetName) {
    return { error: `缺少工作表名。台账「${ledgerKey}」现有：${ledger.sheets.map((s, i) => `第${i + 1}张「${s?.sheet_name ?? ""}」`).join("、")}。` };
  }
  const matches = ledger.sheets.map((sheet, index) => ({ sheet, index })).filter(({ sheet }) => String(sheet?.sheet_name ?? "").trim() === sheetName);
  if (matches.length !== 1) {
    const candidates = matches.map(({ index }) => `第${index + 1}张「${sheetName}」`).join("、");
    return { error: matches.length ? `工作表名「${sheetName}」有多个候选：${candidates}，无法确定要修改哪一张。` : `台账「${ledgerKey}」中找不到工作表「${sheetName}」。现有：${ledger.sheets.map((s, i) => `第${i + 1}张「${s?.sheet_name ?? ""}」`).join("、")}。` };
  }
  const existing = matches[0].sheet;
  const columns = Array.isArray(existing.columns) ? existing.columns.filter(plain) : [];
  const picked = pickedColumns(columns, keys);
  if (picked.error) return { error: `工作表「${sheetName}」${picked.error}` };
  const selected = picked.selected;
  const seen = new Set(selected.map(column => String(column.key).trim()));
  const next = structuredClone(config);
  const before = columns.map(c => String(c.key));
  next[ledgerKey].sheets[matches[0].index].columns = selected;
  const removed = before.filter(key => !seen.has(key));
  const reordered = JSON.stringify(before.filter(key => seen.has(key))) !== JSON.stringify(selected.map(c => String(c.key)));
  if (!removed.length && !reordered) return { error: "所选列和顺序与当前工作表完全一致，没有需要的改动。" };
  return {
    config: next[ledgerKey],
    ledgerKey,
    sheetName,
    before,
    after: selected.map(c => String(c.key)),
    removed,
    reordered,
  };
}

function pickedColumns(columns, keys) {
  if (!keys.length) return { error: `至少要保留一列。现有列：${columns.map(c => `${c.label || c.key}（${c.key}）`).join("、") || "（无）"}。` };
  if (keys.some(key => typeof key !== "string")) return { error: "columns 只能包含已有列键字符串。" };
  const seen = new Set();
  const selected = [];
  const unknown = [];
  for (const raw of keys) {
    const key = raw.trim();
    if (seen.has(key)) return { error: `列键「${key}」重复。每列最多选择一次。` };
    seen.add(key);
    const hit = columns.find(column => String(column.key ?? "").trim() === key);
    if (!hit) unknown.push(key || "（空）");
    else selected.push(structuredClone(hit));
  }
  if (unknown.length) {
    return { error: `没有这些列：${unknown.join("、")}。现有列：${columns.map(c => `${c.label || c.key}（${c.key}）`).join("、")}。` };
  }
  return { selected };
}

export function addLedgerSheet(snapshot, params = {}) {
  const read = snapshotConfig(snapshot);
  if (read.error) return { error: read.error };
  const config = read.config;
  const ledgerKey = typeof params?.ledgerKey === "string" ? params.ledgerKey.trim() : "";
  const ledger = config[ledgerKey];
  if (!ledgerKey || !plain(ledger) || !Array.isArray(ledger.sheets)) {
    return { error: `找不到台账「${ledgerKey}」。现有台账：${Object.keys(config).join("、") || "（无）"}。` };
  }
  const sourceName = typeof params?.sourceSheetName === "string" ? params.sourceSheetName.trim() : "";
  const sourceMatches = ledger.sheets.map((sheet, index) => ({ sheet, index }))
    .filter(({ sheet }) => String(sheet?.sheet_name ?? "").trim() === sourceName);
  if (!sourceName || sourceMatches.length !== 1) {
    return { error: `${sourceName ? `来源工作表「${sourceName}」不能唯一确定。` : "缺少来源工作表名。"}台账「${ledgerKey}」现有：${ledger.sheets.map((s, i) => `第${i + 1}张「${s?.sheet_name ?? ""}」`).join("、")}。` };
  }
  const sheetName = typeof params?.sheetName === "string" ? params.sheetName.trim() : "";
  if (!sheetName) return { error: "请给新工作表起个名字。" };
  if (sheetName.length > 31 || /[\[\]:*?/\\]/.test(sheetName) || /^'|'$/.test(sheetName)) {
    return { error: "工作表名需为 1 到 31 个字符，不能含 : \\ / ? * [ ]，也不能以单引号开头或结尾。" };
  }
  const folded = sheetName.toLocaleLowerCase();
  if (ledger.sheets.some(sheet => String(sheet?.sheet_name ?? "").trim().toLocaleLowerCase() === folded)) {
    return { error: `台账「${ledgerKey}」已有同名工作表「${sheetName}」，请换一个名称。` };
  }
  const source = sourceMatches[0].sheet;
  const columns = Array.isArray(source.columns) ? source.columns.filter(plain) : [];
  let selected = structuredClone(columns);
  if (params.columns != null) {
    if (!Array.isArray(params.columns)) return { error: "columns 必须是已有列键数组。" };
    const picked = pickedColumns(columns, params.columns);
    if (picked.error) return { error: `来源工作表「${sourceName}」${picked.error}` };
    selected = picked.selected;
  }
  const next = structuredClone(ledger);
  const sheet = { ...structuredClone(source), sheet_name: sheetName, columns: selected };
  next.sheets.push(sheet);
  return {
    config: next,
    ledgerKey,
    sourceSheetName: sourceName,
    sheetName,
    rows: String(source.rows ?? ""),
    columns: selected.map(column => String(column.key)),
  };
}
