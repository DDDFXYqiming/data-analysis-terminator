export function rejected(text, extra = {}) {
  return {
    content: [{ type: "text", text }],
    details: { ...extra, rejected: String(text || "").slice(0, 300) },
  };
}

export function needProfile(doing) {
  return {
    content: [
      {
        type: "text",
        text:
          `现在还没有选中方案，所以没法${doing}。\n` +
          "**这不是错误**，只是这条工具需要先有方案。它和其它同类工具现在都用不了，" +
          "换个同类工具再试也是一样的结果。\n" +
          "此刻能做的是**设计**：用 `list_modules` 看有哪些模块、" +
          "`check_metric_plan` 校验一套指标设计、`preview_profile_plan` " +
          "把设计展开成完整方案草稿（含字段、章节、指标）。" +
          "设计可以完全离线完成，不用先建方案。\n" +
          "设计定下来之后，请用户在界面点「新建方案」提交 —— 保存要由用户明确做。",
      },
    ],
    details: { needsProfile: true },
  };
}

export function unsentOp() {
  return {
    content: [{ type: "text", text: "当前没有可用的编辑器流，提案未发送，草稿未修改" }],
    details: { applied: false },
  };
}
