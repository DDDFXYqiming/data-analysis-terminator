import { useState } from "react";
import { Button, Input, InputNumber, Select } from "antd";
import {
  defaultRanges, directionRule, rangeLegend, rangeRule, type Direction, type Ranges, type Tone,
} from "../tableCellMarks";

interface Props {
  name: string;
  value: unknown;
  change: (rule: Ranges | Direction | undefined) => void;
}

export function TableCellMarkEditor({ name, value, change }: Props) {
  const [error, setError] = useState("");
  const ranges = rangeRule(value);
  const direction = directionRule(value);
  const mode = ranges ? "ranges" : direction ? "direction" : "";
  const apply = (next: Ranges) => {
    if (!rangeRule(next)) {
      setError("分界必须从小到大且不能重复，原规则未更改。");
      return;
    }
    setError("");
    change(next);
  };
  const patchCut = (i: number, cut: Ranges["cuts"][number]) =>
    ranges && apply({ ...ranges, cuts: ranges.cuts.map((old, j) => j === i ? cut : old) });
  const patchLevel = (i: number, level: Partial<Ranges["levels"][number]>) =>
    ranges && apply({ ...ranges, levels: ranges.levels.map((old, j) => j === i ? { ...old, ...level } : old) });
  const removeCut = (i: number) => ranges && apply({
    ...ranges, cuts: ranges.cuts.filter((_, j) => j !== i), levels: ranges.levels.filter((_, j) => j !== i + 1),
  });
  const lastCut = ranges?.cuts[ranges.cuts.length - 1].at;
  const nextCut = lastCut === undefined ? 0 : lastCut + Math.max(1, Math.abs(lastCut) * 0.15);
  const modeChange = (m: string) => {
    setError("");
    change(m === "ranges" ? defaultRanges() : m === "direction"
      ? { mode: "direction", good: "none", tolerance: 0 } : undefined);
  };
  return (
    <fieldset className="ins-cell-mark">
      <legend>数值标记</legend>
      <Select size="small" aria-label={`数值标记 ${name}`} value={mode} onChange={modeChange}
        options={[
          { value: "", label: "不标记" },
          { value: "ranges", label: "区间着色" },
          { value: "direction", label: "变化箭头" },
        ]} />
      {value != null && !mode && <p role="alert">保存的标记规则无效。可重新选择类型。</p>}
      {ranges && <>
        <small>同一分界值只能归上一档或下一档；使用原数值判断。</small>
        {ranges.cuts.map((cut, i) => (
          <div className="ins-cell-mark-row" key={i}>
            <InputNumber size="small" aria-label={`分界 ${i + 1} ${name}`} value={cut.at}
              onChange={at => { if (at !== null) patchCut(i, { ...cut, at }); }} />
            <Select size="small" aria-label={`边界归属 ${i + 1} ${name}`} value={cut.equal}
              onChange={(equal: "lower" | "upper") => patchCut(i, { ...cut, equal })}
              options={[{ value: "upper", label: "等于时归高一档" }, { value: "lower", label: "等于时归低一档" }]} />
            {ranges.cuts.length > 1 && <Button size="small" onClick={() => removeCut(i)}
              aria-label={`删除分界 ${i + 1} ${name}`}>删</Button>}
          </div>
        ))}
        {error && <p role="alert">{error}</p>}
        {ranges.cuts.length < 5 && Number.isFinite(nextCut) && <Button size="small"
          onClick={() => apply({
            ...ranges, cuts: [...ranges.cuts, { at: nextCut, equal: "upper" }],
            levels: [...ranges.levels, { label: "", tone: "neutral" }],
          })}>新增分界</Button>}
        {rangeLegend(ranges).map((level, i) => (
          <div className="ins-cell-mark-level" key={i}>
            <small className={`data-mark is-${level.tone}`}>{level.bounds}</small>
            <div className="ins-cell-mark-row">
              <Input size="small" aria-label={`等级文字 ${i + 1} ${name}`} maxLength={24}
                placeholder={`第 ${i + 1} 档`} value={ranges.levels[i].label}
                onChange={e => patchLevel(i, { label: e.target.value })} />
              <Select size="small" aria-label={`等级颜色 ${i + 1} ${name}`} value={level.tone}
                onChange={(tone: Tone) => patchLevel(i, { tone })}
                options={[{ value: "bad", label: "暖色" }, { value: "neutral", label: "中性色" }, { value: "good", label: "冷绿" }]} />
            </div>
          </div>
        ))}
      </>}
      {direction && <>
        <Select size="small" aria-label={`向好方向 ${name}`} value={direction.good}
          onChange={(good: Direction["good"]) => change({ ...direction, good })}
          options={[
            { value: "none", label: "只标方向" },
            { value: "up", label: "上升为改善" },
            { value: "down", label: "下降为改善" },
          ]} />
        <label className="ins-cell-mark-row"><span>持平容差（原值单位）</span>
          <InputNumber size="small" aria-label={`持平容差 ${name}`} min={0} value={direction.tolerance}
            onChange={tolerance => { if (tolerance !== null && Number.isFinite(tolerance) && tolerance >= 0) change({ ...direction, tolerance }); }} />
        </label>
        <small>按原数值判断。真实零、容差内变化、无可比值分别显示。</small>
      </>}
    </fieldset>
  );
}
