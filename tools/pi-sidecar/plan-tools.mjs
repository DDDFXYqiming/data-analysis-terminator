import { extendPlan } from "./plan-extension.mjs";
import { apiPost } from "./dat-api.mjs";
import { rejected } from "./tool-results.mjs";

const schema = {
  profilePlan: {
    type: "object",
    properties: {
      name: { type: "string", description: "新方案名（小写字母/数字/下划线/连字符，2-49 位，不能以数字或连字符开头）" },
      title: { type: "string", description: "报告标题，留空用名字" },
      fields: {
        type: "array",
        description: "字段池每项 {name,type,role,alias}，alias 是来源表头，type 可选 string、keyword、text、number、integer、float、datetime、date、boolean、string_list，role 是 display 或 calculate",
        items: { type: "object", additionalProperties: true },
      },
      metrics: {
        type: "array",
        description: "指标设计：每项至少 {id, module}，可带 inputs / 参数",
        items: { type: "object", additionalProperties: true },
      },
      chapters: {
        type: "array",
        description: "number 必须为整数，每章 {id, number, title, sections:[{id, title, renderer, metrics:[指标id]}]}",
        items: { type: "object", additionalProperties: true },
      },
      sections: {
        type: "object",
        description: "小节内容块：键是小节 id，值 {blocks:[...]}。terms_distribution 的 items 列用 key、count、share_pct",
        additionalProperties: true,
      },
    },
    required: ["name", "fields", "metrics", "chapters", "sections"],
    additionalProperties: false,
  },
  metricPlan: {
    type: "object",
    properties: {
      metrics: {
        type: "array",
        description:
          "要校验的指标定义数组。每项至少 {id, module}，可带 inputs / 参数 / required_fields。",
        items: { type: "object", additionalProperties: true },
      },
      fields: {
        type: "array",
        description:
          "方案已有的字段名。给了就顺带校验指标里引用的字段在不在；不给就跳过字段校验。",
        items: { type: "string" },
      },
      fieldTypes: {
        type: "object",
        description:
          "字段名 → 类型（如 {\"loan_date\":\"date\",\"branch_name\":\"keyword\"}）。" +
          "给了就顺带校验类型冲突 —— 比如把 keyword 列配给 date_histogram 的 field、" +
          "把日期列配给 terms_distribution 的分组字段。不给就跳过类型校验。",
        additionalProperties: { type: "string" },
      },
    },
    required: ["metrics"],
    additionalProperties: false,
  },
};

