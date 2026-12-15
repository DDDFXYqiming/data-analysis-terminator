/**
 * #29 台账列键 → 默认中文显示名。
 *
 * 列定义的「对应字段」是数据里的键名（count / share_pct / mom_pct 这种），
 * 用户看不懂，又要在「显示名称」里手填一遍。这里给常见键配一份中文默认名：
 * 勾选字段时直接用它当显示名称，还没填的行把它当占位提示。
 *
 * 只收录确定含义的键；不认识的键原样回退，不编名字。
 */
export const COLUMN_KEY_LABELS: Record<string, string> = {
  key: "名称",
  name: "名称",
  label: "名称",
  count: "数量",
  doc_count: "数量",
  total: "合计",
  value: "数值",
  share_pct: "占比(%)",
  share_hit_pct: "占已识别主题(%)",
  mom_pct: "环比(%)",
  month: "月份",
  rank: "排名",
};

/** 已知键取中文名；未知键回退到 fallback（默认是键本身）。 */
export function columnLabelFor(key: string, fallback?: string): string {
  const trimmed = key.trim();
  return COLUMN_KEY_LABELS[trimmed] ?? fallback ?? trimmed;
}
