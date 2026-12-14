
export type RunErrorKind = "data" | "metric" | "model" | "unknown";

export interface RunErrorInfo {
  kind: RunErrorKind;
  /** 用户可读的问题类别 */
  title: string;
  /** 一条修法 */
  hint: string;
}

/** 数据源层：ES 不可达、索引不存在、字段类型不可聚合、请求超限等。 */
const DATA_RE =
  /Fielddata|index_not_found|no such index|illegal_argument|illegal_state|Connection|ECONNREFUSED|10061|Elasticsearch|timed? ?out|Request body size|413|mapper_parsing/i;

/** 模型层：地址、密钥、额度、限流、模型名不对。 */
const MODEL_RE = /LLM|llm_|model|模型|401|403|429|api.?key|quota|额度|上下文|context length/i;

/** 指标配置层：模块名、必填参数、字段引用、依赖顺序。 */
const METRIC_RE = /Metric |Unknown metric|unknown_metric|KeyError|module|模块|字段|param|依赖|yaml|配置/i;

export function classifyRunError(raw: string): RunErrorInfo {
  const text = String(raw ?? "");
  if (DATA_RE.test(text)) {
    return {
      kind: "data",
      title: "数据源问题",
      hint: "检查数据源：Elasticsearch 是否已启动、索引是否存在，日期和聚合字段的类型是否正确。",
    };
  }
  if (MODEL_RE.test(text)) {
    return {
      kind: "model",
      title: "模型调用问题",
      hint: "检查模型设置：服务地址、密钥、额度和超时是否正常，或先在设置里换一个可用模型。",
    };
  }
  if (METRIC_RE.test(text)) {
    return {
      kind: "metric",
      title: "指标配置问题",
      hint: "检查指标配置：模块名、必填参数和字段引用是否正确，可先用「试跑」定位是哪个指标。",
    };
  }
  return {
    kind: "unknown",
    title: "运行失败",
    hint: "原因未能归类。展开下面的原始信息查看，或把这段发给维护者。",
  };
}
