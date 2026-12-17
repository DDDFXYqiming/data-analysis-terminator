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
  needsConfirm: MappingRow[];
  autoMatched: MappingRow[];
};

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
