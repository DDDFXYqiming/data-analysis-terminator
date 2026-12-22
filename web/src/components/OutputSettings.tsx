import { useCallback, useEffect, useRef, useState } from "react";
import {
  Alert,
  Button,
  Checkbox,
  Input,
  InputNumber,
  Modal,
  Select,
  Spin,
  Tabs,
  Tooltip,
  message,
} from "antd";
import { DeleteOutlined, PlusOutlined, RightOutlined, SettingOutlined, ControlOutlined, LockOutlined } from "@ant-design/icons";
import { fetchProfile, saveProfile } from "../api";
import { NumberDisplayFields } from "./NumberDisplayFields";
import { displayRuleProblem, type DisplayCategory, type DisplayPolicy } from "../numberDisplay";
import { reportPalette } from "../palette";
import "./OutputSettings.css";
import WordStyleImport from "./WordStyleImport";
import { applyWordStyle } from "../wordStyle";

const formats = { markdown: "Markdown", html: "HTML", docx: "Word" };
type Format = keyof typeof formats;
const kinds = Object.keys(formats) as Format[];
const extensions = { markdown: "md", html: "html", docx: "docx" };
type Output = { key?: string; filename: string; chapter?: string | null };
type Font = { asiatype?: string; latin?: string; size?: number; line_spacing?: number; line_spacing_pt?: number; first_line_chars?: number; align?: string; bold?: boolean; space_before_pt?: number; space_after_pt?: number };
type Docx = {
  preset?: string;
  page?: { size?: string; orientation?: "portrait" | "landscape"; margin_cm?: number[] };
  fonts?: { heading?: Font; body?: Font; levels?: Font[] };
  table?: {
    style?: string;
    font_size?: number;
    width?: string;
    dense_size?: number;
    line_spacing_pt?: number;
    header_bold?: boolean;
    repeat_header_row?: boolean;
    repeat_table_context?: boolean;
    segment_rows?: number;
  };
  template?: string;
  header_text?: string;
  footer?: { page_number?: boolean };
  toc?: boolean;
  charts?: boolean;
};
type Report = {
  chapters?: { id: string; title: string }[];
  outputs?: Partial<Record<Format, Output[]>>;
};
type Render = { markdown?: { layout?: string }; theme?: { publication?: string; primary_color?: string; font_family?: string }; docx?: Docx; number_display?: DisplayPolicy; ledger_directory?: boolean; ledger_business_directory?: boolean };
type Draft = { report: Report; render: Render };

function withFormat(draft: Draft, kind: Format): Draft {
  const outputs = draft.report.outputs ?? {};
  const all = kinds.flatMap(k => outputs[k] ?? []);
  let n = 1;
  const name = () => `report${n === 1 ? "" : "_" + n}.${extensions[kind]}`;
  while (all.some(f => f.key === `${kind}_${n}` || f.filename.toLowerCase() === name())) n++;
  const file = { key: `${kind}_${n}`, chapter: null, filename: name() };
  return {
    ...draft,
    report: { ...draft.report, outputs: { ...outputs, [kind]: [...(outputs[kind] ?? []), file] } },
  };
}

function readParts(parts: Record<string, unknown>): Draft {
  if (!parts.report || typeof parts.report !== "object") throw Error("找不到报告配置");
  const report = parts.report as Report;
  for (const kind of kinds) {
    const files = report.outputs?.[kind] ?? [];
    if (!Array.isArray(files) || files.some((f) => typeof f?.filename !== "string")) {
      throw Error(`${formats[kind]} 输出列表缺少有效文件名`);
    }
  }
  return { report, render: (parts.render ?? {}) as Render };
}

