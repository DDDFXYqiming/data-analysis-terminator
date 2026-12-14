export function LLMPreviewScope({
  scope,
  reason,
}: {
  scope?: {
    model?: string | null;
    llmCalls?: number | null;
    items?: Array<{
      id?: string | null;
      module?: string | null;
      role?: string | null;
      requiresLLM?: boolean | null;
    }> | null;
    complete?: boolean | null;
  } | null;
  reason?: string | null;
}) {
  const items = scope?.items ?? [];
  const roleText = (role?: string | null) => {
    if (role === "target") return "本次";
    if (role === "upstream") return "上游";
    return "配置里找不到";
  };

  return (
    <div className="llm-preview-scope">
      {scope?.complete === false ? (
        <p className="llm-scope-warn">
          试跑范围不完整，无法确认。补齐缺失的上游指标后再试。
        </p>
      ) : (
        <p>确认仅对本次试跑有效，可能产生模型用量。</p>
      )}
      <p className="llm-scope-note">
        {scope?.model ? `模型为 ${scope.model}` : "模型未指定"}。
        {scope?.llmCalls != null
          ? `有 ${scope.llmCalls} 个指标可能使用模型，每个指标可能发起多次请求。`
          : reason}
      </p>
      {items.length > 0 && (
        <table className="llm-scope-table">
          <thead>
            <tr>
              <th>指标</th>
              <th>模块</th>
              <th>角色</th>
              <th>可能使用模型</th>
            </tr>
          </thead>
          <tbody>
            {items.map((item, index) => (
              <tr key={`${item.id || "item"}-${index}`}>
                <td>{item.id || "—"}</td>
                <td>{item.module || "—"}</td>
                <td>{roleText(item.role)}</td>
                <td>
                  {item.requiresLLM === true
                    ? "是"
                    : item.requiresLLM === false
                      ? "否"
                      : "未知"}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <p className="llm-scope-foot">
        试跑只执行这些指标，不生成整份报告、不保存草稿、不导出文件。
      </p>
    </div>
  );
}
