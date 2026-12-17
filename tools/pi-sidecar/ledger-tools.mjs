import { addLedgerSheet, newLedgerBase, selectLedgerColumns } from "./ledger-selection.mjs";
import { needProfile, rejected, unsentOp } from "./tool-results.mjs";

const schema = {
  proposeLedger: {
    type: "object",
    properties: {
      ledgerKey: {
        type: "string",
        description: "未被当前草稿或已保存方案占用的新台账键（如 branch_monthly）。",
      },
      metric: { type: "string", description: "这个台账取哪个指标的数" },
      sheets: {
        type: "array",
        description: "工作表列表，至少一张",
        items: {
          type: "object",
          properties: {
            sheetName: { type: "string", description: "工作表名（写进 xlsx 的 tab 名）" },
            rows: { type: "string", description: "取哪段行数据（指标输出里的数组键，如 rows / points）" },
            columns: {
              type: "array",
              description: "要输出的列",
              items: {
                type: "object",
                properties: {
                  key: { type: "string", description: "字段键" },
                  label: { type: "string", description: "表头中文名（不填就用 key）" },
                },
                required: ["key"],
                additionalProperties: true,
              },
            },
          },
          required: ["sheetName", "rows", "columns"],
          additionalProperties: true,
        },
      },
    },
    required: ["ledgerKey", "metric", "sheets"],
    additionalProperties: false,
  },
  selectLedgerColumns: {
    type: "object",
    properties: {
      ledgerKey: { type: "string", description: "已有台账的键名，必须来自本轮台账草稿目录" },
      sheetName: { type: "string", description: "该台账内已有工作表的名称，必须唯一匹配" },
      columns: {
        type: "array", minItems: 1, uniqueItems: true,
        description: "要保留的输出列键，按期望顺序排列。不能发明列键；只列键，程序复制原标签和选项。",
        items: { type: "string" },
      },
    },
    required: ["ledgerKey", "sheetName", "columns"],
    additionalProperties: false,
  },
  addLedgerSheet: {
    type: "object",
    properties: {
      ledgerKey: { type: "string", description: "已有台账键名，新工作表追加到这个台账，不创建台账" },
      sourceSheetName: { type: "string", description: "同一台账内要复制的已有工作表名，必须唯一匹配" },
      sheetName: { type: "string", description: "新工作表名，不能与该台账已有表重名；最多 31 个字符" },
      columns: {
        type: "array", minItems: 1, uniqueItems: true,
        description: "可选：从来源表保留的已有列键及顺序。省略则复制全部列，不能发明来源表中没有的列。",
        items: { type: "string" },
      },
    },
    required: ["ledgerKey", "sourceSheetName", "sheetName"],
    additionalProperties: false,
  },
};