export function registerPlanTools(pi, { profileRef, draftRef, emitOp }) {
  pi.registerTool({
    name: "check_metric_plan",
    executionMode: "parallel",
    label: "校验指标设计",
    description:
      "在**真的建指标之前**校验一组指标定义：模块在不在、参数名对不对、上游依赖能不能连上、" +
      "有没有绕成环、引用的字段在不在字段池里、字段类型对不对得上模块要求。" +
      "想「用这几个模块搭一份新方案」时**先调这个**，把 findings 一条条改掉再落地 —— " +
      "不先校验的话，错误会报在离配置很远的地方（Unknown metric module / KeyError），" +
      "用户拿到一份看着完整、跑起来全空的配置。",
    parameters: schema.metricPlan,
    execute: async (_id, params) => {
      let result;
      try {
        result = await apiPost("/api/metrics/plan-check", {
          metrics: params?.metrics ?? [],
          ...(Array.isArray(params?.fields) ? { fields: params.fields } : {}),
          ...(params?.fieldTypes && typeof params.fieldTypes === "object" && !Array.isArray(params.fieldTypes)
            ? { fieldTypes: params.fieldTypes }
            : {}),
        }, profileRef.signal);
      } catch (exc) {
        return {
          content: [{ type: "text", text: `校验失败：${exc.message}` }],
          details: { ok: false, rejected: true },
        };
      }
      const findings = result?.findings ?? [];
      if (!findings.length) {
        return {
          content: [{
            type: "text",
            text: `校验通过：${result?.metric_count ?? 0} 个指标，执行顺序 ${(result?.order ?? []).join(" -> ") || "（无依赖）"}`,
          }],
          details: { ok: true },
        };
      }
      const lines = findings.map((f, i) => {
        const at = [f.metric, f.where].filter(Boolean).join(".");
        return `${i + 1}. [${f.kind}] ${at ? at + " —— " : ""}${f.hint}`;
      });
      return {
        content: [{
          type: "text",
          text: `校验未通过（${findings.length} 处）：\n${lines.join("\n")}`,
        }],
        details: { ok: false, count: findings.length, rejected: true },
      };
    },
  });

  async function previewPlan(_id, params) {
    if (draftRef.cardTurn?.questionAsked) return rejected("已请用户核对口径，等待其明确回复后再送审。");
    if (draftRef.sent) return rejected("本轮已有一份方案送审，请等用户处理后继续");
    const result = await apiPost("/api/profiles/plan-check", params, profileRef.signal);
    if (!result.ok) {
      const text = result.findings.map(f => [f.where, f.hint].filter(Boolean).join("：")).join("\n");
      return rejected(text);
    }
    if (draftRef.sent || profileRef.signal?.aborted) return rejected("已送审或本轮已结束，未重复提交");
    const { name, title, fields, metrics, chapters, sections, section_count: secCount } = result;
    const outPlan = draftRef.plan
      ? { ...params, fields: [...draftRef.plan.fields, ...fields.slice(draftRef.plan.fields.length)] }
      : { name, title, fields, metrics, chapters, sections };
    const sent = emitOp({
      stepId: _id,
      kind: "profilePlan",
      plan: outPlan,
      summary: `${name}：${chapters.length} 章 ${secCount} 节 / ${metrics.length} 个指标`,
    });
    if (sent) draftRef.sent = true;
    return {
      content: [{
        type: "text",
        text: `设计通过：方案 ${name}，${chapters.length} 章 ${secCount} 节，` +
          `${metrics.length} 个指标。` +
          (sent
            ? "方案已放进界面的待审面板，用户可以逐项改，点「确认创建」才落盘。"
            : "当前没有编辑器流，方案未发送，草稿未修改。"),
      }],
      details: { ok: true, chapters: chapters.length, sections: secCount, metrics: metrics.length, sent },
    };
  }

  pi.registerTool({
    name: "extend_profile_plan",
    executionMode: "sequential",
    label: "补充待审方案",
    description: "仅追加本轮新增内容，原有字段、指标、章节和小节自动保留。新增整章用 chapters，向原章加小节用 appendSections。每个新小节都要有 sections 对应的 blocks；引用已有指标不要再次定义。整份方案校验通过后仅送审一次，不创建方案。",
    parameters: {
      type: "object",
      additionalProperties: false,
      properties: {
        fields: schema.profilePlan.properties.fields,
        metrics: schema.profilePlan.properties.metrics,
        chapters: schema.profilePlan.properties.chapters,
        sections: schema.profilePlan.properties.sections,
        appendSections: {
          type: "array",
          description: "在已有章节尾部增加小节，每项 {chapterId, section:{id,title,renderer,metrics:[指标id]}}",
          items: {
            type: "object", additionalProperties: false, required: ["chapterId", "section"],
            properties: { chapterId: { type: "string" }, section: { type: "object", additionalProperties: true } },
          },
        },
      },
    },
    execute: async (id, params) => {
      if (!draftRef.plan) return rejected("没有可补充的方案，请从待审窗口选择继续设计");
      let merged;
      try {
        merged = extendPlan(draftRef.plan, params);
      } catch (error) {
        return rejected(error.message);
      }
      return previewPlan(id, merged);
    },
  });

  pi.registerTool({
    name: "preview_profile_plan",
    executionMode: "sequential",
    label: "预览新建方案",
    description:
      "把「要建的新方案」整套设计**先过一遍**，通过了就把整套设计交给界面（新建方案窗预填）。" +
      "校验规则和真正创建时**完全一样**（同一个后端校验器）：名称能不能用/重名、字段类型与别名、" +
      "章节不能为空、每节的 renderer、小节和块绑定的指标。**它不创建任何东西** —— " +
      "真正创建由用户在窗口里点确认（issue #260 要求「正式创建由用户明确提交」）。" +
      "用法：用户说「帮我建一份 XX 报告」时，先用自然语言把设计聊清楚（要哪几章、每章看什么），再调这个。" +
      "口径要**集中一次问清**（统计范围/时间窗/分组维度/指标口径），不要一轮问一个；" +
      "**没有真实数据就不要编数字**，也不要写死「上月 12345」这类结论 —— 只给结构和指标，数值由跑数产出。",
    parameters: schema.profilePlan,
    execute: async (_id, params) => {
      if (draftRef.plan) return rejected("已有待审方案，只能通过 extend_profile_plan 追加内容");
      return previewPlan(_id, params);
    },
  });
}
