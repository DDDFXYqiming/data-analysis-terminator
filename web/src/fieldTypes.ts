export const fieldTypes = [
  { value: "string", label: "文本" },
  { value: "keyword", label: "文本·精确匹配" },
  { value: "text", label: "文本·分词" },
  { value: "number", label: "数值" },
  { value: "integer", label: "整数" },
  { value: "float", label: "浮点数" },
  { value: "datetime", label: "日期" },
  { value: "date", label: "日期·仅日期" },
  { value: "boolean", label: "是/否" },
  { value: "string_list", label: "文本列表" },
];

export function matchesFieldType(actual: string, declared?: unknown): boolean {
  const date = actual === "date" || actual === "datetime";
  if (declared === "datetime") return date;
  if (declared === "boolean") return actual === "boolean";
  if (declared === "not_datetime") return !date;
  if (declared === "numeric") return ["number", "integer", "float", "double", "long", "short", "byte", "scaled_float", "half_float", "unsigned_long"].includes(actual);
  return true;
}
