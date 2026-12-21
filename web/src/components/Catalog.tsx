import { exampleFor } from "../catalogExamples";
import { MiniExample, ModuleExample } from "./ModuleExample";
import "./ModuleExample.css";
import "./Catalog.css";
import { requiredMetrics } from "../findings";
import { animate, reducedMotion } from "../motion";
import { shareSurface } from "../switchTemplateMode";
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Alert, Button, Empty, Input, Radio, Spin, Tooltip, message } from "antd";
import { NumberOutlined, AimOutlined, BarChartOutlined, CalendarOutlined, AppstoreOutlined, TableOutlined, CopyOutlined, CloseCircleOutlined, SearchOutlined } from "@ant-design/icons";
import type { ModuleSchema, ParamSpec, Section } from "../types";
import { matchesFieldType } from "../fieldTypes";
import {
  moduleEntryNotes,
  moduleStarter,
  requiredParam,
  usableModule,
  sourceRestriction,
  DISPLAY_LABELS,
  DISPLAY_ORDER,
  PURPOSE_HINTS,
  PURPOSE_LABELS,
  PURPOSE_ORDER,
  SEARCH_SYNONYMS,
  actualInputs,
  aliasOf,
  buildInfo,
  downstreamOf,
  type DisplayForm,
  type ModuleInfo,
  type Purpose,
} from "../catalogInfo";
import { HintIcon } from "./HintIcon";
import { descriptions } from "./blockChoices";
import { depsMeta, expansionScroll, outputSummary, restoreScroll } from "../catalogDetail";
import { outputSample } from "../catalogSample";
import type { FieldDef } from "./FieldsTab";
import { DownOutlined, AreaChartOutlined, PieChartOutlined, AlertOutlined, EditOutlined, FilterOutlined } from "@ant-design/icons";

const tasks = [
  ["trend", "看趋势", "按时间看变化，对比两个时段", AreaChartOutlined],
  ["distribution", "看分布", "统计总量、分组和占比", PieChartOutlined],
  ["anomaly", "找异常", "定位波动、重复和超时", AlertOutlined],
  ["narrative", "写结论", "整理发现，生成摘要与建议", EditOutlined],
] as const;
function galleryStyle(kind:string,purpose:string):[string,typeof TableOutlined] {
  if (["unique","audit","latest","duplicate","match","clean","missing"].includes(kind)) return ["identity",CopyOutlined];
  if (["matrix","sample","project"].includes(kind)) return ["grid",TableOutlined];
  if (["target","conversion","retention"].includes(kind)) return ["anomaly",AimOutlined];
  if (["rank","bars","pareto","movement","delta","problem"].includes(kind)) return ["rank",BarChartOutlined];
  if (["rolling","trend","acc","series","change"].includes(kind)) return ["trend",AreaChartOutlined];
  if (["share","rate","coverage","concentration","sentiment"].includes(kind)) return ["distribution",PieChartOutlined];
  if (["filter","bands","funnel"].includes(kind)) return ["grid",FilterOutlined];
  if (kind==="range") return ["trend",CalendarOutlined];
  if (purpose==="distribution") return ["number",NumberOutlined];
  return [purpose,tasks.find(([key])=>key===purpose)?.[3] ?? AppstoreOutlined];
}
const starters = new Set(["count_total", "terms_distribution", "date_histogram", "date_range", "monthly_comparison", "period_summary", "group_share", "calendar_rolling", "latest_key_rows", "explicit_distinct", "target_attainment", "pivot_matrix", "category_concentration", "filter_count", "ordered_funnel"]);
const typeNames: Record<string, string> = {
  string: "文本", integer: "整数", number: "数值", boolean: "是或否",
  enum: "选项", array: "列表", object: "组合条件", any: "按用途填写",
};

