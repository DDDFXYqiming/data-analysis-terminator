import type { Block } from "./types";

export const stageProfile = "mock_story_stage";
export const steps = [
  { id: "open", part: 1, target: '[data-tour="stage"]', title: "从白鹭剧院开始", text: "六月少卖了 860 张票，剧场却坐得更满。点开这份示例，看看发生了什么。" },
  { id: "read", part: 2, target: '[data-tour="figures"]', title: "票少了，上座率却高了", text: "五月售票 5,680 张，六月只有 4,820 张。同期上座率从 79% 升到了 88%。", next: "换个角度看" },
  { id: "edit", part: 3, target: '[data-tour="edit"]', title: "试着改一张图", text: "点「编辑模板」。接下来的改动只在这份体验副本里生效。" },
  { id: "select", part: 3, target: '[data-tour="sales"]', title: "选中每月售票量", text: "点一下柱状图，在右侧打开它的图表属性。" },
  { id: "line", part: 3, target: '[data-tour="line"]', title: "把柱状图改成折线图", text: "选择「折线」，看看哪一个月是上半年的高点。" },
  { id: "browse", part: 4, target: '[data-tour="catalog"]', title: "五月见顶，六月回落", text: "想知道两个月具体差了多少？打开「模块库」，找一个能比较相邻月份的分析方法。" },
  { id: "module", part: 4, target: '[data-module="monthly_comparison"] .catalog-card-head', title: "找到月度对比", text: "点开这个模块。它可以比较本月和上月的数值，算出变化量和变化幅度。" },
  { id: "ask", part: 5, target: '[data-tour="quote"]', title: "带着模块提问", text: "点「问问 AI」，把月度对比带进对话。体验中只使用示例回复，不会调用模型。" },
  { id: "send", part: 5, target: '[data-tour="question"]', title: "追问背后的原因", text: "问题已经填好了。点发送，看看怎样区分数据能证明的事实和还需核实的原因。" },
  { id: "answer", part: 5, target: '[data-tour="reply"]', title: "比较两个不同的量", text: "售票量是张数，上座率还取决于可售座位数。把这个发现带回报告吧。", next: "返回编辑器" },
  { id: "generate", part: 6, target: '[data-tour="generate"]', title: "生成一份票务简报", text: "点「生成报告」，把刚改好的折线图和分析一起做成 HTML 文件。它只保存在本机，不写入报告档案。" },
] as const;
export type TourStep = (typeof steps)[number]["id"];
export type TourState = "welcome" | TourStep | "complete";
export const tourKey = "dat.home.stageTour.v1";

export function readProgress(storage: Pick<Storage, "getItem">): TourStep | undefined {
  try {
    const saved = storage.getItem(tourKey);
    return steps.find(step => step.id === saved)?.id;
  } catch { return undefined; }
}

export function firstVisit(storage: Storage) {
  try {
    if (storage.getItem(tourKey) !== null || storage.getItem("dat.home.onboarding.open") !== null) return false;
    for (let i = 0; i < storage.length; i++) {
      if (/^dat\.(report\.(open|save)\.|edit\.v1:|home\.shelf$)/.test(storage.key(i) ?? "")) return false;
    }
    return true;
  } catch { return false; }
}

export type Month = { sales: number; occupancy: number };

// Only numeric results from the signed first-party example enter the offline document.
export function stageMonths(sales: Block, occupancy: Block): Month[] {
  function values(block: Block, metric: string) {
    const rows = block.data?.rows;
    if (block.metric !== metric || !Array.isArray(rows) || rows.length !== 6) throw new Error("示例数据不完整");
    return rows.map((row, i) => {
      if (row?.group !== `2026-0${i + 1}` || !Number.isFinite(row.actual)) throw new Error("示例月份或数值已变化");
      return row.actual as number;
    });
  }
  const tickets = values(sales, "stage_volume"), rates = values(occupancy, "stage_quality");
  if (tickets[4] !== 5680 || tickets[5] !== 4820 || rates[4] !== 79 || rates[5] !== 88) throw new Error("票务示例已变化");
  return tickets.map((sales, i) => ({ sales, occupancy: rates[i] }));
}

export const question = "六月少卖了 860 张票，为什么上座率反而提高了？";
export const reply = "六月售票量环比下降 15.1%，上座率却提高了 9 个百分点。若可售座位减少得更快，就会出现这样的变化。还需要核对场次数和每场开放的座位数，才能确认原因。";

export function stageDocument(months: Month[]) {
  const points = months.map(({ sales }, i) => ({ x: 58 + i * 116, y: 216 - sales / 32, sales }));
  return `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>白鹭剧院 · 上半年票务简报（虚构）</title><style>
body{max-width:750px;margin:6vh auto;padding:0 5vw;font:16px/1.8 system-ui,sans-serif;color:#1c3a50}small{color:#637b8a}h1{font-size:clamp(23px,4vw,32px);line-height:1.4}h2{font-size:16px;margin:28px 0 6px}svg{display:block;width:100%;background:#f8fafb;border-radius:10px}text{fill:#335069;font-size:15px;text-anchor:middle}table{width:100%;border-collapse:collapse;text-align:right;font-size:clamp(10px,2vw,14px)}th,td{padding:.4em .2em;border-bottom:1px solid #dce5ea}th:first-child{text-align:left}</style>
<small>DAT　/　白鹭剧院　·　2026 年上半年　·　虚构示例</small>
<h1>少卖了 860 张票，剧场却坐得更满</h1><p>五月售出 5,680 张票，六月售出 4,820 张。同期上座率从 79% 升到 88%。</p>
<h2>每月售票量（张）</h2><svg role="img" aria-label="一至六月售票趋势，五月最高" viewBox="0 0 696 260">
<path stroke="#d9e4ea" d="M35 216H661"/><polyline fill="none" stroke="#9c5361" stroke-width="3" points="${points.map(p => `${p.x},${p.y}`).join(" ")}"/>
${points.map(({x,y,sales},i) => `<circle cx="${x}" cy="${y}" r="5" fill="#9c5361"/><text x="${x}" y="${y-14}">${sales.toLocaleString("zh-CN")}</text><text x="${x}" y="241">${i+1}月</text>`).join("")}</svg>
<table><tr><th>月份</th>${months.map((_, i) => `<th>${i+1} 月</th>`).join("")}</tr><tr><th>售票量</th>${months.map(m => `<td>${m.sales}</td>`).join("")}</tr><tr><th>上座率</th>${months.map(m => `<td>${m.occupancy}%</td>`).join("")}</tr></table>
<h2>上座率为什么升高？</h2><p>${reply}</p><small>数据来自 DAT 内置虚构示例，仅供练习。</small></html>`;
}
