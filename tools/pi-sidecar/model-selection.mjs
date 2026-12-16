export const MODEL_SELECTION_PROTOCOL = 2;

export class ModelSelectionError extends Error {}

export function resolveModel(body, defaultProvider, defaultModelId) {
  const selected = String(body.model ?? "").trim();
  if (!selected) {
    return {
      provider: defaultProvider,
      modelId: defaultModelId,
      key: `${defaultProvider}/${defaultModelId}`,
    };
  }
  const slash = selected.indexOf("/");
  if (slash <= 0 || slash === selected.length - 1) {
    throw new ModelSelectionError("对话模型标识需包含服务商前缀，例如 provider/model。没有改用其他模型。");
  }
  return {
    provider: selected.slice(0, slash),
    modelId: selected.slice(slash + 1),
    key: selected,
  };
}