function profileTerms(fields: FieldDef[], sections: Section[], definitions: Record<string, Record<string, unknown>>) {
  const terms = new Map<string, Set<string>>();
  const aliases = new Map(fields.map(f => [f.name, f.alias]));
  for (const [id, def] of Object.entries(definitions)) {
    if (typeof def.module !== "string") continue;
    const keys = terms.get(def.module) ?? new Set<string>();
    terms.set(def.module, keys);
    keys.add(id);
    if (typeof def.title === "string") keys.add(def.title);
    for (const [key, value] of Object.entries(def)) {
      if (!/(^|_)fields?$/.test(key)) continue;
      for (const field of Array.isArray(value) ? value : [value]) {
        if (typeof field !== "string") continue;
        keys.add(field);
        const alias = aliases.get(field);
        if (alias) keys.add(alias);
      }
    }
  }
  for (const section of sections) {
    for (const id of section.metrics) {
      const name = definitions[id]?.module;
      if (typeof name === "string") terms.get(name)?.add(section.title);
    }
    for (const block of section.blocks) {
      const name = definitions[block.metric]?.module;
      if (typeof name !== "string") continue;
      const keys = terms.get(name);
      keys?.add(section.title);
      if (typeof block.config.title === "string") keys?.add(block.config.title);
    }
  }
  return terms;
}

type ModelFilter = "any" | "no-llm" | "llm";
type ParamsFilter = "any" | "has" | "none";

type DependencyFilter = "any" | "standalone" | "upstream";

const MODEL_OPTIONS: { value: ModelFilter; label: string }[] = [
  { value: "any", label: "不限" },
  { value: "no-llm", label: "无需 AI 模型" },
  { value: "llm", label: "需要 AI 模型" },
];

const PARAMS_OPTIONS: { value: ParamsFilter; label: string }[] = [
  { value: "any", label: "不限" },
  { value: "has", label: "有" },
  { value: "none", label: "无" },
];

const DEPENDENCY_OPTIONS: { value: DependencyFilter; label: string }[] = [
  { value: "any", label: "不限" },
  { value: "standalone", label: "可直接用" },
  { value: "upstream", label: "需上游" },
];

function ParamRow({ p }: { p: ParamSpec }) {
  return (
    <tr>
      <td className="param-key">
        <code>{p.key}</code>
      </td>
      <td className="param-type">{typeNames[p.type] || "按用途填写"}</td>
      <td className="param-req">
        {requiredParam(p) ? (
          <span className="pill pill-required">必填</span>
        ) : (
          <span className="pill">可选</span>
        )}
      </td>
      <td className="param-desc">
        {p.desc}
      </td>
    </tr>
  );
}

function MultiToggle<T extends string>({
  label,
  hint,
  options,
  selected,
  onToggle,
  render,
}: {
  label: string;
  hint: string;
  options: T[];
  selected: T[];
  onToggle: (value: T) => void;
  render: (value: T) => string;
}) {
  if (!options.length) return null;
  return (
    <div className="catalog-filter-group" role="group" aria-label={label}>
      <span className="catalog-filter-label">
        {label}
        <HintIcon text={hint} />
      </span>
      <div className="catalog-multi">
        {options.map((value) => (
          <button
            type="button"
            key={value}
            aria-pressed={selected.includes(value)}
            onClick={() => onToggle(value)}
          >
            {render(value)}
          </button>
        ))}
      </div>
    </div>
  );
}