function problem({ report, render }: Draft, original?: Draft): string {
  const keys = new Set(["ledger"]);
  const names = new Set<string>();
  for (const kind of kinds) {
    for (const file of report.outputs?.[kind] ?? []) {
      const name = file.filename.trim().toLowerCase();
      if (
        !name.endsWith(`.${extensions[kind]}`) ||
        name.length <= extensions[kind].length + 1 ||
        /[\\/:*?"<>|\x00-\x1f]/.test(name) ||
        /^(con|prn|aux|nul|com\d|lpt\d)\./i.test(name) ||
        /[{}]/.test(name.replace(/\{[a-z_][a-z0-9_]*\}/g, "")) ||
        file.filename !== file.filename.trim()
      ) {
        return `请填写有效的 ${formats[kind]} 文件名，保留 .${extensions[kind]} 后缀，不含目录`;
      }
      if (names.has(name)) return `文件名重复，请修改 ${name}`;
      names.add(name);
      if (keys.has(file.key ?? "")) return "文件标识重复，可能覆盖成品，请检查输出配置";
      keys.add(file.key ?? "");
      if (file.chapter && !report.chapters?.some((c) => c.id === file.chapter))
        return `${name} 对应的章节已不存在，请重新选择`;
    }
  }
  if (!report.outputs?.markdown?.length) return "请至少保留一个 Markdown 文件";
  const displayProblem = [render.number_display?.global,...Object.values(render.number_display?.categories ?? {})]
    .map(rule=>rule && displayRuleProblem(rule)).find(Boolean);
  if (displayProblem) return displayProblem;
  const theme = render.theme;
  if (theme?.primary_color != null && !/^#[0-9a-f]{6}$/i.test(theme.primary_color))
    return "主色请使用六位十六进制色值";
  if (theme?.font_family && /[;{}<>\r\n]/.test(theme.font_family)) return "请只填写字体名称";
  const template = render.docx?.template;
  if (template && template !== original?.render.docx?.template &&
      (!/\.docx$/i.test(template) || /[\\/:*?"<>|]/.test(template)))
    return "请填写当前配置目录中的 .docx 模板文件名";
  return "";
}

const layouts = {
  html: [
    ["journal","清朗简报","白底、左侧目录，适合日常阅读"],
    ["paper","书卷长文","暖白纸色与衬线标题，适合深度阅读"],
    ["bulletin","统计公报","居中题头、黑白细线，适合正式发布与打印"],
    ["business","经营汇报","蓝灰章标、重点摘要与数据表，适合管理层"],
    ["digest","内部简报","紧凑单栏、页首目录，适合高密度通报"],
  ],
  docx: [
    ["formal","正式中文","仿宋 16 磅、固定 28 磅，按参考稿排版"],
    ["bulletin","统计公报","宋体 14 磅、固定 24 磅，居中题头与三线表"],
    ["business","经营汇报","雅黑 11 磅、蓝灰标题，细网格与分层表头"],
    ["digest","内部简报","宋体 11 磅、窄页边距，紧凑三线表"],
    ["standard","常规办公","宋体 10.5 磅、1.5 倍行距，按内容分配表宽"],
  ],
  markdown: [
    ["report","完整报告","分级标题与文字图表，兼顾预览和原文"],
    ["brief","要点简报","突出章节导语，图表转为紧凑数据清单"],
    ["archive","归档文档","章节索引、统计范围与分隔线，便于检索"],
  ],
} as const;

function wordPreset(d:Docx,preset:string):Docx {
  const formal=preset==="formal", bulletin=preset==="bulletin", business=preset==="business";
  const standard=preset==="standard", compact=preset==="digest";
  const latin=business?"Arial":"Times New Roman";
  const faces=formal?["华文中宋","黑体","楷体_GB2312"]:bulletin?["小标宋","黑体","楷体"]:business?["微软雅黑","微软雅黑","微软雅黑"]:["黑体","黑体","黑体"];
  const sizes=formal?[22,16,16]:bulletin?[22,16,14]:business?[22,16,13]:[17,13,11];
  const levels=standard?[]:faces.map((asiatype,i)=>({
    asiatype,latin,size:sizes[i],bold:formal?i===2:business||i!==0,
    align:i===0&&(formal||bulletin)?"center":"left",
    space_before_pt:i===0?0:compact?5:i===1?14:7,space_after_pt:i?0:compact?6:14,
  }));
  return {...d,preset,
    page:{...d.page,size:"A4",margin_cm:formal?[2.54,2.54,3.17,3.17]:bulletin?[3,2.8,2.8,2.6]:
      compact?[1.8,1.8,2,2]:business?[2.2,2.2,2.4,2.4]:[2.5,2.5,2.5,2]},
    fonts:{...d.fonts,levels,heading:{asiatype:"黑体",latin:"Arial",size:16},
      body:{asiatype:formal?"仿宋_GB2312":business?"微软雅黑":"宋体",latin,
        size:formal?16:bulletin?14:standard?10.5:11,first_line_chars:formal||bulletin?2:0,
        line_spacing:compact?1.2:1.5,line_spacing_pt:formal?28:bulletin?24:0}},
    table:{...d.table,width:standard?"auto":"full",style:formal||business?"grid":"three_line",
      font_size:formal||bulletin?10.5:business?10:9,dense_size:standard?0:9,
      line_spacing_pt:formal||bulletin?16:business?15:0,repeat_header_row:true,header_bold:true},
  };
}

function PlanColor({draft, update}: {draft: Draft; update: (draft: Draft) => void}) {
  const theme = draft.render.theme ?? {};
  const value = theme.primary_color ?? "";
  const color = /^#[0-9a-f]{6}$/i.test(value) ? value : reportPalette.primaryDeep;
  const change = (primary_color: string) => update({
    ...draft, render: {...draft.render, theme: {...theme, primary_color: primary_color || undefined}},
  });
  return <section className="output-color" aria-label="方案主色">
    <svg width="62" height="40" viewBox="0 0 62 40" aria-hidden="true" style={{color}}>
      {[14,24,18,34,28].map((height,index) =>
        <rect key={index} x={index*13} y={37-height} width="9" height={height} rx="2"
          fill="currentColor" opacity={index===3?1:0.26+index*0.1}/>)}
    </svg>
    <div><strong>方案主色</strong>
      <small>用于网页报告和跟随主题色的画布图表。单独设色的图表保持原色。</small>
    </div>
    <Input aria-label="方案主色色值" value={value} placeholder="默认主色"
      onChange={e=>change(e.target.value.trim())}
      prefix={<input type="color" aria-label="选取主色" value={color} onChange={e=>change(e.target.value)} />}/>
  </section>;
}

function TemplateChoices({draft, update, toggle, saving}: {
  draft: Draft; update: (draft: Draft) => void; toggle: (key: Format, enabled: boolean) => void; saving: boolean;
}) {
  const {render} = draft;
  const chosen = {html:render.theme?.publication??"journal",markdown:render.markdown?.layout??"report",docx:render.docx?.preset};
  return <section className="output-templates" aria-label="输出格式与模板">
    <strong>输出格式与模板</strong>
    {(["html","docx","markdown"] as const).map(key=>{
      const list = draft.report.outputs?.[key] ?? [];
      const enabled = !!list.length;
      const custom = list.length > 1 || !!list[0]?.chapter;
      const label = formats[key];
      const options = layouts[key].map(([value,title])=>({value,label:title}));
      const selected = layouts[key].find(item=>item[0]===chosen[key]);
      return <div key={key} className="output-template">
        <Checkbox checked={enabled} disabled={saving || custom || (key==="markdown" && enabled)}
          onChange={e=>toggle(key,e.target.checked)}>{label}</Checkbox>
        <Select aria-label={label+" 模板"} disabled={!enabled || saving} placeholder="沿用方案排版" value={chosen[key]}
          options={options} onChange={value=>{
            const patch=key==="docx"?{docx:wordPreset(render.docx??{},value)}:
              key==="html"?{theme:{...render.theme,publication:value}}:{markdown:{...render.markdown,layout:value}};
            update({...draft,render:{...render,...patch}});
          }}/>
        <span>{!enabled ? "未启用" : <>
          {custom ? "分章文件请在下方调整 · " : key==="markdown" ? "必需 · " : ""}
          {selected?.[2]??"沿用现有字体、页边距和表格设置"}
        </>}</span>
      </div>;
    })}
    {!!draft.report.outputs?.docx?.length && <small>切换 Word 模板会替换当前排版。</small>}
  </section>;
}

function WordOptions({ value: d, change }: { value: Docx; change: (patch: Docx) => void }) {
  const margins = d.page?.margin_cm ?? [2.5, 2.5, 2.5, 2];
  const check = (name: string, value: boolean, set: (v: boolean) => void) => (
    <Checkbox checked={value} onChange={(e) => set(e.target.checked)}>
      {name}
    </Checkbox>
  );
  return (
    <>
      <h4>页面与模板</h4>
      <div className="output-grid">
        <label>
          纸张
          <Select
            aria-label="纸张"
            value={d.page?.size ?? "A4"}
            options={[{ value: "A4" }, { value: "A3" }]}
            onChange={(size) => change({ page: { ...d.page, size } })}
          />
        </label>
        <label>
          纸张方向
          <Select aria-label="纸张方向" value={d.page?.orientation ?? "inherit"}
            options={[{value:"inherit",label:"沿用模板或纵向"},{value:"portrait",label:"纵向"},{value:"landscape",label:"横向"}]}
            onChange={(value: "inherit" | "portrait" | "landscape") => change({
              page: {...d.page,orientation:value === "inherit" ? undefined : value}})}/>
        </label>
        <label>
          模板文件
          <Input
            placeholder="配置目录中的 .docx，留空用默认模板"
            value={d.template ?? ""}
            onChange={(e) => change({ template: e.target.value })}
          />
        </label>
        <label>
          页眉
          <Input
            placeholder="可使用 {report_title}"
            value={d.header_text ?? ""}
            onChange={(e) => change({ header_text: e.target.value })}
          />
        </label>
      </div>
      <div className="output-grid margins">
        {["上", "下", "左", "右"].map((side, i) => (
          <label key={side}>
            {side}边距（厘米）
            <InputNumber
              aria-label={`${side}边距`}
              min={0}
              max={8}
              step={0.1}
              value={margins[i]}
              onChange={(v) => {
                if (v !== null)
                  change({
                    page: { ...d.page, margin_cm: margins.map((m, j) => (j === i ? v : m)) },
                  });
              }}
            />
          </label>
        ))}
      </div>
      <h4>字体与表格</h4>
      {(["heading", "body"] as const).filter(k=>k==="body" || !d.fonts?.levels?.length).map((key) => {
        const heading = key === "heading";
        const title = heading ? "标题" : "正文";
        const font = d.fonts?.[key] ?? {};
        const set = (part: Font) => change({ fonts: { ...d.fonts, [key]: { ...font, ...part } } });
        return (
          <div key={key} className="output-grid">
            <label>
              {title}中文字体
              <Input
                value={font.asiatype ?? (heading ? "黑体" : "宋体")}
                onChange={(e) => set({ asiatype: e.target.value })}
              />
            </label>
            <label>
              {title}西文字体
              <Input
                value={font.latin ?? (heading ? "Arial" : "Times New Roman")}
                onChange={(e) => set({ latin: e.target.value })}
              />
            </label>
            <label>
              {title}字号（磅）
              <InputNumber
                min={6}
                max={72}
                step={0.5}
                value={font.size ?? (heading ? 16 : 10.5)}
                onChange={(v) => v !== null && set({ size: v })}
              />
            </label>
          </div>
        );
      })}
      <div className="output-grid">
        <label>正文行距
          <Select aria-label="行距类型" value={d.fonts?.body?.line_spacing_pt?"fixed":"multiple"}
            options={[{value:"fixed",label:"固定磅值"},{value:"multiple",label:"倍数行距"}]}
            onChange={mode=>change({fonts:{...d.fonts,body:{...d.fonts?.body,line_spacing_pt:mode==="fixed"?28:0}}})}/>
        </label>
        {d.fonts?.body?.line_spacing_pt ? <label>固定行距（磅）
          <InputNumber min={8} max={120} value={d.fonts.body.line_spacing_pt}
            onChange={v=>v!==null && change({fonts:{...d.fonts,body:{...d.fonts?.body,line_spacing_pt:v}}})}/>
        </label> : <label>正文行距（倍）
          <InputNumber min={0.5} max={5} step={0.1} value={d.fonts?.body?.line_spacing??1.5}
            onChange={v=>v!==null && change({fonts:{...d.fonts,body:{...d.fonts?.body,line_spacing:v}}})}/>
        </label>}
        <label>正文首行缩进（字）
          <InputNumber min={0} max={8} step={0.25} value={d.fonts?.body?.first_line_chars??0}
            onChange={v=>v!==null && change({fonts:{...d.fonts,body:{...d.fonts?.body,first_line_chars:v}}})}/>
        </label>
        <label>正文段前（磅）
          <InputNumber min={0} max={100} value={d.fonts?.body?.space_before_pt}
            onChange={v=>change({fonts:{...d.fonts,body:{...d.fonts?.body,space_before_pt:v??undefined}}})}/>
        </label>
        <label>正文段后（磅）
          <InputNumber min={0} max={100} value={d.fonts?.body?.space_after_pt??0}
            onChange={v=>v!==null && change({fonts:{...d.fonts,body:{...d.fonts?.body,space_after_pt:v}}})}/>
        </label>
        <label>表格宽度
          <Select aria-label="表格宽度" value={d.table?.width??"auto"}
            options={[{value:"auto",label:"按内容分配"},{value:"full",label:"统一铺满版心"}]}
            onChange={width=>change({table:{...d.table,width}})}/>
        </label>
        <label>
          表格样式
          <Select
            value={d.table?.style ?? "three_line"}
            options={[
              { value: "three_line", label: "三线表" },
              { value: "grid", label: "网格表" },
            ]}
            onChange={(style) => change({ table: { ...d.table, style } })}
          />
        </label>
        <label>
          表格字号（磅）
          <InputNumber
            min={6}
            max={48}
            step={0.5}
            value={d.table?.font_size ?? 9}
            onChange={(v) => v !== null && change({ table: { ...d.table, font_size: v } })}
          />
        </label>
      </div>
      <details>
        <summary>分级标题字体与间距</summary>
        {["报告标题","章标题","小节标题"].map((name,i)=>{
          const levels=Array.from({length:Math.max(3,d.fonts?.levels?.length??0)},(_,j)=>d.fonts?.levels?.[j]??
            {...d.fonts?.heading,size:Math.max(9,(d.fonts?.heading?.size??16)-2*j),bold:true});
          const level=levels[i];
          const set=(patch:Font)=>change({fonts:{...d.fonts,levels:levels.map((v,j)=>j===i?{...v,...patch}:v)}});
          return <div className="output-grid" key={name}>
            <label>{name}<Input value={level.asiatype??d.fonts?.heading?.asiatype??"黑体"} onChange={e=>set({asiatype:e.target.value})}/></label>
            <label>字号（磅）<InputNumber min={6} max={72} value={level.size} onChange={v=>v!==null&&set({size:v})}/></label>
            <label>段前（磅）<InputNumber min={0} max={100} value={level.space_before_pt} onChange={v=>v!==null&&set({space_before_pt:v})}/></label>
            <label>段后（磅）<InputNumber min={0} max={100} value={level.space_after_pt} onChange={v=>v!==null&&set({space_after_pt:v})}/></label>
          </div>;
        })}
      </details>
      <div className="output-flags">
        {check("表头加粗", d.table?.header_bold ?? true, (header_bold) =>
          change({ table: { ...d.table, header_bold } }),
        )}
        {check("跨页重复表头", d.table?.repeat_header_row ?? true, (repeat_header_row) =>
          change({ table: { ...d.table, repeat_header_row } }),
        )}
        {check("跨页保留表题和展示行数", d.table?.repeat_table_context ?? false, (repeat_table_context) =>
          change({ table: { ...d.table, repeat_table_context } }),
        )}
        {check("页码", d.footer?.page_number ?? true, (page_number) =>
          change({ footer: { ...d.footer, page_number } }),
        )}
        {check("目录", d.toc ?? false, (toc) => change({ toc }))}
        {check("图表", d.charts ?? true, (charts) => change({ charts }))}
      </div>
      {d.table?.repeat_table_context && <p>独立的有标题表格会随表头重复表题和已展示的行数。并排表格不重复；实际分页以下载的 Word 文件为准。</p>}
      <div className="output-flags">
        {check("长表添加续表分段", !!d.table?.segment_rows, (enabled) =>
          change({ table: { ...d.table, segment_rows: enabled ? 15 : 0 } }),
        )}
        {!!d.table?.segment_rows && <label>每段参考行数
          <InputNumber aria-label="每段参考行数" min={5} max={200} precision={0} value={d.table.segment_rows}
            onChange={value => value !== null && change({ table: { ...d.table, segment_rows: value } })} />
        </label>}
      </div>
      {!!d.table?.segment_rows && <p>在启用重复表头的独立有标题长表中，显示续表题与各段行数范围；
        合并组可让段落超过参考行数。同一段可能跨多页，不表示每页起止行。
        并排表仍保持原样；绑定台账的普通表会按各段核对。</p>}
    </>
  );
}

export default function OutputSettings({
  profile,
  disabled,
  pendingChanges,
  onSaved,
  openSignal,
}: {
  profile: string;
  disabled: boolean;
  pendingChanges?: boolean;
  onSaved: (display?: { policy: DisplayPolicy | undefined }) => void;
  openSignal?: number;
}) {
  const [open, setOpen] = useState(false);
  const [original, setOriginal] = useState<Draft>();
  const [draft, setDraft] = useState<Draft>();
  const [formatCategory, setFormatCategory] = useState<DisplayCategory | "">("");
  const [advanced, setAdvanced] = useState(false);
  const [docxOpen, setDocxOpen] = useState(false);
  const [kind, setKind] = useState<Format>("markdown");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const files = draft?.report.outputs?.[kind] ?? [];
  const theme = draft?.render.theme ?? {};
  const dirty = draft !== original;
  const invalid = draft && problem(draft, original);
  const removed = useRef<Partial<Record<Format, Output[]>>>({});
  const fileCount = kinds.reduce((total, k) => total + (draft?.report.outputs?.[k]?.length ?? 0), 0);
  const toggleFormat = (key: Format, enabled: boolean) => {
    if (!draft) return;
    const outputs = draft.report.outputs;
    if (!enabled) removed.current[key] = outputs?.[key];
    const previous = removed.current[key] ?? original?.report.outputs?.[key];
    if (enabled && !previous?.length) setDraft(withFormat(draft,key));
    else setDraft({...draft, report:{...draft.report, outputs:{...outputs, [key]:enabled ? previous : []}}});
    if (enabled) setKind(key);
  };
  const show = useCallback(async () => {
    removed.current = {};
    setError("");
    setAdvanced(false);
    setDocxOpen(false);
    setOriginal(undefined);
    setDraft(undefined);
    setOpen(true);
    try {
      const parts = readParts((await fetchProfile(profile)).parts);
      setOriginal(parts);
      setKind((["html","docx","markdown"] as const).find(k => parts.report.outputs?.[k]?.length) ?? "html");
      const configured = kinds.some(k => parts.report.outputs?.[k]?.length);
      setDraft(configured ? parts : withFormat(withFormat(parts, "markdown"), "html"));
    } catch (e) {
      setError(String(e));
    }
  }, [profile]);
  const handledSignal = useRef(0);
  useEffect(() => {
    const sig = openSignal ?? 0;
    if (sig !== handledSignal.current) {
      handledSignal.current = sig;
      void show();
    }
  }, [openSignal, show]);

  const updateFiles = (values: Output[]) => {
    if (draft)
      setDraft({
        ...draft,
        report: { ...draft.report, outputs: { ...draft.report.outputs, [kind]: values } },
      });
  };
  const add = () => {
    if (draft) {
      if (kind === "docx" && !files.length) setDocxOpen(false);
      setDraft(withFormat(draft, kind));
    }
  };
  const save = async () => {
    if (!draft || !original || invalid || saving) return;
    setSaving(true);
    setError("");
    try {
      const current = await fetchProfile(profile);
      const latest = readParts(current.parts);
      const changes: Partial<Draft> = {};
      for (const part of ["report", "render"] as const) {
        if (draft[part] === original[part]) continue;
        if (JSON.stringify(latest[part]) !== JSON.stringify(original[part]))
          throw Error("配置已被修改，请关闭后重新打开再编辑");
        changes[part] = draft[part];
      }
      const { number_display: priorDisplay, ...priorRender } = original.render;
      const { number_display: policy, ...nextRender } = draft.render;
      const displayOnly = !changes.report && JSON.stringify(priorRender) === JSON.stringify(nextRender)
        && JSON.stringify(priorDisplay) !== JSON.stringify(policy);
      await saveProfile(profile, changes, undefined, current.revision);
      setOpen(false);
      message.success(displayOnly ? "全局格式已应用，不需要重新取数" : "输出设置已保存，重新运行报告后生效");
      onSaved(displayOnly ? { policy } : undefined);
    } catch (e) {
      setError(String(e));
    } finally {
      setSaving(false);
    }
  };
  return (
    <>
      <Tooltip arrow={false} placement="top" title={pendingChanges ? "请先保存，再修改正文输出设置。" : undefined}>
        <button type="button" className="outline-settings output-trigger"
          aria-disabled={disabled || !profile} onClick={disabled || !profile ? undefined : show}>
          {pendingChanges ? <LockOutlined /> : <ControlOutlined />}正文输出设置
        </button>
      </Tooltip>
      <Modal
        title="正文输出设置"
        open={open}
        width={750}
        footer={() => (
          <div className="output-modal-footer">
            {!saving && (invalid || !dirty) && (
              <span className="output-save-reason" role="status">
                {invalid || "暂无改动"}
              </span>
            )}
            <div className="output-modal-actions">
              <Button onClick={() => !saving && setOpen(false)}>取消</Button>
              <Button
                type="primary"
                onClick={save}
                loading={saving}
                disabled={!dirty || !!invalid}
              >
                保存设置
              </Button>
            </div>
          </div>
        )}
        onCancel={() => !saving && setOpen(false)}
        destroyOnHidden
      >
        <div className="output-settings">
          {draft && <>
            <PlanColor draft={draft} update={setDraft}/>
            <details>
              <summary>数字格式 · 全局默认</summary>
              <label>适用数值类型
                <select aria-label="全局格式适用类型" value={formatCategory}
                  onChange={e=>setFormatCategory(e.target.value as DisplayCategory|"")}>
                  <option value="">全部未单独设置的列</option><option value="integer">整数</option>
                  <option value="money">金额</option><option value="duration">时长</option>
                  <option value="score">评分</option><option value="percent">百分比</option><option value="points">百分点</option>
                </select>
              </label>
              <NumberDisplayFields title="全局默认" value={formatCategory ? draft.render.number_display?.categories?.[formatCategory]
                : draft.render.number_display?.global} disabled={saving}
                onChange={rule => {
                  const number_display = {...draft.render.number_display};
                  if (formatCategory) {
                    const categories = {...number_display.categories};
                    if (rule) categories[formatCategory] = rule;
                    else delete categories[formatCategory];
                    if (Object.keys(categories).length) number_display.categories = categories;
                    else delete number_display.categories;
                  } else if (rule) number_display.global = rule;
                  else delete number_display.global;
                  const render = {...draft.render};
                  if (Object.keys(number_display).length) render.number_display = number_display;
                  else delete render.number_display;
                  setDraft({ ...draft, render });
                }}/>
            </details>
            <section className="output-group" aria-label="Excel 台账导出">
              <Checkbox disabled={saving} checked={draft.render.ledger_directory === true}
                onChange={e => setDraft({...draft, render: {...draft.render, ledger_directory: e.target.checked}})}>
                Excel 台账加目录
              </Checkbox>
              <p>导出的目录可跳到工作表，列出写入行数、范围、关联章节和缺项；不会改变业务工作表。</p>
              <Checkbox disabled={saving} checked={draft.render.ledger_business_directory===true}
                onChange={e=>setDraft({...draft,render:{...draft.render,ledger_business_directory:e.target.checked}})}>
                另建 Excel 业务目录
              </Checkbox>
              <p>按台账的业务目录设置排序，列出章表、数据行和说明；原技术目录可同时保留。</p>
            </section>
            <TemplateChoices draft={draft} update={setDraft} toggle={toggleFormat} saving={saving}/>
            <WordStyleImport disabled={saving} onApply={reference => setDraft(current => current && ({
              ...current, render: { ...current.render, docx: applyWordStyle(current.render.docx ?? {}, reference) },
            }))}/>
            <button type="button" className="output-disclosure" aria-expanded={advanced}
              onClick={() => setAdvanced(!advanced)}>
              <SettingOutlined/><strong>分章、文件名与排版</strong>
              <span>{advanced ? `${formats[kind]} · 收起` : `${fileCount} 个文件 · 展开`}</span>
              <RightOutlined/>
            </button>
          </>}
          {error && <Alert type="error" message={error} />}
          {!draft && !error && <Spin />}
          {draft && advanced && (
            <>
              <Tabs
                activeKey={kind}
                onChange={(k) => setKind(k as Format)}
                items={kinds.map((k) => ({
                  key: k,
                  label: `${formats[k]} (${draft.report.outputs?.[k]?.length ?? 0})`,
                }))}
              />
              <div className="output-files-head">
                <strong>输出文件</strong>
                <Button size="small" icon={<PlusOutlined />} onClick={add}>
                  添加文件
                </Button>
              </div>
              {files.length === 0 && kind !== "docx" && <p>尚未启用 {formats[kind]}，添加文件即可生成。</p>}
              {files.length === 0 && kind === "docx" && (
                <div className="output-word-empty">
                  <strong>当前不生成 Word 文件</strong>
                  <span>
                    {(draft.render.docx?.template || draft.render.docx?.page || draft.render.docx?.fonts)
                      ? "已有排版配置仍保留，添加 Word 文件后会继续使用。"
                      : "添加 Word 文件后再设置纸张、边距、字体和表格样式。"}
                  </span>
                </div>
              )}
              {files.map((file, i) => {
                const patch = (change: Partial<Output>) =>
                  updateFiles(files.map((f, j) => (i === j ? { ...f, ...change } : f)));
                return (
                  <div key={i} className="output-file">
                    <Select
                      aria-label={`文件 ${i + 1} 章节`}
                      value={file.chapter ?? ""}
                      options={[
                        { value: "", label: "全文" },
                        ...(draft.report.chapters ?? []).map((c) => ({
                          value: c.id,
                          label: c.title || c.id,
                        })),
                      ]}
                      onChange={(chapter) => patch({ chapter: chapter || null })}
                    />
                    <Input
                      aria-label={`文件 ${i + 1} 名称`}
                      value={file.filename}
                      onChange={(e) => patch({ filename: e.target.value })}
                    />
                    <Button
                      aria-label={`移除文件 ${i + 1}`}
                      type="text"
                      icon={<DeleteOutlined />}
                      danger
                      disabled={kind === "markdown" && files.length === 1}
                      onClick={() => updateFiles(files.filter((_, j) => j !== i))}
                    />
                  </div>
                );
              })}
              {kind === "markdown" && (
                <p>按章添加文件或选“全文”。Markdown 保留文档结构，不包含页面样式。</p>
              )}
              {kind === "html" && (
                <>
                  <div className="output-grid theme">
                    <label>
                      页面字体
                      <Input
                        aria-label="HTML 字体"
                        placeholder="使用默认字体"
                        value={theme.font_family ?? ""}
                        onChange={(e) => {
                          const next = { ...theme, font_family: e.target.value || undefined };
                          setDraft({ ...draft, render: { ...draft.render, theme: next } });
                        }}
                      />
                    </label>
                  </div>
                </>
              )}
              {kind === "docx" && files.length > 0 && <>
                <div className="output-word-summary">
                  <div>
                    <strong>排版摘要</strong>
                    <span>
                      {(draft.render.docx?.page?.size ?? "A4")} · 页边距 {(draft.render.docx?.page?.margin_cm ?? [2.5, 2.5, 2.5, 2]).join(" / ")} cm · 正文 {draft.render.docx?.fonts?.body?.asiatype ?? "宋体"} {draft.render.docx?.fonts?.body?.size ?? 10.5} 磅
                    </span>
                  </div>
                  <Button size="small" icon={<RightOutlined rotate={docxOpen ? 90 : 0}/>} aria-expanded={docxOpen} onClick={() => setDocxOpen(!docxOpen)}>
                    {docxOpen ? "收起排版设置" : "展开排版设置"}
                  </Button>
                </div>
                {docxOpen && <WordOptions
                  value={draft.render.docx ?? {}}
                  change={(patch) =>
                    setDraft({
                      ...draft,
                      render: { ...draft.render, docx: { ...draft.render.docx, ...patch } },
                    })
                  }
                />}
              </>}
            </>
          )}
          {draft && (
            <div className="output-manifest">
              <div className="output-manifest-head">
                <strong>输出清单</strong>
                <span>保存后下次生成生效</span>
              </div>
              <ul>
                {kinds.map((k) => {
                  const list = draft.report.outputs?.[k] ?? [];
                  return (
                    <li key={k} className={list.length ? "" : "is-empty"}>
                      <span className="output-manifest-format">{formats[k]}</span>
                      {list.length === 0 ? (
                        <span className="output-manifest-none">不产出</span>
                      ) : (
                        <span className="output-manifest-files">
                          {list.map((f, i) => {
                            const chapter = f.chapter
                              ? (draft.report.chapters ?? []).find((c) => c.id === f.chapter)?.title || f.chapter
                              : "全文";
                            return (
                              <span key={i} className="output-manifest-file">
                                <code>{f.filename}</code>
                                <em>{chapter}</em>
                              </span>
                            );
                          })}
                        </span>
                      )}
                    </li>
                  );
                })}
              </ul>
            </div>
          )}
        </div>
      </Modal>
    </>
  );
}
