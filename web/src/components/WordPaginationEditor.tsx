import { Button } from "antd";
import { isRow } from "../chartData";
import type { Block } from "../types";
import type { TablePropertyField } from "./TableOutputEditor";

const LABELS = {
  body: "正文段落",
  caption: "题注",
  note: "表注或图注",
} as const;
const FLAGS = [
  ["page_before", "段前分页"], ["keep_next", "与下一段同页"], ["keep_lines", "保持段内各行同页"],
] as const;
const OPTIONS = [
  ["inherit", "沿用默认"], ["on", "开启"], ["off", "关闭"],
] as const;

export function WordPaginationEditor({ block, Field, update }: {
  block: Block; Field: TablePropertyField; update: (patch: Record<string, unknown>) => void;
}) {
  const type = block.type;
  // These chart types publish a separate readable analysis between the title and chart.
  const separateChartExplanation = type === "chart" &&
    ["combo", "pareto", "funnel", "waterfall", "scatter", "sunburst", "treemap"].includes(String(block.config.chart_type));
  const slots: (keyof typeof LABELS)[] = type === "table" || type === "chart" ?
    (separateChartExplanation ? ["note"] : ["caption", "note"]) :
    ["text","template","scope"].includes(type) ? ["body"] : [];
  if (!slots.length || block.config.ledger_only) return null;
  const layout = isRow(block.config.word_pagination) ? block.config.word_pagination : {};
  const patch = (slot: string, value: unknown) => {
    const next = {...layout};
    if (value !== undefined) next[slot] = value;
    else delete next[slot];
    update({word_pagination: Object.keys(next).length ? next : undefined});
  };
  return <>
    {slots.map(slot => {
      const settings = isRow(layout[slot]) ? layout[slot] : {};
      const label = slot === "caption" ? (type === "chart" ? "图题" : "表题") :
        slot === "note" ? (type === "chart" ? "图注" : "表注") : LABELS[slot];
      return <div key={slot}>
        {FLAGS.map(([key, title]) => {
          const name = label + title;
          return <Field key={key} label={name}>
            <select aria-label={name} value={settings[key] === true ? "on" : settings[key] === false ? "off" : "inherit"}
              onChange={event => {
                const next = {...settings};
                const value = event.target.value;
                if (value === "inherit") delete next[key]; else next[key] = value === "on";
                patch(slot, Object.keys(next).length ? next : undefined);
              }}>
              {OPTIONS.map(([value, text]) => <option key={value} value={value}>{text}</option>)}
            </select>
          </Field>;
        })}
      </div>;
    })}
    {type === "chart" && ["heat","bar","barh","line"].includes(String(block.config.chart_type || "bar")) &&
      <Field label="Word 图文同页">
        <select aria-label="Word 图文同页" value={layout.figure_group === true ? "on" : "inherit"}
          onChange={event=>patch("figure_group",event.target.value==="on" ? true : undefined)}>
          <option value="inherit">沿用默认</option>
          <option value="on">尽量同页摆放</option>
        </select>
        <p className="ins-hint">优先把本图的导引、图题、图片和图注放在一起；说明过长可合理换页。</p>
      </Field>}
    {type === "table" && <Field label="Word 数据行跨页">
      <select aria-label="Word 数据行跨页" value={String(layout.data_rows || "inherit")} onChange={event =>
        patch("data_rows", event.target.value === "inherit" ? undefined : event.target.value)}>
        <option value="inherit">沿用默认</option>
        <option value="allow">允许数据行跨页</option>
        <option value="keep_short">短行尽量不拆，长行可跨页</option>
      </select>
    </Field>}
    <p className="ins-hint">仅影响下载的 Word。正文设置只作用于本块开头的正文或标题，不延伸到后面的段落。</p>
    {separateChartExplanation && <p className="ins-hint">此图型的图题与图之间有独立业务说明，目前只支持图注设置。</p>}
    {Object.keys(layout).length > 0 && <Button size="small" onClick={()=>update({word_pagination:undefined})}>恢复 Word 默认分页</Button>}
  </>;
}
