import { catalogPage, CatalogQueryError } from "./catalog-query.mjs";
import { randomBytes } from "node:crypto";
import { queryStructure, totalText } from "./structure-query.mjs";
import { needProfile, rejected } from "./tool-results.mjs";
import { DESIGN_CARD_EVENT } from "./design-cards.mjs";

const CATALOG_CURSOR_SECRET = randomBytes(32);

const schema = {
  metricCatalog: {
    type: "object",
    properties: {
      query: { type: "string", maxLength: 120, description: "按指标 id、名称、别名或模块筛选，不区分大小写" },
      cursor: { type: "string", maxLength: 1024, description: "上一页返回的 nextCursor，原样传回；不能改查询条件或方案" },
      limit: { type: "integer", minimum: 1, maximum: 50, description: "每页数量，默认 20，最多 50" },
    },
    additionalProperties: false,
  },
  moduleCatalog: {
    type: "object",
    properties: {
      query: { type: "string", maxLength: 120, description: "按模块名或别名筛选候选，不区分大小写" },
      module: { type: "string", maxLength: 120, description: "已知精确模块名时读取完整参数、输出字段和形状，不与 query/cursor 同用" },
      cursor: { type: "string", maxLength: 1024, description: "上一页返回的 nextCursor，原样传回" },
      limit: { type: "integer", minimum: 1, maximum: 50, description: "每页数量，默认 20，最多 50" },
    },
    additionalProperties: false,
  },
  metricId: {
    type: "object",
    properties: { metricId: { type: "string", description: "指标 id" } },
    required: ["metricId"],
    additionalProperties: false,
  },
  sectionId: {
    type: "object",
    properties: {
      sectionId: { type: "string", description: "精确定位小节 id；标题相同不能替代" },
      sectionTitle: { type: "string", description: "按小节标题定位；重名返回候选，不猜唯一" },
      chapterId: { type: "string", description: "限定章节 id" },
      chapterTitle: { type: "string", description: "按章节标题限定" },
      blockType: { type: "string", description: "只返回指定类型的内容块，如 chart、table" },
      metric: { type: "string", description: "只返回绑定该指标的块" },
      offset: { type: "integer", minimum: 0, maximum: 100000, description: "分页偏移，默认 0" },
      limit: { type: "integer", minimum: 1, maximum: 200, description: "本页最多返回多少节，默认 50" },
      countsOnly: { type: "boolean", description: "只问全篇有几章、几节或几块时设为 true，只返回程序汇总。" },
    },
    additionalProperties: false,
  },
  listReports: {
    type: "object",
    properties: {
      limit: {
        type: "number",
        description: "最多列几条，默认 5，最多 20",
      },
    },
    additionalProperties: false,
  },
  reportFiles: {
    type: "object",
    properties: {
      name: {
        type: "string",
        description: "产物目录名，来自 list_reports 的输出（如 report_20261214_011942）",
      },
    },
    required: ["name"],
    additionalProperties: false,
  },
};

