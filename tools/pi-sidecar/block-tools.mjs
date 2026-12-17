import { blockPatchProblem } from "./block-patch.mjs";
import { bindShortEdit, resolveColumns, resolveMetric, resolveShortTarget } from "./short-edit.mjs";
import { blockCount } from "./structure-query.mjs";
import { needProfile, rejected, unsentOp } from "./tool-results.mjs";

const schema = {
  rename: {
    type: "object",
    properties: {
      targetType: {
        type: "string",
        enum: ["chapter", "section"],
        description: "改的是章节标题还是小节标题",
      },
      chapterId: {
        type: "string",
        description: "章节 id（如 overview）。和 chapterTitle 二选一，能拿到 id 就用 id",
      },
      chapterTitle: {
        type: "string",
        description: "章节标题（如「一、总量与趋势」）。拿不到 id 时用这个，按下标或标题精确匹配",
      },
      sectionId: {
        type: "string",
        description: "小节 id（如 total）。targetType=section 时必填",
      },
      sectionTitle: {
        type: "string",
        description: "小节标题（如「1.1 借阅量总量概览」）。拿不到 sectionId 时用这个",
      },
      title: { type: "string", description: "新的标题文本" },
    },
    required: ["targetType", "title"],
    additionalProperties: false,
  },
  locateChapter: {
    type: "object",
    properties: {
      chapterId: { type: "string", description: "章节 id。和 chapterTitle 二选一" },
      chapterTitle: { type: "string", description: "章节标题。拿不到 id 时用这个" },
    },
    additionalProperties: false,
  },
  addChapter: {
    type: "object",
    properties: {
      title: { type: "string", description: "新章节的标题" },
    },
    required: ["title"],
    additionalProperties: false,
  },
  addSection: {
    type: "object",
    properties: {
      chapterId: { type: "string", description: "章节 id。和 chapterTitle 二选一" },
      chapterTitle: { type: "string", description: "章节标题。拿不到 id 时用这个" },
      title: { type: "string", description: "新小节的标题" },
    },
    required: ["title"],
    additionalProperties: false,
  },
  deleteSection: {
    type: "object",
    properties: {
      chapterId: { type: "string", description: "章节 id。和 chapterTitle 二选一" },
      chapterTitle: { type: "string", description: "章节标题。拿不到 id 时用这个" },
      sectionId: { type: "string", description: "小节 id。和 sectionTitle 二选一" },
      sectionTitle: { type: "string", description: "小节标题。拿不到 id 时用这个" },
    },
    additionalProperties: false,
  },
  addBlock: {
    type: "object",
    properties: {
      sectionId: { type: "string", description: "小节 id（如 total）" },
      sectionTitle: { type: "string", description: "小节标题。拿不到 sectionId 时用这个" },
      metric: {
        type: "string",
        description:
          "指标 id（先用 list_metrics 查）。留空表示加一个空白块，用户自己填内容",
      },
      blockType: {
        type: "string",
        enum: ["table", "chart", "fields", "ranked", "summary", "catalog"],
        description: "块的展示类型，默认 chart",
      },
      title: { type: "string", description: "块的标题（可选）" },
      position: {
        type: "number",
        description: "插入位置（1=最前；省略或超出末尾=追加到末尾）。issue #531",
      },
    },
    additionalProperties: false,
  },
  moveSection: {
    type: "object",
    properties: {
      chapterId: { type: "string", description: "章节 id（如 overview）" },
      chapterTitle: { type: "string", description: "章节标题。拿不到 chapterId 时用这个" },
      sectionId: { type: "string", description: "要移动的小节 id" },
      sectionTitle: { type: "string", description: "要移动的小节标题。拿不到 id 时用这个" },
      position: {
        type: "integer",
        description: "目标位置，从 1 开始（用户说「挪到第 2 个」就传 2）",
      },
    },
    additionalProperties: false,
  },
  moveBlock: {
    type: "object",
    properties: {
      sectionId: { type: "string", description: "小节 id" },
      sectionTitle: { type: "string", description: "小节标题。拿不到 id 时用这个" },
      blockIndex: {
        type: "integer",
        description: "要移动的块是第几个，从 1 开始（先 get_report_structure 看清单）",
      },
      position: {
        type: "integer",
        description: "目标位置，从 1 开始",
      },
    },
    additionalProperties: false,
  },
  duplicateBlock: {
    type: "object",
    properties: {
      sectionId: { type: "string", description: "小节 id" },
      sectionTitle: { type: "string", description: "小节标题。拿不到 id 时用这个" },
      blockIndex: {
        type: "integer",
        description: "要复制第几个块，从 1 开始（先 get_report_structure 看清单）",
      },
    },
    additionalProperties: false,
  },
  updateBlock: {
    type: "object",
    properties: {
      sectionId: { type: "string", description: "小节 id" },
      sectionTitle: { type: "string", description: "小节标题。拿不到 id 时用这个" },
      blockIndex: {
        type: "integer",
        description: "要改第几个块，从 1 开始（先 get_report_structure 看清单）",
      },
      metric: {
        type: "string",
        description: "要绑定的指标 id（可选）。只改列/轴时不传。换了指标旧数据会被清空。",
      },
      patch: {
        type: "object",
        description:
          "要合并进块 config 的键值（可选）。表格列用 columns（数组，元素含 key/label/numeric），" +
          "图表用 rows / label / value 等。不确定现有哪些键就先看 get_report_structure 的输出。",
        additionalProperties: true,
      },
    },
    additionalProperties: false,
  },
  setBlockTitleShort: {
    type: "object",
    properties: {
      target: { type: "string", pattern: "^(selected|b[1-9][0-9]*)$", description: "当前选中块用 selected，其他块用本轮 b 引用" },
      title: { type: "string", minLength: 1, description: "新的内容块标题" },
    },
    required: ["target", "title"],
    additionalProperties: false,
  },
  setMetricShort: {
    type: "object",
    properties: {
      target: { type: "string", pattern: "^(selected|b[1-9][0-9]*)$", description: "目标块短参数，如 b2 或 selected" },
      metric: { type: "string", pattern: "^m[1-9][0-9]*$", description: "指标短参数，如 m4" },
    },
    required: ["target", "metric"],
    additionalProperties: false,
  },
  setTableColumnsShort: {
    type: "object",
    properties: {
      target: { type: "string", pattern: "^(selected|b[1-9][0-9]*)$", description: "目标表格块短参数，如 b2 或 selected" },
      columns: {
        type: "array",
        description: "保留列的短参数，按目标顺序排列，如 [c1,c3,c2]",
        items: { type: "string", pattern: "^c[1-9][0-9]*$" },
        uniqueItems: true,
      },
    },
    required: ["target", "columns"],
    additionalProperties: false,
  },
};

