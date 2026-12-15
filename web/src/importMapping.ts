/**
 * #50：表头映射表按「需不需要人确认」拆两组。
 *
 * - 有推荐值的行（列名同名 / 别名 / 写法不同）默认已按推荐选好 → 折叠，不必逐行过目；
 * - 其余行（没对上、有冲突、被用户手动改过）→ 摆到前面请人确认。
 *
 * 纯函数，不碰 DOM，方便 `web/test/import-mapping.test.mjs` 直接跑。
 */

export type MappingRow = {
  source: string;
  target: string;
  status: string;
  candidates: string[];
  required: boolean;
  samples?: string[];
  sampleType?: string;
};

export type SplitMapping = {
  /** 要人确认的行：未对应、有冲突、或用户手动改过 */
  needsConfirm: MappingRow[];
  /** 已按推荐选好的行：默认折叠 */
  autoMatched: MappingRow[];
};

/** 目标字段被多列认领时，记入 duplicates 集合（和 ImportDataModal 里原逻辑一致）。 */
export function duplicateTargets(overrides: Record<string, string>): Set<string> {
  const claimed = new Set<string>();
  const duplicates = new Set<string>();
  for (const target of Object.values(overrides)) {
    if (!target) continue;
    if (claimed.has(target)) duplicates.add(target);
    claimed.add(target);
  }
  return duplicates;
}

export function splitMappingRows(
  rows: MappingRow[] | undefined,
  overrides: Record<string, string>,
): SplitMapping {
  const duplicates = duplicateTargets(overrides);
  const needsConfirm: MappingRow[] = [];
  const autoMatched: MappingRow[] = [];
  for (const row of rows ?? []) {
    const chosen = overrides[row.source] ?? "";
    const conflict = Boolean(chosen) && duplicates.has(chosen);
    const manual = chosen !== row.target;
    if (!chosen || conflict || row.status === "ambiguous" || manual) needsConfirm.push(row);
    else autoMatched.push(row);
  }
  return { needsConfirm, autoMatched };
}
