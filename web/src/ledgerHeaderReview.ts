import type { Ledger } from "./api";
import type { components } from "./api-types.gen";

type Preview = components["schemas"]["SheetPreview"];
const marker = "__localHeaderReview";

export function headerReviewMarker(ledger: Ledger): string | undefined {
  const token = ledger.options[marker];
  return typeof token === "string" && /^[a-f0-9]{32}$/.test(token) ? token : undefined;
}

export function attachHeaderReview(ledgers: Ledger[], token: string): Ledger[] {
  return ledgers.map(ledger => ({ ...ledger, options:{ ...ledger.options, [marker]:token } }));
}

/** A short-lived marker is allowed in recovered drafts only, never in formal configuration. */
export function ledgerOptionsForSave(options: Ledger["options"]) {
  const { [marker]:_, ...formal } = options;
  return formal;
}

export function headerProofs(ledgers: Ledger[]) {
  const proofs = new Map<string,string[]>();
  for (const ledger of ledgers) {
    const token = headerReviewMarker(ledger);
    if (token) proofs.set(token, [...proofs.get(token) ?? [], ledger.key]);
  }
  return [...proofs].map(([token,keys]) => ({token,keys}));
}

export function headerScopeMessage(sheet: Preview) {
  const scope = sheet.exportScope;
  if (sheet.error) return sheet.error;
  if (sheet.mock) return "示例数据不能作为批建依据";
  if (!scope || scope.returned === null) return "已选结果集没有返回，不能当作空表";
  if (sheet.columnError) return "结果中缺少已配置的列键，须改绑";
  if (scope.filtered === 0) {
    if (scope.upstream === "declared") return "已选范围确实为空（按指标声明的统计口径）；无数据行可核对值";
    return scope.upstream === "limited" ? "已返回部分无命中；上游只返部分，不能断言为空"
      : "当前已返回行中无命中；上游范围未知，不能断言为空";
  }
  return scope.upstream === "limited" ? "上游只返部分，不代表业务全量" :
    scope.upstream === "unknown" ? "上游覆盖未知，不代表业务全量" : "源指标声明结果完整，仍受统计口径限制";
}