export function registerBlockTools(pi, { profileRef, draftRef, get, currentChapters, emitOp }) {
  pi.registerTool({
    name: "rename_section",
    label: "改标题",
    description:
      "改章节或小节的标题。用户说「把某一节改名叫…」「标题改成…」时用。" +
      "只改草稿，不保存；用户还要自己点保存。目标不存在或标题为空会拒绝。",
    parameters: schema.rename,
    executionMode: "sequential",
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("改标题");
      }
      const title = String(params?.title ?? "").trim();
      if (!title) {
        return { content: [{ type: "text", text: "标题不能为空" }], details: {} };
      }
      const targetType = params?.targetType === "section" ? "section" : "chapter";
      const { chapters, chapter, wantId, wantTitle } = await locateChapter(profile, params);
      if (!chapter) {
        return {
          content: [
            {
              type: "text",
              text: `找不到章节「${wantId || wantTitle || "(未提供)"}」。现有章节：${chapterListText(chapters)}`,
            },
          ],
          details: { rejected: true },
        };
      }
      let sec = null;
      if (targetType === "section") {
        const secs = chapter.sections ?? [];
        sec = locateSection(chapter, params);
        if (!sec) {
          const known = secs.map((s) => `${s.title}（${s.id}）`).join("、");
          return {
            content: [
              {
                type: "text",
                text: `章节「${chapter.title}」下找不到这个小节。现有：${known}`,
              },
            ],
            details: { rejected: true },
          };
        }
      }

      const chapterId = String(chapter.id);
      const sectionId = sec ? String(sec.id) : "";
      const key =
        targetType === "section" ? `sec:${chapterId}:${sectionId}` : `ch:${chapterId}`;
      const sent = emitOp({
        stepId: _id,
        kind: "renameNode",
        key,
        title,
        targetType,
        chapterId,
        sectionId: sectionId || null,
        summary: `改标题为「${title}」`,
      });
      if (!sent) return unsentOp();

      return {
        content: [
          {
            type: "text",
            text:
              `已提交改名：${
                targetType === "section" ? `小节 ${sectionId}` : `章节 ${chapterId}`
              } → 「${title}」。这是待审提案，接受后才进草稿；` +
              `用户还需要自己点保存才会写进磁盘。`,
          },
        ],
        details: { key, title, applied: false },
      };
    },
  });

  const norm = (s) => String(s ?? "").replace(/\s+/g, "");
  function locate(items, id, title) {
    const key = String(id ?? "").trim();
    const label = norm(title);
    const hits = key ? items.filter((it) => String(it.id) === key)
      : items.filter((it) => label && norm(it.title) === label);
    return hits.length === 1 ? hits[0] : null;
  }

  async function locateChapter(profile, params) {
    const chapters = await currentChapters(profile);
    const wantId = String(params?.chapterId ?? "").trim();
    const wantTitle = norm(params?.chapterTitle);
    const chapter = locate(chapters, wantId, wantTitle);
    return { chapters, chapter, wantId, wantTitle };
  }

  function locateSection(chapter, params) {
    return locate(chapter.sections ?? [], params?.sectionId, params?.sectionTitle);
  }

  function findChapterOfSection(chapters, params) {
    const sections = chapters.flatMap((c) => c.sections ?? []);
    const section = locate(sections, params?.sectionId, params?.sectionTitle);
    return { section, chapter: section && chapters.find((c) => c.sections?.includes(section)) };
  }

  const chapterListText = (chapters) =>
    chapters.map((c) => `${c.title}（${c.id}）`).join("、");

  pi.registerTool({
    name: "add_chapter",
    label: "新增章节",
    description:
      "在报告末尾新增一个章节（空的，没有小节）。用户说「加一章」「增加一个章节」时用。" +
      "只改草稿，不保存；用户还要在待审清单里接受，再自己点保存。",
    parameters: schema.addChapter,
    executionMode: "sequential",
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("加章节");
      }
      const title = String(params?.title ?? "").trim();
      if (!title) {
        return { content: [{ type: "text", text: "章节标题不能为空" }], details: {} };
      }
      const sent = emitOp({
        stepId: _id,
        kind: "addChapter",
        title,
        summary: `新增章节「${title}」`,
      });
      if (!sent) return unsentOp();
      return {
        content: [
          {
            type: "text",
            text:
              `已提交：新增章节「${title}」（排在报告末尾）。` +
              `这是待审提案，用户可在回复下方或画布上方的清单里点接受，接受后才进草稿；之后还得自己点保存。`,
          },
        ],
        details: { title, applied: false },
      };
    },
  });

  pi.registerTool({
    name: "add_section",
    label: "新增小节",
    description:
      "在某个章节下新增一个小节（空的）。用户说「在第二章下面加一节」「加个小节」时用。" +
      "章节用 chapterId 或 chapterTitle 指定。只改草稿，需用户在待审清单里接受。",
    parameters: schema.addSection,
    executionMode: "sequential",
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("加小节");
      }
      const title = String(params?.title ?? "").trim();
      if (!title) {
        return { content: [{ type: "text", text: "小节标题不能为空" }], details: {} };
      }
      const { chapters, chapter, wantId, wantTitle } = await locateChapter(profile, params);
      if (!chapter) {
        return {
          content: [
            {
              type: "text",
              text: `找不到章节「${wantId || wantTitle || "(未提供)"}」。现有章节：${chapterListText(chapters)}`,
            },
          ],
          details: { rejected: true },
        };
      }
      const sent = emitOp({
        stepId: _id,
        kind: "addSection",
        chapterId: String(chapter.id),
        chapterTitle: chapter.title,
        title,
        summary: `在「${chapter.title}」下新增小节「${title}」`,
      });
      if (!sent) return unsentOp();
      return {
        content: [
          {
            type: "text",
            text:
              `已提交：在「${chapter.title}」下新增小节「${title}」。` +
              `待审提案，用户接受后才会进草稿。`,
          },
        ],
        details: { chapterId: String(chapter.id), title, applied: false },
      };
    },
  });

  pi.registerTool({
    name: "delete_chapter",
    label: "删除章节",
    description:
      "删除一个章节（连同它下面的所有小节和内容块）。用户说「删掉第二章」时用。" +
      "会先报影响面。只改草稿，需用户在待审清单里接受。",
    parameters: schema.locateChapter,
    executionMode: "sequential",
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("删章节");
      }
      const { chapters, chapter, wantId, wantTitle } = await locateChapter(profile, params);
      if (!chapter) {
        return {
          content: [
            {
              type: "text",
              text: `找不到章节「${wantId || wantTitle || "(未提供)"}」。现有章节：${chapterListText(chapters)}`,
            },
          ],
          details: { rejected: true },
        };
      }
      const secs = chapter.sections ?? [];
      const blocks = secs.reduce((n, s) => n + (blockCount(s) ?? 0), 0);
      const impact = `「${chapter.title}」下 ${secs.length} 个小节、${blocks} 个内容块会一起移除`;
      const sent = emitOp({
        stepId: _id,
        kind: "deleteChapter",
        chapterId: String(chapter.id),
        chapterTitle: chapter.title,
        summary: `删除章节「${chapter.title}」（含 ${secs.length} 小节）`,
      });
      if (!sent) return unsentOp();
      return {
        content: [
          {
            type: "text",
            text: `已提交：删除章节「${chapter.title}」。影响面：${impact}。待审提案，用户接受后才生效，仍可整轮撤销。`,
          },
        ],
        details: { chapterId: String(chapter.id), sections: secs.length, blocks, applied: false },
      };
    },
  });

  pi.registerTool({
    name: "delete_section",
    label: "删除小节",
    description:
      "删除某个章节下的一个小节（连同它的内容块）。用户说「删掉 1.2 那一节」时用。" +
      "会先报影响面。只改草稿，需用户在待审清单里接受。",
    parameters: schema.deleteSection,
    executionMode: "sequential",
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("删小节");
      }
      const { chapters, chapter, wantId, wantTitle } = await locateChapter(profile, params);
      if (!chapter) {
        return {
          content: [
            {
              type: "text",
              text: `找不到章节「${wantId || wantTitle || "(未提供)"}」。现有章节：${chapterListText(chapters)}`,
            },
          ],
          details: { rejected: true },
        };
      }
      const sec = locateSection(chapter, params);
      if (!sec) {
        const known = (chapter.sections ?? []).map((s) => `${s.title}（${s.id}）`).join("、");
        return {
          content: [
            { type: "text", text: `章节「${chapter.title}」下找不到这一节。现有：${known || "（没有小节）"}` },
          ],
          details: { rejected: true },
        };
      }
      const n = blockCount(sec) ?? 0;
      const impact = `「${sec.title}」下 ${n} 个内容块会一起移除`;
      const sent = emitOp({
        stepId: _id,
        kind: "deleteSection",
        chapterId: String(chapter.id),
        chapterTitle: chapter.title,
        sectionId: String(sec.id),
        sectionTitle: sec.title,
        summary: `删除小节「${sec.title}」（含 ${n} 块）`,
      });
      if (!sent) return unsentOp();
      return {
        content: [
          {
            type: "text",
            text: `已提交：删除小节「${sec.title}」。影响面：${impact}。待审提案，用户接受后才生效。`,
          },
        ],
        details: {
          chapterId: String(chapter.id),
          sectionId: String(sec.id),
          blocks: n,
          applied: false,
        },
      };
    },
  });

  pi.registerTool({
    name: "add_block",
    label: "新增内容块",
    description:
      "在某个小节下新增一个内容块，可绑定已有指标（先用 list_metrics 拿指标 id）。" +
      "用户说「在 1.1 加个图表」「这一节加个借阅量趋势」时用。" +
      "只改草稿（空块，不取数），需用户在待审清单里接受。",
    parameters: schema.addBlock,
    executionMode: "sequential",
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("加内容块");
      }
      const chapters = await currentChapters(profile);
      const { chapter, section: sec } = findChapterOfSection(chapters, params);
      if (!chapter || !sec) {
        const all = chapters
          .map((c) => `  ${c.title}：${(c.sections ?? []).map((s) => `${s.title}（${s.id}）`).join("、") || "（无小节）"}`)
          .join("\n");
        return {
          content: [
            {
              type: "text",
              text:
                `找不到小节「${String(params?.sectionId ?? params?.sectionTitle ?? "(未提供)")}」。` +
                `现有结构：\n${all}`,
            },
          ],
          details: { rejected: true },
        };
      }
      const metric = String(params?.metric ?? "").trim();
      if (metric) {
        const data = await get(`/api/profiles/${encodeURIComponent(profile)}`);
        const list = data?.parts?.metrics?.metrics ?? [];
        if (!list.some((m) => String(m.id) === metric)) {
          return {
            content: [
              {
                type: "text",
                text:
                  `profile 里没有指标「${metric}」。可用指标：` +
                  (list.map((m) => m.id).slice(0, 40).join("、") || "（没有指标）") +
                  (list.length > 40 ? ` …共 ${list.length} 个` : ""),
              },
            ],
            details: { rejected: true },
          };
        }
      }
      const blockType = String(params?.blockType ?? "chart");
      const title = String(params?.title ?? "").trim();
      const label = title || metric || "空白块";
      const rawPos = params?.position;
      const position =
        rawPos == null || rawPos === "" || !Number.isFinite(Number(rawPos))
          ? undefined
          : Math.trunc(Number(rawPos));
      const where = position == null ? "" : `（第 ${position} 位）`;
      const sent = emitOp({
        stepId: _id,
        kind: "addBlock",
        sectionId: String(sec.id),
        sectionTitle: sec.title,
        chapterId: String(chapter.id),
        metric,
        blockType,
        title,
        position,
        summary: `在「${sec.title}」下新增 ${blockType} 块「${label}」${where}`,
      });
      if (!sent) return unsentOp();
      return {
        content: [
          {
            type: "text",
            text:
              `已提交：在「${sec.title}」下新增 ${blockType} 块「${label}」${
                metric ? `（指标 ${metric}）` : "（空白块）"
              }。` +
              `新块是空的、还没取数 —— 用户接受后可以在属性栏里刷新数据。`,
          },
        ],
        details: {
          chapterId: String(chapter.id),
          sectionId: String(sec.id),
          metric,
          blockType,
          applied: false,
        },
      };
    },
  });

  async function blockListOf(profile, chapter, sec) {
    const raw = sec.blocks;
    if (!Array.isArray(raw)) {
      return {
        lines: [],
        count: Number(raw ?? 0),
        detail: false,
        note: `草稿里只记了数量（${raw ?? 0} 个块），列不出明细。先让用户保存草稿再操作更稳妥。`,
      };
    }
    const lines = raw.map((b, i) => {
      const title = b?.config?.title ? `「${b.config.title}」` : "";
      return `  ${i + 1}. ${b?.type ?? "?"}${b?.metric ? ` · ${b.metric}` : ""}${title}`;
    });
    return { lines, count: raw.length, detail: true, note: "" };
  }

  function outOfRange(sec, list) {
    return {
      content: [
        {
          type: "text",
          text:
            `「${sec.title || sec.id}」只有 ${list.count} 个块，没有你给的那个序号。` +
            (list.detail ? `\n现有块：\n${list.lines.join("\n")}` : `\n${list.note}`),
        },
      ],
      details: { rejected: true },
    };
  }

  pi.registerTool({
    name: "move_section",
    label: "移动小节",
    description:
      "把某个小节移到同一章里的另一个位置。用户说「把小节挪到第 2 个」「把这一节放前面」时用。" +
      "位置从 1 开始。只改草稿顺序，需用户在待审清单里接受。",
    parameters: schema.moveSection,
    executionMode: "sequential",
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("移动小节");
      }
      const chapters = await currentChapters(profile);
      const chapter = locate(chapters, params?.chapterId, params?.chapterTitle);
      if (!chapter) {
        const all = chapters.map((c) => `${c.title}（${c.id}）`).join("、");
        return {
          content: [
            { type: "text", text: `找不到章节「${String(params?.chapterId ?? params?.chapterTitle ?? "")}」。现有：${all}` },
          ],
          details: { rejected: true },
        };
      }
      const sections = chapter.sections ?? [];
      const sec = locate(sections, params?.sectionId, params?.sectionTitle);
      if (!sec) {
        const all = sections.map((s) => `${s.title}（${s.id}）`).join("、") || "（无小节）";
        return {
          content: [{ type: "text", text: `章节「${chapter.title}」里找不到该小节。现有：${all}` }],
          details: { rejected: true },
        };
      }
      const position = Math.trunc(Number(params?.position ?? 0));
      if (!Number.isFinite(position) || position < 1 || position > sections.length) {
        const list = sections.map((s, i) => `  ${i + 1}. ${s.title}（${s.id}）`).join("\n");
        return {
          content: [
            {
              type: "text",
              text: `位置必须在 1 到 ${sections.length} 之间，你给的是 ${params?.position}。该章现有小节：\n${list}`,
            },
          ],
          details: { rejected: true },
        };
      }
      const from = sections.findIndex((s) => String(s.id) === String(sec.id));
      if (from === position - 1) {
        return {
          content: [{ type: "text", text: `「${sec.title}」已经在第 ${position} 个，不用动。` }],
          details: { rejected: true },
        };
      }
      const sent = emitOp({
        stepId: _id,
        kind: "moveSection",
        chapterId: String(chapter.id),
        chapterTitle: chapter.title,
        sectionId: String(sec.id),
        sectionTitle: sec.title,
        position,
        summary: `把「${sec.title}」移到第 ${position} 个`,
      });
      if (!sent) return unsentOp();
      return {
        content: [
          {
            type: "text",
            text:
              `已提交：把「${sec.title}」从第 ${from + 1} 个移到第 ${position} 个。` +
              `这是草稿改动，用户接受后还要自己点保存才写进磁盘。`,
          },
        ],
        details: { sectionId: String(sec.id), from: from + 1, to: position, applied: false },
      };
    },
  });

  pi.registerTool({
    name: "move_block",
    label: "移动内容块",
    description:
      "把某个小节里的一个块移到该节里的另一个位置。用户说「把这个图挪到表格上面」时用。" +
      "块用序号定位，从 1 开始；不确定序号就先调 get_report_structure 看清单。只改草稿。",
    parameters: schema.moveBlock,
    executionMode: "sequential",
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("移动内容块");
      }
      const chapters = await currentChapters(profile);
      const { chapter, section: sec } = findChapterOfSection(chapters, params);
      if (!chapter || !sec) {
        const all = chapters
          .map((c) => `  ${c.title}：${(c.sections ?? []).map((s) => `${s.title}（${s.id}）`).join("、") || "（无小节）"}`)
          .join("\n");
        return {
          content: [
            {
              type: "text",
              text: `找不到小节「${String(params?.sectionId ?? params?.sectionTitle ?? "(未提供)")}」。现有结构：\n${all}`,
            },
          ],
          details: { rejected: true },
        };
      }
      const list = await blockListOf(profile, chapter, sec);
      const blockIndex = Math.trunc(Number(params?.blockIndex ?? 0));
      const position = Math.trunc(Number(params?.position ?? 0));
      if (!Number.isFinite(blockIndex) || blockIndex < 1 || blockIndex > list.count) {
        return outOfRange(sec, list);
      }
      if (!Number.isFinite(position) || position < 1 || position > list.count) {
        return outOfRange(sec, { ...list, count: list.count });
      }
      if (blockIndex === position) {
        return { content: [{ type: "text", text: `第 ${blockIndex} 个块已经在那个位置，不用动。` }], details: {} };
      }
      const sent = emitOp({
        stepId: _id,
        kind: "moveBlock",
        sectionId: String(sec.id),
        sectionTitle: sec.title,
        chapterId: String(chapter.id),
        blockIndex,
        position,
        summary: `把「${sec.title}」的第 ${blockIndex} 个块移到第 ${position} 个`,
      });
      if (!sent) return unsentOp();
      return {
        content: [
          {
            type: "text",
            text:
              `已提交：把「${sec.title}」的第 ${blockIndex} 个块移到第 ${position} 个。` +
              `这是草稿改动，用户接受后还要自己点保存。`,
          },
        ],
        details: { sectionId: String(sec.id), blockIndex, position, applied: false },
      };
    },
  });

  pi.registerTool({
    name: "duplicate_block",
    label: "复制内容块",
    description:
      "复制某个小节里的一个块，副本紧跟在原块后面。用户说「再来一个一样的」「把这个图复制一份」时用。" +
      "块用序号定位，从 1 开始。副本不带旧数据（要用户自己刷新取数），只改草稿。",
    parameters: schema.duplicateBlock,
    executionMode: "sequential",
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("复制内容块");
      }
      const chapters = await currentChapters(profile);
      const { chapter, section: sec } = findChapterOfSection(chapters, params);
      if (!chapter || !sec) {
        const all = chapters
          .map((c) => `  ${c.title}：${(c.sections ?? []).map((s) => `${s.title}（${s.id}）`).join("、") || "（无小节）"}`)
          .join("\n");
        return {
          content: [
            {
              type: "text",
              text: `找不到小节「${String(params?.sectionId ?? params?.sectionTitle ?? "(未提供)")}」。现有结构：\n${all}`,
            },
          ],
          details: { rejected: true },
        };
      }
      const list = await blockListOf(profile, chapter, sec);
      const blockIndex = Math.trunc(Number(params?.blockIndex ?? 0));
      if (!Number.isFinite(blockIndex) || blockIndex < 1 || blockIndex > list.count) {
        return outOfRange(sec, list);
      }
      const sent = emitOp({
        stepId: _id,
        kind: "duplicateBlock",
        sectionId: String(sec.id),
        sectionTitle: sec.title,
        chapterId: String(chapter.id),
        blockIndex,
        summary: `复制「${sec.title}」的第 ${blockIndex} 个块`,
      });
      if (!sent) return unsentOp();
      return {
        content: [
          {
            type: "text",
            text:
              `已提交：复制「${sec.title}」的第 ${blockIndex} 个块，副本排在它后面。` +
              `副本**不带旧数据** —— 用户接受后需要在属性栏刷新取数才看得到内容。`,
          },
        ],
        details: { sectionId: String(sec.id), blockIndex, applied: false },
      };
    },
  });

  const shortBinding = () => bindShortEdit(draftRef.shortEdit, {
    profile: profileRef.value,
    conversationId: draftRef.conversationId,
    turnId: draftRef.turnId,
    draft: draftRef.value,
  });
  const shortTarget = async (binding, ref) => {
    const target = resolveShortTarget(binding, ref);
    const chapters = await currentChapters(profileRef.value);
    const { chapter, section } = findChapterOfSection(chapters, { sectionId: target.sectionId });
    const list = chapter && section ? await blockListOf(profileRef.value, chapter, section) : null;
    if (!chapter || !section || !list || target.blockIndex > list.count) {
      throw new Error(`短参数 ${ref} 已失效，目标块不存在。`);
    }
    return { target, chapter, section };
  };
  const shortUpdate = (_id, target, section, chapter, patch, summary) => {
    const { metric, ...configPatch } = patch;
    const sent = emitOp({
      stepId: _id,
      kind: "updateBlock",
      sectionId: String(section.id),
      sectionTitle: section.title,
      chapterId: String(chapter.id),
      blockIndex: target.blockIndex,
      ...(typeof metric === "string" ? { metric } : {}),
      ...(Object.keys(configPatch).length ? { patch: configPatch } : {}),
      summary,
    });
    if (!sent) return unsentOp();
    return {
      content: [{ type: "text", text: `${summary}。这是草稿改动，用户接受后还要自己点保存。` }],
      details: {
        sectionId: String(section.id),
        blockIndex: target.blockIndex,
        metric: typeof metric === "string" ? metric : null,
        applied: false,
      },
    };
  };

  pi.registerTool({
    name: "update_block",
    label: "改内容块（绑定指标 / 列 / 轴）",
    description:
      "把一个块绑到别的指标上，或改它的表格列／图表轴／显示配置。" +
      "用户说「这个图换成月度趋势」「表格只要这三列」「横轴换成类别」时用。" +
      "块用序号定位，从 1 开始。换了指标旧数据会清空，接受后需要重新取数。只改草稿。",
    parameters: schema.updateBlock,
    executionMode: "sequential",
    execute: async (_id, params) => {
      const profile = profileRef.value;
      if (!profile) {
        return needProfile("改内容块");
      }
      const chapters = await currentChapters(profile);
      const { chapter, section: sec } = findChapterOfSection(chapters, params);
      if (!chapter || !sec) {
        const all = chapters
          .map((c) => `  ${c.title}：${(c.sections ?? []).map((s) => `${s.title}（${s.id}）`).join("、") || "（无小节）"}`)
          .join("\n");
        return {
          content: [
            {
              type: "text",
              text: `找不到小节「${String(params?.sectionId ?? params?.sectionTitle ?? "(未提供)")}」。现有结构：\n${all}`,
            },
          ],
          details: { rejected: true },
        };
      }
      const list = await blockListOf(profile, chapter, sec);
      const blockIndex = Math.trunc(Number(params?.blockIndex ?? 0));
      if (!Number.isFinite(blockIndex) || blockIndex < 1 || blockIndex > list.count) {
        return outOfRange(sec, list);
      }

      const nextMetric = typeof params?.metric === "string" ? params.metric.trim() : "";
      const patch =
        params?.patch && typeof params.patch === "object" && !Array.isArray(params.patch)
          ? { ...params.patch }
          : {};

      if (!nextMetric && Object.keys(patch).length === 0) {
        return {
          content: [
            { type: "text", text: "你没说要改什么 —— `metric` 和 `patch` 至少给一个。" },
          ],
          details: { rejected: true },
        };
      }

      let metricInfo = "";
      if (nextMetric) {
        let known = new Set();
        try {
          const doc = await get(`/api/profiles/${encodeURIComponent(profile)}`);
          const parts = doc?.parts ?? {};
          const metrics = parts?.metrics?.metrics ?? doc?.metrics ?? [];
          known = new Set((Array.isArray(metrics) ? metrics : []).map((m) => String(m?.id ?? "")));
        } catch {
          known = new Set();
        }
        if (known.size && !known.has(nextMetric)) {
          const sample = [...known].slice(0, 12).join("、");
          return {
            content: [
              {
                type: "text",
                text:
                  `指标「${nextMetric}」在这个方案里不存在。` +
                  `现有可用（前 12 个）：${sample}。先用 list_metrics 看全量。`,
              },
            ],
            details: { rejected: true },
          };
        }
        metricInfo = `指标改为「${nextMetric}」（旧数据会清空，接受后需要重新取数）。`;
      }

      const problem = blockPatchProblem(patch);
      if (problem) return rejected(problem);

      const patchText = Object.keys(patch).length
        ? `配置项 ${Object.keys(patch).join("、")} 一并更新。`
        : "";
      const sent = emitOp({
        stepId: _id,
        kind: "updateBlock",
        sectionId: String(sec.id),
        sectionTitle: sec.title,
        chapterId: String(chapter.id),
        blockIndex,
        ...(nextMetric ? { metric: nextMetric } : {}),
        ...(Object.keys(patch).length ? { patch } : {}),
        summary:
          `改「${sec.title}」的第 ${blockIndex} 个块：` +
          (nextMetric ? `绑定指标 ${nextMetric}` : Object.keys(patch).join("、")),
      });
      if (!sent) return unsentOp();
      return {
        content: [
          {
            type: "text",
            text:
              `已提交：改「${sec.title}」的第 ${blockIndex} 个块。${metricInfo}${patchText}` +
              `这是草稿改动，用户接受后还要自己点保存。`,
          },
        ],
        details: { sectionId: String(sec.id), blockIndex, metric: nextMetric || null, applied: false },
      };
    },
  });

  pi.registerTool({
    name: "set_block_title_short",
    label: "修改内容块标题",
    description: "修改表格、图表等内容块的标题。只提交标题提案，不改章节、小节、指标、列或数据。选中块用 selected。",
    parameters: schema.setBlockTitleShort,
    executionMode: "sequential",
    execute: async (_id, params) => {
      try {
        if (!profileRef.value) return needProfile("改内容块标题");
        const title = typeof params.title === "string" ? params.title.trim() : "";
        if (!title) return rejected("请提供非空的内容块标题。");
        const { target, chapter, section } = await shortTarget(shortBinding(), params.target);
        if (!["table", "chart", "ranked", "catalog", "pairs", "pairs_long", "stats", "findings"].includes(target.blockType)) {
          return rejected("这个块没有可单独显示的标题。请核对要改的是小节还是内容块。");
        }
        const block = section.blocks?.[target.blockIndex - 1];
        if (!block || block.type !== target.blockType || (block.title ?? block.config?.title ?? "") !== target.title) {
          return rejected("内容块已变化，请重新引用后再改标题。");
        }
        if (title === target.title) return rejected("标题没有变化，未提交。");
        return shortUpdate(_id, target, section, chapter, { title },
          `把「${target.title || target.sectionTitle + "第" + target.blockIndex + "块"}」的标题改为「${title}」`);
      } catch (e) {
        return rejected(e.message);
      }
    },
  });

  pi.registerTool({
    name: "set_metric_short",
    label: "按短参数换指标",
    description: "用本轮 b/m 短参数给内容块换指标。只接受短参数，不接受真实 id、路径或任意配置。",
    parameters: schema.setMetricShort,
    executionMode: "sequential",
    execute: async (_id, params) => {
      try {
        const profile = profileRef.value;
        if (!profile) return needProfile("换指标");
        const binding = shortBinding();
        const { target, chapter, section } = await shortTarget(binding, String(params.target));
        const metric = resolveMetric(binding, String(params.metric));
        if (target.blockType !== "chart") return rejected("换指标只支持已有图表块，其他块请改用属性面板。");
        if (metric === target.metric) return rejected("目标已经绑定这个指标，无需修改。");
        let definitions;
        try {
          const doc = await get(`/api/profiles/${encodeURIComponent(profile)}`);
          definitions = doc?.parts?.metrics?.metrics ?? doc?.metrics ?? [];
        } catch {
          return rejected("指标目录读取失败，无法确认新指标和输出映射，未提交。");
        }
        if (!Array.isArray(definitions) || !definitions.length) {
          return rejected("指标目录为空，无法确认新指标和输出映射，未提交。");
        }
        const known = new Map(definitions.map(item => [String(item?.id ?? ""), item]));
        const nextDef = known.get(metric);
        const oldDef = known.get(target.metric);
        if (!nextDef) return rejected("指标短参数指向的指标已不存在，未提交。");
        if (!target.metric || !oldDef) return rejected("原图表指标定义不可用，无法确认输出映射，未提交。");
        if (String(oldDef.module ?? "") !== String(nextDef.module ?? "")) {
          return rejected("新旧指标的输出映射不同，无法原样保留行、标签和值配置，未提交。");
        }
        return shortUpdate(_id, target, section, chapter, { metric }, `把「${target.title || target.sectionTitle}」改为指标 ${params.metric}`);
      } catch (e) {
        return rejected(e.message);
      }
    },
  });

  pi.registerTool({
    name: "set_table_columns_short",
    label: "按短参数选表格列",
    description: "用本轮 b/c 短参数选择并排列表格列。列配置由 DAT 从原块复制，模型不能传列定义。",
    parameters: schema.setTableColumnsShort,
    executionMode: "sequential",
    execute: async (_id, params) => {
      try {
        if (!profileRef.value) return needProfile("选表格列");
        const binding = shortBinding();
        const targetRef = String(params.target);
        const { target, chapter, section } = await shortTarget(binding, targetRef);
        const columns = resolveColumns(binding, targetRef, params.columns);
        const problem = blockPatchProblem({ columns });
        if (problem) return rejected(problem);
        return shortUpdate(_id, target, section, chapter, { columns }, `调整「${target.title || target.sectionTitle}」的表格列`);
      } catch (e) {
        return rejected(e.message);
      }
    },
  });
}
