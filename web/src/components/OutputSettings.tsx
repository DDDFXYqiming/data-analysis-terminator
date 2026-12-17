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
  message,
} from "antd";
import { DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import { fetchProfile, saveProfile } from "../api";
import { HintIcon } from "./HintIcon";
import "./OutputSettings.css";

const formats = { markdown: "Markdown", html: "HTML", docx: "DOCX" };
type Format = keyof typeof formats;
const kinds = Object.keys(formats) as Format[];
const extensions = { markdown: "md", html: "html", docx: "docx" };
type Output = { key?: string; filename: string; chapter?: string | null };
type Font = { asiatype?: string; latin?: string; size?: number; line_spacing?: number; line_spacing_pt?: number; first_line_chars?: number; align?: string; bold?: boolean; space_before_pt?: number; space_after_pt?: number };
type Docx = {
  preset?: string;
  page?: { size?: string; margin_cm?: number[] };
  fonts?: { heading?: Font; body?: Font; levels?: Font[] };
  table?: {
    style?: string;
    font_size?: number;
    width?: string;
    dense_size?: number;
    line_spacing_pt?: number;
    header_bold?: boolean;
    repeat_header_row?: boolean;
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
type Render = { markdown?: { layout?: string }; theme?: { publication?: string; primary_color?: string; font_family?: string }; docx?: Docx };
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

function TemplateChoices({draft,update}:{draft:Draft; update:(draft:Draft)=>void}) {
  const {render}=draft;
  const chosen={html:render.theme?.publication??"journal",markdown:render.markdown?.layout??"report",docx:render.docx?.preset};
  return <div className="output-templates">
    {(["html","docx","markdown"] as const).map(key=>{
      if(!draft.report.outputs?.[key]?.length) return null;
      const label={html:"HTML",docx:"Word",markdown:"Markdown"}[key];
      const options=layouts[key].map(([value,title])=>({value,label:title}));
      const selected=layouts[key].find(item=>item[0]===chosen[key]);
      return <div key={key} className="output-template">
        <strong>{label}</strong>
        <Select aria-label={label+" 模板"} placeholder="沿用方案排版" value={chosen[key]}
          options={options} onChange={value=>{
            const patch=key==="docx"?{docx:wordPreset(render.docx??{},value)}:
              key==="html"?{theme:{...render.theme,publication:value}}:{markdown:{...render.markdown,layout:value}};
            update({...draft,render:{...render,...patch}});
          }}/>
        <span>{selected?.[2]??"保留已有字体、页边距和表格设置"}</span>
      </div>;
    })}
    <small>当前方案 · 已选格式分别生效。切换 Word 模板会替换排版，可在高级设置微调。</small>
  </div>;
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
        {check("页码", d.footer?.page_number ?? true, (page_number) =>
          change({ footer: { ...d.footer, page_number } }),
        )}
        {check("目录", d.toc ?? false, (toc) => change({ toc }))}
        {check("图表", d.charts ?? true, (charts) => change({ charts }))}
      </div>
    </>
  );
}

export default function OutputSettings({
  profile,
  disabled,
  onSaved,
  openSignal,
}: {
  profile: string;
  disabled: boolean;
  onSaved: () => void;
  openSignal?: number;
}) {
  const [open, setOpen] = useState(false);
  const [original, setOriginal] = useState<Draft>();
  const [draft, setDraft] = useState<Draft>();
  const [advanced, setAdvanced] = useState(false);
  const [docxOpen, setDocxOpen] = useState(false);
  const [kind, setKind] = useState<Format>("markdown");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const files = draft?.report.outputs?.[kind] ?? [];
  const theme = draft?.render.theme ?? {};
  const dirty = draft !== original;
  const invalid = draft && problem(draft, original);
  const show = useCallback(async () => {
    setError("");
    setAdvanced(false);
    setDocxOpen(false);
    setOriginal(undefined);
    setDraft(undefined);
    setOpen(true);
    try {
      const parts = readParts((await fetchProfile(profile)).parts);
      setOriginal(parts);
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
      const latest = readParts((await fetchProfile(profile)).parts);
      const changes: Partial<Draft> = {};
      for (const part of ["report", "render"] as const) {
        if (draft[part] === original[part]) continue;
        if (JSON.stringify(latest[part]) !== JSON.stringify(original[part]))
          throw Error("配置已被修改，请关闭后重新打开再编辑");
        changes[part] = draft[part];
      }
      await saveProfile(profile, changes);
      setOpen(false);
      message.success("输出设置已保存，重新运行报告后生效");
      onSaved();
    } catch (e) {
      setError(String(e));
    } finally {
      setSaving(false);
    }
  };
  return (
    <>
      <button type="button" className="outline-settings output-trigger" disabled={disabled || !profile} onClick={show}>
        正文输出设置
      </button>
      <Modal
        title="正文输出设置"
        open={open}
        width={750}
        footer={() => (
          <div className="output-modal-footer">
            {!saving && (invalid || !dirty) && (
              <span className="output-save-reason" role="status">
                {invalid || "没有改动，改完任意一项后「保存设置」才可用"}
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
            <p className="output-steps">
              {advanced ? "选格式 → 添加文件 → 保存设置" : "选择报告用途，自动生成完整报告并命名。保存后，下次运行生效。"}
              <HintIcon text="已有的分章文件、文件名和排版保持不变。需要修改时，展开高级设置。" placement="bottom" />
            </p>
            {!advanced && (
              <div className="output-quick">
                {([["html", "网页浏览", "适合直接查看图表"], ["docx", "Word 文档", "适合编辑与打印"],
                  ["markdown", "文字底稿", "保留报告结构，必需"]] as const).map(([k, label, hint]) => {
                  const list = draft.report.outputs?.[k] ?? [];
                  const custom = list.length > 1 || !!list[0]?.chapter;
                  return (
                    <Checkbox key={k} checked={!!list.length} disabled={saving || custom || (k === "markdown" && !!list.length)}
                      onChange={e => {
                        if (!e.target.checked) {
                          setDraft({ ...draft, report: { ...draft.report, outputs: { ...draft.report.outputs, [k]: [] } } });
                          return;
                        }
                        if (k === "docx") setDocxOpen(false);
                        const saved = original?.report.outputs?.[k];
                        if (saved?.length) {
                          setDraft({ ...draft, report: { ...draft.report, outputs: { ...draft.report.outputs, [k]: saved } } });
                        } else setDraft(withFormat(draft, k));
                      }}>
                      <strong>{label}</strong>
                      <span>{custom ? "已分章配置，请在高级设置调整" : hint}</span>
                    </Checkbox>
                  );
                })}
              </div>
            )}
            <TemplateChoices draft={draft} update={setDraft}/>
            <Button size="small" type="link" aria-expanded={advanced} onClick={() => setAdvanced(!advanced)}>
              {advanced ? "收起高级设置" : "高级设置 · 分章、文件名与样式"}
            </Button>
          </>}
          {error && <Alert type="error" message={error} />}
          {invalid && <Alert type="warning" message={invalid} />}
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
                  <h4>页面主题</h4>
                  <div className="output-grid theme">
                    <label>
                      主色 · 同步到画布图表
                      <Input
                        aria-label="HTML 主色"
                        value={theme.primary_color ?? "#2563eb"}
                        prefix={
                          <input
                            type="color"
                            aria-label="选取主色"
                            value={theme.primary_color ?? "#2563eb"}
                            onChange={(e) =>
                              setDraft({
                                ...draft,
                                render: {
                                  ...draft.render,
                                  theme: { ...theme, primary_color: e.target.value },
                                },
                              })
                            }
                          />
                        }
                        onChange={(e) =>
                          setDraft({
                            ...draft,
                            render: {
                              ...draft.render,
                              theme: { ...theme, primary_color: e.target.value },
                            },
                          })
                        }
                      />
                    </label>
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
                  <Button size="small" type="link" aria-expanded={docxOpen} onClick={() => setDocxOpen(!docxOpen)}>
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
                <strong>保存后会产出这些文件</strong>
                <span>运行报告时按这份清单生成，改完记得「保存设置」</span>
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