export default function Catalog({
  initialModule = "",
  modules,
  profile,
  definitions = {},
  local = false,
  title,
  sections,
  fields,
  status,
  onRetry,
  onCreate,
  onEditMetric,
  onLocate,
  onQuote,
}: {
  initialModule?: string;
  modules: ModuleSchema[];
  status: "ready" | "error" | "loading";
  onRetry: () => void;
  onCreate: (name: string) => void;
  onEditMetric?: (id: string) => void;
  onLocate: (section: Section, index: number) => void;
  title: string;
  fields: FieldDef[];
  sections: Section[];
  onQuote: (value: string, starter?: string) => void;
  profile?: string;
  definitions?: Record<string, Record<string, unknown>>;
  local?: boolean;
}) {
  const [q, setQ] = useState(initialModule);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [browseAll, setBrowseAll] = useState(false);
  const terms = useMemo(() => profileTerms(fields, sections, definitions), [fields, sections, definitions]);
  const [model, setModel] = useState<ModelFilter>("any");
  const [params, setParams] = useState<ParamsFilter>("any");
  const [dependency, setDependency] = useState<DependencyFilter>("any");
  const [purposes, setPurposes] = useState<Purpose[]>([]);
  const [forms, setForms] = useState<DisplayForm[]>([]);
  const [expanded, setExpanded] = useState<string | null>(null);
  const pageRef = useRef<HTMLDivElement | null>(null);
  const pendingReveal = useRef<{ name: string; saved: number; box: DOMRect } | null>(null);
  const pendingRestore = useRef<{ name: string; saved: number } | null>(null);

  useEffect(() => {
    setExpanded(initialModule || null);
  }, [profile, initialModule]);

  useLayoutEffect(() => {
    const root = pageRef.current;
    if (!root) return;
    if (expanded === null) {
      const restore = pendingRestore.current;
      pendingRestore.current = null;
      if (!restore) return;
      root.querySelector<HTMLButtonElement>(`.catalog-card[data-module="${restore.name}"] .catalog-card-head`)?.focus({preventScroll:true});
      root.scrollTop = restoreScroll(restore.saved, root.scrollHeight - root.clientHeight);
      return;
    }
    const card = root.querySelector<HTMLElement>(".catalog-card.open");
    if (!card) return;
    const pending = pendingReveal.current;
    const viewport = root.getBoundingClientRect();
    const box = card.getBoundingClientRect();
    const origin = pending?.name === expanded ? pending.box : box;
    const { start, target, extra } = expansionScroll(
      root.scrollTop + box.top - viewport.top, origin.top - viewport.top, root.scrollHeight - root.clientHeight,
    );
    if (extra) root.style.setProperty("--catalog-extra", `${extra}px`);
    if (!reducedMotion()) {
      root.scrollTop = start;
      const left = Math.max(0, origin.left - box.left);
      const right = Math.max(0, box.right - origin.right);
      animate(card, [
        { clipPath: `inset(0 ${right}px 0 ${left}px round var(--card-radius))` },
        { clipPath: "inset(0 0 0 0 round var(--card-radius))" },
      ]);
      root.scrollTo({ top: target, behavior: "smooth" });
    } else {
      root.scrollTop = target;
    }
    return () => { root.style.removeProperty("--catalog-extra"); };
  }, [expanded, status]);

  const toggle = useCallback((name: string, card?: HTMLElement) => {
    if (expanded === name) {
      pendingRestore.current = pendingReveal.current;
      pendingReveal.current = null;
      setExpanded(null);
      return;
    }
    if (!card) return;
    const saved = pendingReveal.current?.saved ?? pageRef.current?.scrollTop ?? 0;
    pendingReveal.current = { name, saved, box: card.getBoundingClientRect() };
    setExpanded(name);
  }, [expanded]);

  const infos = useMemo<ModuleInfo[]>(() => modules.map(buildInfo), [modules]);
  const usages = useMemo(() => {
    const result = new Map<string, { section: Section; index: number }[]>();
    for (const section of sections) {
      const direct = new Set<string>();
      const add = (id: string, index: number) => {
        const list = result.get(id) ?? [];
        list.push({section, index});
        result.set(id, list);
        direct.add(id);
      };
      section.blocks.forEach((block, index) => {
        for (const id of new Set(requiredMetrics(block))) add(id, index);
      });
      for (const id of section.metrics ?? []) if (!direct.has(id)) add(id, -1);
    }
    return result;
  }, [sections]);
  const refs = useMemo(() => actualInputs(definitions), [definitions]);

  const list = useMemo(() => {
    const kw = q.trim().toLowerCase();
    const synced = new Set<string>();
    if (kw) {
      for (const rule of SEARCH_SYNONYMS) {
        if (rule.match.test(kw)) rule.names.forEach((n) => synced.add(n));
      }
    }

    const matchingFields = kw ? fields.filter(f =>
      f.name.toLowerCase().includes(kw) || f.alias?.toLowerCase().includes(kw)
    ) : [];
    return infos.filter((info) => {
      const m = info.schema;
      if (kw) {
        const hitName = m.name.toLowerCase().includes(kw);
        const hitParam = m.params.some((p) => p.key.toLowerCase().includes(kw));
        const hitDesc = m.params.some((p) => (p.desc || "").toLowerCase().includes(kw));
        const hitAlias = aliasOf(m.name).includes(kw) || (descriptions[m.name] || "").toLowerCase().includes(kw) || exampleFor(m.name)?.[1].includes(kw);
        const hitPurpose = PURPOSE_LABELS[info.purpose].includes(kw);
        const hitSynonym = synced.has(m.name);
        const refs = terms.get(m.name);
        const hitProfile = refs && (title.toLowerCase().includes(kw) || [...refs].some(key => key.toLowerCase().includes(kw)));
        const hitField = matchingFields.length > 0 && usableModule(m) && m.params.some(p =>
          p.key === "field" && matchingFields.some(f => matchesFieldType(f.type, p.fieldType))
        );
        if (!hitProfile && !hitField && !hitName && !hitParam && !hitDesc && !hitAlias && !hitPurpose && !hitSynonym) {
          return false;
        }
      }
      if (model === "no-llm" && m.requires_llm) return false;
      if (model === "llm" && !m.requires_llm) return false;
      if (params === "has" && m.params.length === 0) return false;
      if (params === "none" && m.params.length > 0) return false;
      if (dependency === "standalone" && info.needsUpstream.length > 0) return false;
      if (dependency === "upstream" && info.needsUpstream.length === 0) return false;
      if (purposes.length && !purposes.includes(info.purpose)) return false;
      if (forms.length && !forms.some((f) => info.forms.includes(f))) return false;
      return true;
    });
  }, [infos, q, model, params, dependency, purposes, forms, terms, title, fields]);

  const active: string[] = [];
  if (model !== "any") active.push(model === "llm" ? "需要 AI 模型" : "无需 AI 模型");
  if (params !== "any") active.push(params === "has" ? "有参数" : "无参数");
  if (dependency !== "any") active.push(dependency === "upstream" ? "需上游" : "可直接用");
  purposes.forEach((p) => active.push(PURPOSE_LABELS[p]));
  forms.forEach((f) => active.push(DISPLAY_LABELS[f]));

  const recommended = !browseAll && !active.length && !q.trim();
  const groups = recommended
    ? [{ purpose: null, items: list.filter(info => starters.has(info.schema.name)) }]
    : PURPOSE_ORDER.map(purpose => ({ purpose, items: list.filter(info => info.purpose === purpose) }))
        .filter(g => g.items.length);
  useLayoutEffect(() => {
    if (status === "ready" && expanded && !groups.some(group => group.items.some(info => info.schema.name === expanded))) {
      pendingReveal.current = null;
      setExpanded(null);
    }
  }, [expanded, list, recommended, status]);

  const positions = useRef(new Map<string, DOMRect>());
  useLayoutEffect(() => {
    const root = pageRef.current;
    if (!root || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const before = positions.current;
    const next = new Map<string, DOMRect>();
    const bounds = root.getBoundingClientRect();
    const cards = Array.from(root.querySelectorAll<HTMLElement>(".catalog-card[data-module]"));
    for (const card of cards) {
      const box = card.getBoundingClientRect();
      if (box.top < bounds.bottom && box.bottom > bounds.top) next.set(card.dataset.module!, box);
    }
    if (before.size && !expanded && !pendingReveal.current) {
      for (const card of cards) {
        const id = card.dataset.module!;
        const here = next.get(id);
        if (!here) continue;
        const prev = before.get(id);
        const x = prev ? Math.max(-64,Math.min(64,prev.x-here.x)) : 0;
        const y = prev ? Math.max(-40,Math.min(40,prev.y-here.y)) : 10;
        if (!x && !y) continue;
        card.getAnimations().filter(a=>a.id==="catalog-reflow").forEach(a=>a.cancel());
        card.animate([{opacity:prev ? .8 : .2, transform:`translate(${x}px, ${y}px)`},{opacity:1,transform:"none"}],
          {id:"catalog-reflow",duration:330,easing:"cubic-bezier(.2,.7,.2,1)"});
      }
    }
    positions.current = next;
  }, [list, recommended, filtersOpen]);

  const reset = () => {
    pendingReveal.current = null;
    setExpanded(null);
    setBrowseAll(false);
    setQ("");
    setModel("any");
    setParams("any");
    setDependency("any");
    setPurposes([]);
    setForms([]);
  };

  const togglePurpose = (value: Purpose) => {
    setPurposes((prev) =>
      prev.includes(value) ? prev.filter((x) => x !== value) : [...prev, value]
    );
  };
  const toggleForm = (value: DisplayForm) => {
    setForms((prev) =>
      prev.includes(value) ? prev.filter((x) => x !== value) : [...prev, value]
    );
  };

  if (status === "loading") return <div className="catalog-page" role="status"><Spin /> 正在加载模块…</div>;
  if (status === "error") return (
    <div className="catalog-page">
      <Alert type="error" showIcon title="模块库加载失败" description="请检查与报告服务的连接，再试一次。"
        action={<Button onClick={onRetry}>重新加载模块</Button>} />
    </div>
  );
  if (!modules.length) return <div className="catalog-page"><Empty description="当前服务没有可用模块" /></div>;

  return (
    <div className="catalog-page" ref={pageRef} onKeyDown={event => {
      if (event.key !== "Escape" || event.defaultPrevented || event.nativeEvent.isComposing) return;
      if (expanded) {
        pageRef.current?.querySelector<HTMLButtonElement>(".catalog-card.open .catalog-card-head")?.focus({ preventScroll: true });
        toggle(expanded);
      } else if (filtersOpen) {
        setFiltersOpen(false);
        pageRef.current?.querySelector<HTMLButtonElement>(".catalog-toolbar [aria-expanded]")?.focus();
      }
    }}>
      <div className="catalog-tasks">
        {tasks.map(([value, label, hint, Icon]) => (
          <button key={value} data-tone={value} aria-description={hint} type="button" aria-pressed={purposes.includes(value)}
            onClick={() => setPurposes(purposes.length === 1 && purposes[0] === value ? [] : [value])}>
            <Icon /><strong>{label}</strong>
            <svg aria-hidden="true" className="task-plot" viewBox="0 0 72 36" fill="none" stroke="currentColor" strokeWidth="2">
              {value === "trend" && <path d="M2 30 15 21 26 25 43 9 55 15 70 4" pathLength="1" />}
              {value === "distribution" && [10,21,16,28,22,10,6].map((n,i) =>
                <path key={i} d={`M${6+i*10} 34v-${n}`} strokeWidth="6" opacity={.35+n/54} />)}
              {value === "anomaly" && <><path d="M1 21h15l4-6 6 11 7-22 7 24 6-11 5 4h20" pathLength="1" />
                <circle cx="33" cy="5" r="4" fill="currentColor" stroke="none" /></>}
              {value === "narrative" && <path d="M7 8h58M7 18h46M7 28h27" strokeWidth="4" strokeLinecap="round" pathLength="1" />}
            </svg>
          </button>
        ))}
      </div>
      <div className="catalog-toolbar">
        <Input
          allowClear
          prefix={<SearchOutlined />}
          aria-label="搜索模块" placeholder="搜索用途、模块、字段或标题"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          style={{ maxWidth: 380 }}
        />
        <Button icon={<FilterOutlined />} aria-expanded={filtersOpen} onClick={() => setFiltersOpen(!filtersOpen)}>
          {filtersOpen ? "收起筛选" : "筛选"}
        </Button>
        <span className="catalog-count">
          {recommended ? `共 ${modules.length} 个模块` : `匹配 ${list.length} / ${modules.length} 个模块`}
        </span>
        <Button type="link" onClick={() => { reset(); setBrowseAll(recommended); }}>
          {recommended ? "查看全部模块" : "返回常用模块"}
        </Button>
      </div>
      {filtersOpen && <div className="catalog-filters">
      <div className="catalog-toolbar">
        <div className="catalog-filter-group" role="group" aria-label="模型调用">
          <span className="catalog-filter-label">
            模型调用
            <HintIcon text="需要 AI 模型的模块会在运行时花时间和额度。" />
          </span>
          <Radio.Group
            size="small"
            optionType="button"
            buttonStyle="solid"
            value={model}
            onChange={(e) => setModel(e.target.value)}
            options={MODEL_OPTIONS}
          />
        </div>
        <div className="catalog-filter-group" role="group" aria-label="参数">
          <span className="catalog-filter-label">
            参数
            <HintIcon text="有无参数与是否调模型互不影响：两个条件同时生效时取交集，不会互相取消。" />
          </span>
          <Radio.Group
            size="small"
            optionType="button"
            buttonStyle="solid"
            value={params}
            onChange={(e) => setParams(e.target.value)}
            options={PARAMS_OPTIONS}
          />
        </div>
        <div className="catalog-filter-group" role="group" aria-label="依赖">
          <span className="catalog-filter-label">
            依赖
            <HintIcon text="可直接用：不需要其他指标的结果。需上游：先配好它依赖的指标。具体依赖哪个指标，在模块详情里看。" />
          </span>
          <Radio.Group
            size="small"
            optionType="button"
            buttonStyle="solid"
            value={dependency}
            onChange={(e) => setDependency(e.target.value)}
            options={DEPENDENCY_OPTIONS}
          />
        </div>
      </div>

      <div className="catalog-toolbar catalog-toolbar-sub">
        <MultiToggle
          label="分析用途"
          hint="一个模块只归一个主要用途；多个都想要就都勾上（任一匹配）。"
          options={PURPOSE_ORDER}
          selected={purposes}
          onToggle={togglePurpose}
          render={(p) => PURPOSE_LABELS[p]}
        />
        <MultiToggle
          label="展示形式"
          hint="按模块真实声明的输出字段推出来，不是按名字猜。一个分布结果通常既能出表也能出图。"
          options={DISPLAY_ORDER}
          selected={forms}
          onToggle={toggleForm}
          render={(f) => DISPLAY_LABELS[f]}
        />
      </div>

      </div>}
      {(active.length > 0 || q.trim()) && (
        <div className="catalog-active">
          <span className="muted">当前条件</span>
          {q.trim() && (
            <button type="button" className="catalog-chip" onClick={() => setQ("")}>
              搜索「{q.trim()}」
              <CloseCircleOutlined />
            </button>
          )}
          {model !== "any" && (
            <button type="button" className="catalog-chip" onClick={() => setModel("any")}>
              {model === "llm" ? "需要 AI 模型" : "无需 AI 模型"}
              <CloseCircleOutlined />
            </button>
          )}
          {params !== "any" && (
            <button type="button" className="catalog-chip" onClick={() => setParams("any")}>
              {params === "has" ? "有参数" : "无参数"}
              <CloseCircleOutlined />
            </button>
          )}
          {dependency !== "any" && (
            <button type="button" className="catalog-chip" onClick={() => setDependency("any")}>
              {dependency === "upstream" ? "需上游" : "可直接用"}
              <CloseCircleOutlined />
            </button>
          )}
          {purposes.map((p) => (
            <button
              type="button"
              key={p}
              className="catalog-chip"
              onClick={() => setPurposes(purposes.filter((x) => x !== p))}
            >
              {PURPOSE_LABELS[p]}
              <CloseCircleOutlined />
            </button>
          ))}
          {forms.map((f) => (
            <button
              type="button"
              key={f}
              className="catalog-chip"
              onClick={() => setForms(forms.filter((x) => x !== f))}
            >
              {DISPLAY_LABELS[f]}
              <CloseCircleOutlined />
            </button>
          ))}
          <Button type="link" size="small" onClick={reset}>
            重置筛选
          </Button>
        </div>
      )}

      {list.length === 0 ? (
        <Empty
          style={{ marginTop: 72 }}
          description={
            <span>
              当前条件没有匹配的模块
              {active.length > 0 && `（${active.join(" · ")}）`}
              {q.trim() && `（搜索「${q.trim()}」）`}
              <br />
              <Button type="link" onClick={reset}>
                清除全部条件
              </Button>
            </span>
          }
        />
      ) : (
        groups.map(({ purpose, items }) => (
          <section className="catalog-group" key={purpose ?? "popular"} aria-label={purpose ? PURPOSE_LABELS[purpose] : "常用模块"}>
            <h3 className="catalog-group-head">
              {purpose ? PURPOSE_LABELS[purpose] : "常用模块"}
              <span className="catalog-group-count">{items.length}</span>
              {purpose && <HintIcon text={PURPOSE_HINTS[purpose]} placement="top" />}
            </h3>
            <div className="catalog-grid">
              {items.map((info) => {
                const m = info.schema;
                const open = expanded === m.name;
                const demo = exampleFor(m.name);
                const kind = demo?.[0] ?? "";
                const [tone,Icon] = galleryStyle(kind,info.purpose);
                const instances = refs.get(m.name) ?? [];
                const documented = m.params.filter(p => p.desc?.trim());
                const blocked = sourceRestriction(m, local);
                const usable = !blocked && usableModule(m);
                const label = aliasOf(m.name) || PURPOSE_LABELS[info.purpose];
                const entryNotes = blocked ? [blocked] : moduleEntryNotes(m);
                const starter = moduleStarter(label);
                const sentence = descriptions[m.name] && descriptions[m.name] !== label
                  ? descriptions[m.name]
                  : PURPOSE_HINTS[info.purpose];
                const sample = open ? outputSample(m.name, sections, definitions) : null;
                return (
                  <div className={"catalog-card" + (open ? " open" : "")} key={m.name} data-module={m.name} data-tone={tone}>
                    <button type="button" aria-expanded={open}
                      className="catalog-card-head" aria-label={label} aria-description={demo?.[1] || sentence}
                      onClick={event => {
                        const card = event.currentTarget.parentElement!;
                        // A view-transition snapshot would freeze the native scroll during expansion.
                        if (open) shareSurface("module", card, () => toggle(m.name));
                        else toggle(m.name, card);
                      }}
                    >
                      <span className="gallery-title"><Icon className="catalog-symbol" />
                      <span className="catalog-title">
                        <span className="catalog-alias">{label}</span>

                      </span>
                      {!!instances.length && <small title="本方案的指标数">{instances.length} 项</small>}
                      <span className="gallery-arrow" aria-hidden="true"><DownOutlined /></span></span>
                      {(open || !demo) && <span className="catalog-purpose">{demo?.[1] || sentence}</span>}
                      {!open && demo && <MiniExample kind={demo[0]} />}
                    </button>
                    {open && <>
                      {demo && <ModuleExample kind={demo[0]} chat={!usable || !profile}
                        onUse={() => usable && profile ? onCreate(m.name) : onQuote("module:" + m.name, starter)}/>}
                      <div className="gallery-meta">
                      <span className="catalog-badges">
                        {m.execution === "portable" && <span className="pill">本地文件 / ES</span>}
                        {m.requires_llm && <span className="pill pill-llm">需要 AI 模型</span>}
                        {info.needsUpstream.length > 0 && (
                          <Tooltip title={`需要上游结果：${info.needsUpstream.join("、")}`}>
                            <span className="pill pill-upstream">需上游</span>
                          </Tooltip>
                        )}
                      </span>
                    <span className="gallery-description">{sentence}</span>
                    <div className="catalog-card-brief">
                      {info.forms.length > 0 ? (
                        info.forms.map((f) => (
                          <span key={f} className="form-chip">
                            {DISPLAY_LABELS[f]}
                          </span>
                        ))
                      ) : (
                        <span className="muted">
                          {info.dynamic ? "展示形式随参数变化" : "展示形式未声明"}
                        </span>
                      )}
                    </div>
                    {entryNotes.length > 0 && (
                      <div className="catalog-entry-notes" aria-label="使用方式">
                        {entryNotes.map(note => <span key={note}>{note}</span>)}
                      </div>
                    )}

                    </div>
                    {!!instances.length && <Button size="small" type="link" aria-label={`查看 ${m.name} 的方案引用`}
                      onClick={event => {
                        const target=event.currentTarget.closest(".catalog-card")?.querySelector<HTMLDetailsElement>(".catalog-refs");
                        if (!target) return;
                        target.open = true;
                        target.querySelector("summary")?.focus({preventScroll:true});
                        target.scrollIntoView({block:"nearest",behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"instant":"smooth"});
                      }}>本方案使用 · {instances.length} 个指标</Button>}
                    <div className="catalog-actions">
                      {usable ? (
                        <>
                          <Button className="catalog-quote-button" size="small" onClick={() => onQuote("module:" + m.name, starter)}>引用到对话</Button>
                          <Button size="small" type="primary" disabled={!profile} aria-label={`用它建指标 · ${label}`} onClick={() => onCreate(m.name)}>用它建指标</Button>
                        </>
                      ) : (
                        <Button className="catalog-quote-button" size="small" onClick={() => onQuote("module:" + m.name, starter)}>引用到对话</Button>
                      )}
                    </div>
                    </>}
                    {open && (
                      <div className="catalog-detail">
                        <div className="module-identifier">
                          <code className="catalog-name">{m.name}</code>
                          <Button type="text" size="small" icon={<CopyOutlined />} aria-label={`复制模块标识 ${m.name}`}
                            onClick={async () => {
                              try { await navigator.clipboard.writeText(m.name); message.success("已复制模块标识"); }
                              catch { message.info("请选择旁边的标识手动复制"); }
                            }} />
                        </div>
                        {sample && <div className="catalog-sample" aria-label="方案对照">
                          <div className="catalog-sample-head">
                            <span className="catalog-sample-title">方案对照</span>
                            {sample && (
                              <span className="catalog-sample-from">
                                {sample.example ? "示例数据" : "当前方案输出"}
                              </span>
                            )}
                          </div>
                          {sample?.kind === "ranked" && (
                            <div className="catalog-sample-rows">
                              {sample.rows.map((row, i) => (
                                <div className="catalog-sample-row" key={i}>
                                  <span className="catalog-sample-label">{row.label}</span>
                                  <span className="catalog-sample-bar"><i style={{ width: `${row.weight}%` }} /></span>
                                  <span className="catalog-sample-value">{row.value}</span>
                                </div>
                              ))}
                            </div>
                          )}
                          {sample?.kind === "text" && <p className="catalog-sample-text">{sample.text}</p>}
                          {sample?.kind === "scalar" && (
                            <div className="catalog-sample-pairs">
                              {sample.pairs.map((pair, i) => (
                                <span className="catalog-sample-pair" key={i}>
                                  <span>{pair.label}</span>
                                  <b>{pair.value}</b>
                                </span>
                              ))}
                            </div>
                          )}
                        </div>}

                        <details className="catalog-deps">
                          <summary>
                            <span>参数与依赖</span>
                            <span className="catalog-fold-meta">{depsMeta(m)}</span>
                          </summary>
                          <div className="catalog-deps-body">
                            <div className="catalog-facts">
                              <span>
                                <b>用途</b>
                                {PURPOSE_LABELS[info.purpose]}
                              </span>
                              <span>
                                <b>输出</b>
                                {outputSummary(m)}
                              </span>
                              <span>
                                <b>依赖</b>
                                {info.needsUpstream.length
                                  ? `模块模板需要：${info.needsUpstream.join("、")}`
                                  : "不需要上游结果"}
                              </span>
                            </div>

                            {!m.params.length && <div>这个模块不用填参数，选中就能用。</div>}
                            {documented.length < m.params.length && (
                              <div className="muted">部分参数缺少说明，可引用到对话，请 AI 帮你确认填法。</div>
                            )}
                            {documented.length > 0 && (
                              <table className="param-table">
                                <thead>
                                  <tr>
                                    <th>参数</th>
                                    <th>类型</th>
                                    <th>必填</th>
                                    <th>说明</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {documented.map((p) => (
                                    <ParamRow key={p.key} p={p} />
                                  ))}
                                </tbody>
                              </table>
                            )}
                          </div>
                        </details>

                        {profile && (instances.length ? (
                          <details className="catalog-refs" open={instances.length<=3}>
                            <summary>
                              <span>本方案引用</span>
                              <span className="catalog-fold-meta">{instances.length} 个指标</span>
                            </summary>
                            {instances.map(({ id, dependsOn }) => {
                              const downstream = downstreamOf(id, definitions);
                              return (
                                <div key={id} style={{ overflowWrap: "anywhere", marginTop: 6 }}>
                                  <code>{id}</code>
                                  {usable && onEditMetric && <Button type="link" size="small"
                                    aria-label={`编辑指标 ${id}`} onClick={() => onEditMetric(id)}>编辑指标</Button>}
                                  <Button type="link" size="small" aria-label={`引用指标 ${id}`}
                                    onClick={() => onQuote("metric:" + id)}>引用到对话</Button>
                                  <div>
                                    {(usages.get(id) ?? []).map(({section, index}) =>
                                      <Button type="link" size="small" key={section.id + ":" + index}
                                        onClick={() => onLocate(section, index)}>
                                        {section.title} · {index < 0 ? "小节引用" : `第 ${index+1} 块`}
                                      </Button>)}
                                    {!usages.has(id) && <span className="muted">未被正文直接引用</span>}
                                  </div>
                                  <div>上游　{dependsOn.map(d => d.slot + "=" + d.metric).join("、") || "无"}</div>
                                  <div>下游　{downstream.join("、") || "无"}</div>
                                </div>
                              );
                            })}
                          </details>
                        ) : <span className="muted">本方案引用 · 0 个指标</span>)}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </section>
        ))
      )}
    </div>
  );
}