export function registerLedgerTools(pi, { profileRef, draftRef, get, emitOp }) {
  pi.registerTool({
    name: "add_ledger_sheet",
    label: "给已有台账加一张工作表",
    description:
      "在同一台账里追加一张工作表，从已有表复制行来源、列标签和选项，另起表名并可选保留列。用户说「再加一张这样的表」「照明细表复制一张只要月份和借阅量」时用。" +
      "只能选上下文里同台账的已有来源表和列键；不能换指标、编造字段、创建台账或改旧表。生成完整待审台账，不写盘。",
    parameters: schema.addLedgerSheet,
    executionMode: "sequential",
    execute: async (_id, params) => {
      if (!profileRef.value) return needProfile("增加工作表");
      const snapshot = draftRef.ledger;
      const added = addLedgerSheet(snapshot, params);
      if (added.error) return rejected(added.error);
      const summary = `台账「${added.ledgerKey}」新增工作表「${added.sheetName}」：从「${added.sourceSheetName}」复制 ${added.rows || "行来源"}，保留列 ${added.columns.join("、")}；原工作表和其他内容保留`;
      const sent = emitOp({
        stepId: _id,
        kind: "ledgerProposal",
        ledgerKey: added.ledgerKey,
        config: added.config,
        isNew: false,
        baseText: snapshot.text,
        baseRevision: snapshot.revision,
        summary,
      });
      if (!sent) return unsentOp();
      return {
        content: [{ type: "text", text: `已提交建议：${summary}。请在台账面板核对并点「应用到草稿」，之后还要自己保存；现在没有写盘。` }],
        details: { ledgerKey: added.ledgerKey, sheetName: added.sheetName, sourceSheetName: added.sourceSheetName, columns: added.columns, applied: false },
      };
    },
  });

  pi.registerTool({
    name: "select_ledger_columns",
    label: "调整已有工作表的列",
    description:
      "从本轮台账草稿的某张已有工作表里选择并排序保留的输出列。用户说「第二张表只留月份和借阅量」「把这两列换顺序」时用。" +
      "只传台账键、工作表名和已有列键；程序保留标签、选项、行来源及其他工作表，生成一份完整待审台账，不写盘。拿不准候选先看上下文中的台账目录，不编列键。",
    parameters: schema.selectLedgerColumns,
    executionMode: "sequential",
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) return needProfile("调整台账列");
      const snapshot = draftRef.ledger;
      const selected = selectLedgerColumns(snapshot, params);
      if (selected.error) return rejected(selected.error);
      const summary = `调整台账「${selected.ledgerKey}」工作表「${selected.sheetName}」：保留 ${selected.after.join("、")}（${selected.removed.length ? `移除 ${selected.removed.join("、")}` : "顺序调整"}），其他内容保留`;
      const sent = emitOp({
        stepId: _id,
        kind: "ledgerProposal",
        ledgerKey: selected.ledgerKey,
        config: selected.config,
        isNew: false,
        baseText: snapshot.text,
        baseRevision: snapshot.revision,
        summary,
      });
      if (!sent) return unsentOp();
      return {
        content: [{ type: "text", text: `已提交建议：${summary}。请在台账面板核对并点「应用到草稿」，之后还要自己保存；现在没有写盘。` }],
        details: { ledgerKey: selected.ledgerKey, sheetName: selected.sheetName, columns: selected.after, applied: false },
      };
    },
  });

  pi.registerTool({
    name: "propose_ledger",
    label: "提议新建台账",
    description:
      "新建一本台账（导出 xlsx 中的一套工作表）：用哪个指标、每张表的行来源和列。" +
      "不能覆盖已有台账。仅改已有表的列用 select_ledger_columns，复制追加用 add_ledger_sheet。" +
      "只发建议，需用户应用后另行确认保存。",
    parameters: schema.proposeLedger,
    executionMode: "sequential",
    execute: async (_id, params, signal, update) => {
      const stage = name => {
        signal?.throwIfAborted();
        update?.({ content: [], details: { stage: name } });
      };
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("配台账");
      }

      const ledgerKey = typeof params?.ledgerKey === "string" ? params.ledgerKey.trim() : "";
      if (!ledgerKey) {
        return { content: [{ type: "text", text: "台账键名不能为空。" }], details: {} };
      }
      const metric = typeof params?.metric === "string" ? params.metric.trim() : "";
      if (!metric) {
        return { content: [{ type: "text", text: "得说清这个台账取哪个指标的数。" }], details: {} };
      }

      stage("existing");
      let saved;
      try {
        saved = await get(`/api/profiles/${encodeURIComponent(profile)}/ledgers`);
      } catch {
        return rejected("现有台账无法核对，未提交新建建议。");
      }
      const base = newLedgerBase(draftRef.ledger, ledgerKey, saved);
      if (base.error) return rejected(base.error);

      stage("metric");
      let known = new Set();
      try {
        const doc = await get(`/api/profiles/${encodeURIComponent(profile)}`);
        const metrics = doc?.parts?.metrics?.metrics ?? doc?.metrics ?? [];
        known = new Set((Array.isArray(metrics) ? metrics : []).map((m) => String(m?.id ?? "")));
      } catch {
        return rejected("指标目录暂时无法读取，未提交台账建议。");
      }
      stage("validate");
      if (!known.has(metric)) {
        return {
          content: [
            {
              type: "text",
              text:
                `指标「${metric}」在这个方案里不存在。` +
                `现有可用（前 12 个）：${[...known].slice(0, 12).join("、")}。先用 list_metrics 看全量。`,
            },
          ],
          details: { rejected: true },
        };
      }

      const rawSheets = Array.isArray(params?.sheets) ? params.sheets : [];
      if (!rawSheets.length) {
        return {
          content: [{ type: "text", text: "至少给一张工作表（sheetName + rows + columns）。" }],
          details: { rejected: true },
        };
      }

      const problems = [];
      const sheets = rawSheets.map((s, i) => {
        const name = String(s?.sheetName ?? "").trim();
        const rows = String(s?.rows ?? "").trim();
        const cols = Array.isArray(s?.columns) ? s.columns : [];
        if (!name) problems.push(`第 ${i + 1} 张表没写名字`);
        if (!rows) problems.push(`「${name || `第 ${i + 1} 张表`}」没写取哪段行数据`);
        if (!cols.length) problems.push(`「${name || `第 ${i + 1} 张表`}」没选列`);
        if (cols.some((c) => !String(c?.key ?? "").trim())) {
          problems.push(`「${name || `第 ${i + 1} 张表`}」有列没写 key`);
        }
        return {
          sheet_name: name,
          rows,
          columns: cols
            .filter((c) => String(c?.key ?? "").trim())
            .map((c) => ({
              key: String(c.key).trim(),
              label: String(c?.label ?? "").trim() || String(c.key).trim(),
            })),
        };
      });
      if (problems.length) {
        return {
          content: [{ type: "text", text: `台账还差这些：${problems.join("；")}。` }],
          details: { rejected: true },
        };
      }

      stage("review");
      const config = { metric, sheets };
      const sent = emitOp({
        stepId: _id,
        kind: "ledgerProposal",
        ledgerKey,
        config,
        isNew: true,
        baseText: base.baseText,
        baseRevision: base.baseRevision,
        summary: `新增台账「${ledgerKey}」：${sheets.length} 张工作表，指标 ${metric}`,
      });
      if (!sent) return unsentOp();
      return {
        content: [
          {
            type: "text",
            text:
              `已提交建议：新增台账「${ledgerKey}」，` +
              `${sheets.length} 张工作表（${sheets.map((s) => s.sheet_name).join("、")}），指标 ${metric}。` +
              `用户需要在台账面板点「应用到草稿」，再点保存才写进磁盘。`,
          },
        ],
        details: { ledgerKey, isNew: true, sheetCount: sheets.length, applied: false },
      };
    },
  });
}