export function registerQueries(pi, { profileRef, draftRef, get, currentChapters }) {
  pi.registerTool({
    name: "list_metrics",
    executionMode: "parallel",
    label: "列出指标",
    description:
      "分页查询当前 profile 的已保存指标目录（id + module）。可按 id、名称、别名或模块筛选；先看候选再用 get_metric_definition 读精确完整定义。未保存指标不在已保存目录中。",
    parameters: schema.metricCatalog,
    execute: async (_id, params = {}) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("看这个方案里有哪些指标");
      }
      const data = await get(`/api/profiles/${encodeURIComponent(profile)}`);
      const list = data?.parts?.metrics?.metrics ?? [];
      let page;
      try {
        page = catalogPage({
          items: list, kind: "metrics", query: params.query ?? "", cursor: params.cursor ?? "",
          limit: params.limit ?? 20, secret: CATALOG_CURSOR_SECRET, binding: { profile },
        });
      } catch (error) {
        if (error instanceof CatalogQueryError) return rejected(error.message, { code: "invalid_catalog_query" });
        throw error;
      }
      const lines = page.items.map((m) => `- ${m.id} · ${m.module ?? "(无 module)"}`);
      const scope = page.query ? `匹配“${page.query}”` : "全部";
      const range = page.matched ? `${page.offset + 1}-${page.end}` : "0";
      const more = page.hasMore
        ? `本页 ${range}/${page.matched}，后面还有 ${page.matched - page.end} 项。下一页原样传 cursor="${page.nextCursor}"，不要改 query 或 limit。`
        : `已到结果末尾（${range}/${page.matched}）。`;
      return {
        content: [
          {
            type: "text",
            text:
              `来源：方案 ${profile} 的已保存指标目录。共 ${page.total} 项，${scope}匹配 ${page.matched} 项。\n` +
              (lines.join("\n") || "（没有匹配的指标）") +
              `\n${more}`,
          },
        ],
        details: { count: page.total, matched: page.matched, returned: page.items.length, hasMore: page.hasMore },
      };
    },
  });

  pi.registerTool({
    name: "get_metric_definition",
    executionMode: "parallel",
    label: "查指标定义",
    description:
      "查某个指标的完整定义（module、field、size 等参数）。问「这个指标要什么参数」时调这个。",
    parameters: schema.metricId,
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("看指标的参数定义");
      }
      const data = await get(`/api/profiles/${encodeURIComponent(profile)}`);
      const list = data?.parts?.metrics?.metrics ?? [];
      const hit = list.find((m) => String(m.id) === String(params.metricId));
      if (!hit) {
        return {
          content: [{ type: "text", text: `profile 里没有指标 ${params.metricId}` }],
          details: { rejected: true },
        };
      }
      return {
        content: [{ type: "text", text: JSON.stringify(hit, null, 2) }],
        details: {},
      };
    },
  });

  pi.registerTool({
    name: "list_modules",
    executionMode: "parallel",
    label: "列出模块",
    description:
      "分页查询 DAT 真实模块目录，可按名称或别名筛选候选。已知精确 module 名时只传 module，读取完整参数、输出字段、形状和上游输入。",
    parameters: schema.moduleCatalog,
    execute: async (_id, params = {}) => {
      const catalog = draftRef.catalog;
      const { signal } = profileRef;
      if (!catalog || !signal) throw new Error("本轮对话已结束");
      signal.throwIfAborted();
      catalog.read ??= get("/api/modules").catch(error => {
        catalog.read = null;
        throw error;
      });
      const data = await catalog.read;
      signal.throwIfAborted();
      const mods = data?.modules ?? [];
      const key = JSON.stringify([params.module ?? null, params.query ?? "", params.cursor ?? "", params.limit ?? 20]);
      if (catalog.seen.has(key)) {
        return {
          content: [{ type: "text", text: "本轮已返回相同条件的目录，请使用前面的结果。需要下一页时传入原游标，查详情时传精确模块名。请勿重复相同调用。" }],
          details: { count: mods.length, repeated: true },
        };
      }
      const requirement = m => {
        const support = m.engine_support?.[draftRef.local ? "duckdb" : "elasticsearch"];
        if (!support) return "尚无当前引擎的能力声明，不能视为已可执行";
        const label = { direct: "支持当前引擎", conditional: "有条件支持当前引擎",
          needs_binding: "需绑定", unavailable: "当前引擎不可用" }[support.state];
        return [label, support.reason, support.alternative && `可考虑 ${support.alternative}`].filter(Boolean).join(" · ");
      };
      if (params.module != null) {
        if (params.query != null || params.cursor != null || params.limit != null) {
          return rejected("module 精确查询不能与 query、cursor 或 limit 同时使用。");
        }
        const name = typeof params.module === "string" ? params.module.trim() : "";
        if (!name || name.length > 120) return rejected("module 必须是 1 到 120 个字符的模块名。");
        catalog.seen.add(key);
        const found = mods.find(item => item.name === name);
        if (!found) {
          return {
            content: [{ type: "text", text: `模块目录共 ${mods.length} 项，没有精确名为 ${name} 的模块。先不带 module 筛选候选，不要用相近名称代替。` }],
            details: { count: mods.length, matched: 0, found: false },
          };
        }
        return {
          content: [{ type: "text", text: `来源：DAT 模块注册表。${requirement(found)}。\n${JSON.stringify(found, null, 2)}` }],
          details: { count: mods.length, matched: 1, found: true },
        };
      }
      let page;
      try {
        page = catalogPage({
          items: mods, kind: "modules", query: params.query ?? "", cursor: params.cursor ?? "",
          limit: params.limit ?? 20, secret: CATALOG_CURSOR_SECRET, binding: { surface: "modules" },
        });
      } catch (error) {
        if (error instanceof CatalogQueryError) return rejected(error.message, { code: "invalid_catalog_query" });
        throw error;
      }
      catalog.seen.add(key);
      const lines = page.items.map((m) => {
        const params = (m.params ?? []).map((p) => p.key || p.name || p).join(", ");
        return `- ${m.name} [${requirement(m)}]${params ? ` (${params})` : ""}${m.requires_llm ? " [需要 LLM]" : ""}`;
      });
      const scope = page.query ? `匹配“${page.query}”` : "全部";
      const range = page.matched ? `${page.offset + 1}-${page.end}` : "0";
      if (draftRef.cardTurn?.enabled && !params.cursor) {
        pi.events.emit(DESIGN_CARD_EVENT, { kind: "modules", stepId: _id, value: page });
      }
      const more = page.hasMore
        ? `本页 ${range}/${page.matched}，后面还有 ${page.matched - page.end} 项。下一页原样传 cursor="${page.nextCursor}"，不要改 query 或 limit。参数详情用 module 单独传候选中的精确模块名查询。`
        : `已到结果末尾（${range}/${page.matched}）。参数详情用 module 传精确模块名查询。`;
      return {
        content: [{
          type: "text",
          text: `来源：DAT 模块注册表。共 ${page.total} 项，${scope}匹配 ${page.matched} 项。\n${lines.join("\n") || "（没有匹配的模块）"}\n${more}`,
        }],
        details: { count: page.total, matched: page.matched, returned: page.items.length, hasMore: page.hasMore },
      };
    },
  });

  pi.registerTool({
    name: "get_report_structure",
    executionMode: "parallel",
    label: "查报告结构",
    description:
      "按需查询本轮草稿或已保存报告的结构。可按节 id/标题、章、块类型或指标筛选并分页，返回父级、位置、真实块序号和绑定。" +
      "同名返回多个候选；没有筛选时只列各节摘要，不把所有块配置塞进结果。",
    parameters: schema.sectionId,
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("读报告结构");
      }
      const chapters = await currentChapters(profile);
      const result = queryStructure(chapters, params ?? {});
      if (result.error) {
        return { content: [{ type: "text", text: result.error }], details: { rejected: true } };
      }
      const source = Array.isArray(draftRef.value) ? "本轮画布" : "已保存方案";
      const heading = `${source}合计（由程序统计，直接引用）：${totalText(result.totals)}`;
      if (result.countsOnly) {
        return { content: [{ type: "text", text: heading }], details: result.totals };
      }
      const lines = [heading];
      if (!result.matched) {
        lines.push("没有符合条件的章节或小节；不要改用相近名称或另猜 id。可放宽筛选后重查。");
      }
      if (result.matched > 1 && (params?.sectionTitle || params?.chapterTitle)) {
        lines.push(`共有 ${result.matched} 个候选；同名不等于唯一目标，先向用户确认具体对象。`);
      }
      for (const s of result.items) {
        const { chapter, section } = s;
        lines.push(`章节：${chapter.title}（${chapter.id}）`);
        lines.push(`  小节：${section.title}（${section.id}，第 ${section.position} 节，${section.blockCount == null ? "块数未知" : `共 ${section.blockCount} 块`}${section.storedBlocks ? "" : "，草稿没有块索引或配置"}）`);
        if (s.blocks.length) {
          for (const b of s.blocks) {
            const title = b.title ?? b?.config?.title;
            const bits = [`第${b.no ?? "?"}块`, b.type, b.metric, title].filter(Boolean).join(" · ");
            lines.push(`    · ${bits}`);
          }
        }
      }
      if (result.hasMore) {
        lines.push(`结果 ${result.offset + 1}-${result.end}/${result.matched}，后面还有 ${result.matched - result.end} 个；把 offset 设为 ${result.end} 并保留其余筛选条件继续查询。`);
      }
      return {
        content: [{ type: "text", text: lines.join("\n") }],
        details: { ...result.totals, matched: result.matched, returned: result.items.length, hasMore: result.hasMore },
      };
    },
  });

  pi.registerTool({
    name: "list_reports",
    executionMode: "parallel",
    label: "看历史成品",
    description:
      "列出 `outputs/` 下已经生成过的报告产物（名字、标题、生成时间、生成了哪些格式、各几个文件）。" +
      "用户问「上次的报告生成了吗」「有哪些成品」「Word 有没有出来」时调这个。" +
      "只读磁盘上的产物目录，不跑分析、不改任何文件。" +
      "拿到名字后可以用 list_report_files 看里面具体有哪些文件。",
    parameters: schema.listReports,
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) return needProfile("查历史成品");
      const raw = Number(params?.limit);
      const limit = Number.isFinite(raw) && raw > 0 ? Math.min(Math.floor(raw), 20) : 5;
      let data;
      try {
        data = await get(`/api/reports/history?profile=${encodeURIComponent(profile)}`);
      } catch (err) {
        return {
          content: [{ type: "text", text: `查历史成品失败：${err?.message ?? err}` }],
          details: { ok: false },
        };
      }
      const all = Array.isArray(data?.entries) ? data.entries : [];
      if (!all.length) {
        return {
          content: [
            {
              type: "text",
              text: `方案 ${profile} 还没有生成过成品。\n` +
                "要出成品得运行报告 —— 这一步有副作用（会在后台起任务、写 outputs/），" +
                "如用户要求运行，请用 request_operation 申请确认。",
            },
          ],
          details: { ok: true, total: 0 },
        };
      }
      const shown = all.slice(0, limit);
      const lines = shown.map((e) => {
        const fmts = Array.isArray(e.formats) && e.formats.length ? e.formats.join("/") : "(未知)";
        const counts = e.file_counts && typeof e.file_counts === "object"
          ? Object.entries(e.file_counts).map(([k, v]) => `${k} ${v}`).join("、")
          : "";
        return `- ${e.name}｜${e.title || "(无标题)"}｜${e.generated_at || "时间未知"}｜` +
          `${fmts}${counts ? `（${counts}）` : ""}`;
      });
      return {
        content: [
          {
            type: "text",
            text: `方案 ${profile} 共 ${all.length} 份成品，最近 ${shown.length} 份：\n${lines.join("\n")}` +
              (all.length > shown.length ? `\n（还有 ${all.length - shown.length} 份更早的，需要就调大 limit）` : ""),
          },
        ],
        details: { ok: true, total: all.length, shown: shown.length },
      };
    },
  });

  pi.registerTool({
    name: "list_report_files",
    executionMode: "parallel",
    label: "看成品文件",
    description:
      "列出某一份历史成品里的具体文件（Word / HTML / Markdown / 台账各是哪个文件）。" +
      "名字从 list_reports 的输出里取。只读，不下载也不改文件。" +
      "用户问「那份报告的 Word 文件名是什么」「HTML 生成了几个」时调这个。",
    parameters: schema.reportFiles,
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) return needProfile("查成品文件");
      const name = String(params?.name ?? "").trim();
      if (!name) {
        return {
          content: [{ type: "text", text: "缺少产物目录名（先用 list_reports 查）" }],
          details: { ok: false, rejected: true },
        };
      }
      let data;
      try {
        data = await get(`/api/reports/history/${encodeURIComponent(name)}/list`);
      } catch (err) {
        return {
          content: [{
            type: "text",
            text: `打不开产物 ${name}：${err?.message ?? err}\n` +
              "（目录名要从 list_reports 的输出里原样取，不要自己编）",
          }],
          details: { ok: false },
        };
      }
      const files = Array.isArray(data?.files) ? data.files : [];
      if (!files.length) {
        return {
          content: [{ type: "text", text: `${name} 里没有可展示的文件。` }],
          details: { ok: true, count: 0 },
        };
      }
      const lines = files.map((f) => {
        const rel = f.rel ?? f.name ?? "";
        const fmt = f.format ?? "";
        const size = typeof f.size === "number" ? `${Math.round(f.size / 1024)} KB` : "";
        return `- ${rel}${fmt ? `（${fmt}）` : ""}${size ? ` ${size}` : ""}`;
      });
      return {
        content: [{ type: "text", text: `${name} 共 ${files.length} 个文件：\n${lines.join("\n")}` }],
        details: { ok: true, count: files.length },
      };
    },
  });
}
