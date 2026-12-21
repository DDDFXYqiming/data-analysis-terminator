import { memo, useLayoutEffect, useRef, useState, type RefObject } from "react";
import { Button, Dropdown, message } from "antd";
import { hasRoomForDrop, NO_ROOM, readableCanvasWidth } from "../canvasRowLayout";
import { rowChildrenOf } from "../blockRows";
import { ArrowDownOutlined, ArrowUpOutlined, CopyOutlined, DeleteOutlined, MoreOutlined, ReloadOutlined, SwapOutlined, BarChartOutlined, SplitCellsOutlined, AppstoreOutlined } from "@ant-design/icons";
import { blockId } from "../selection";
import { chartAvailability, chartShapeOf } from "../chartCapabilities";
import type { Block, ReportPreview } from "../types";
import type { useEditorStructure } from "../useEditorStructure";
import { blockNames } from "./blockChoices";
import BlockRenderer, { TableEditing } from "./BlockRenderer";
import ChartConversion from "./ChartConversion";
import ErrorBoundary from "./ErrorBoundary";
import { ChildHandle, SortableList, SortableRow, SortHandle } from "./SortableList";

type Actions = Pick<ReturnType<typeof useEditorStructure>,
  "moveBlockTo" | "duplicateBlock" | "deleteBlock" | "groupBlocks" | "ungroupRow" |
  "changeBlockShape" | "setRowRatios" | "removeRowChild"
> & { focusBlock: (index: number) => void; refreshPreview?: () => void; openTransfer?: (block: Block) => void };

type Display = Pick<ReportPreview, "theme" | "columnNotes"> & {
  manual: boolean;
  sectionTitle: string;
  zoom: number;
};

type Props = Display & {
  blocks: Block[];
  selectedIndex?: number;
  summaryTrial?: boolean;
  metricDefs: Record<string, Record<string, unknown>>;
  blockLoading: Record<string, boolean>;
  actions: Actions;
};

export function CanvasBlocks({ blocks, selectedIndex, summaryTrial, metricDefs, blockLoading, actions, ...display }: Props) {
  const [openMenu, setOpenMenu] = useState<string | null>(null);
  const events = useRef(actions);
  useLayoutEffect(() => { events.current = actions; });
  const [ids, setIds] = useState(() => blocks.map(blockId));
  if (ids.length !== blocks.length || blocks.some((block, i) => blockId(block) !== ids[i])) {
    setIds(blocks.map(blockId));
    return null;
  }
  return (
    <TableEditing.Provider value={display.manual}>
      <SortableList disabled={!display.manual} ids={ids} onMove={actions.moveBlockTo} onArrange={actions.groupBlocks}>
        {blocks.map((block, idx) => (
          <CanvasCard key={ids[idx]} {...display} block={block} idx={idx} events={events}
            label={String(block.config?.title || metricDefs[block.metric]?.title || "")}
            selected={idx === selectedIndex} loading={blockLoading[ids[idx]]}
            pendingSummary={!!summaryTrial && idx === selectedIndex && block.type === "summary"}
            canRefresh={block.sample === true && !!actions.refreshPreview} canTransfer={!!actions.openTransfer}
            previous={blocks[idx - 1]?.type} next={blocks[idx + 1]?.type}
            targets={display.manual && (block.type === "row" || openMenu === ids[idx]) ? blocks : undefined}
            setOpenMenu={setOpenMenu} />
        ))}
      </SortableList>
    </TableEditing.Provider>
  );
}

type CardProps = Display & {
  block: Block;
  idx: number;
  label: string;
  selected: boolean;
  pendingSummary: boolean;
  loading?: boolean;
  canRefresh: boolean;
  canTransfer: boolean;
  previous?: string;
  next?: string;
  targets?: Block[];
  events: RefObject<Actions>;
  setOpenMenu: React.Dispatch<React.SetStateAction<string | null>>;
};

const CanvasCard = memo(function CanvasCard({
  block, idx, label, selected, pendingSummary, loading, canRefresh, canTransfer, previous, next, targets, events, setOpenMenu,
  manual, sectionTitle, zoom, theme, columnNotes,
}: CardProps) {
  const [anchor, setAnchor] = useState<HTMLElement>();
  const more = useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const element = useRef<HTMLDivElement>(null);
  const readableWidth = readableCanvasWidth(block);
  const fits = (to: number, child?: number) => {
    const sheet = element.current?.parentElement;
    const target = sheet?.querySelectorAll<HTMLElement>(":scope > .block-card")[to];
    const moving = child === undefined ? block : rowChildrenOf(block)[child];
    return !!target && !!moving && hasRoomForDrop(target,
      child === undefined ? readableWidth : readableCanvasWidth(moving), to === idx, moving.sample === true);
  };
  const place = (to: number, position: number | "left" | "right", child?: number) => {
    if (!fits(to, child)) { message.info(NO_ROOM); return; }
    events.current.groupBlocks(idx, to, position, child);
  };
  const convertible = block.type === "chart" || block.type === "table";
  useLayoutEffect(() => {
    if (anchor && (!manual || !convertible)) setAnchor(undefined);
  }, [anchor, manual, convertible]);
  const destinations = (child?: number) => (targets ?? []).flatMap((dest, to) => {
    if (child === undefined && (to === idx || dest.type !== "row")) return [];
    const count = Array.isArray(dest.config.blocks) ? dest.config.blocks.length : 1;
    const room = fits(to, child);
    const slots = room ? Array.from({ length: count + 1 }, (_, slot) => ({
      key: `slot-${to}-${slot}`,
      label: slot === 0 ? "最左侧" : slot === count ? "最右侧" : `第 ${slot} 列之后`,
      disabled: to === idx && (slot === child || slot - 1 === child),
      onClick: () => place(to, slot, child),
    })) : [{ key: `no-room-${to}`, label: NO_ROOM, disabled: true }];
    return [{
      key: `dest-${to}`,
      label: `第 ${to + 1} 行 · ${dest.config.title || blockNames[dest.type] || "内容块"}`,
      children: child === undefined ? slots : [
        { key: `above-${to}`, label: "上方独占一行", onClick: () => events.current.groupBlocks(idx, to, "before", child) },
        ...slots,
        { key: `below-${to}`, label: "下方独占一行", onClick: () => events.current.groupBlocks(idx, to, "after", child) },
      ],
    }];
  });
  const existingRows = targets && block.type !== "row" ? destinations() : [];
  return (
    <SortableRow
      id={blockId(block)} elementRef={element} readableWidth={readableWidth}
      zoom={zoom}
      kind={block.type}
      label={label}
      className={"block-card" + (selected ? " selected" : "")}
      onClick={() => events.current.focusBlock(idx)}
    >
      {manual && <div className="block-tag">
        <SortHandle className="drag-dots" label={block.type === "row" ? `整行 ${idx + 1}` : `内容块 ${idx + 1}：${label || blockNames[block.type] || "内容块"}`} />
        <span className="block-tools" role="group" aria-label={`第 ${idx + 1} 块操作`} onClick={e => e.stopPropagation()}>
          <Button type="text" size="small" icon={<ArrowUpOutlined />} title="上移" aria-label="上移"
            disabled={previous === undefined} onClick={() => events.current.moveBlockTo(idx, idx - 1)} />
          <Button type="text" size="small" icon={<ArrowDownOutlined />} title="下移" aria-label="下移"
            disabled={next === undefined} onClick={() => events.current.moveBlockTo(idx, idx + 1)} />
          <Button type="text" size="small" icon={<CopyOutlined />} title="复制" aria-label="复制"
            onClick={() => events.current.duplicateBlock(idx)} />
          <Button type="text" size="small" danger icon={<DeleteOutlined />} title="删除内容块" aria-label="删除内容块"
            onClick={() => events.current.deleteBlock(idx)} />
          {(canRefresh || canTransfer || block.type === "chart" || block.type === "table" ||
            block.type === "row" || previous !== undefined || next !== undefined) && <Dropdown trigger={["click"]} onOpenChange={open => {
            const id = blockId(block);
            setOpenMenu(previous => open ? id : previous === id ? null : previous);
          }} menu={{
            // These menus start on the right edge of the report. Open nested
            // choices toward the page, with the library's viewport fallback.
            builtinPlacements: { rightTop: { points: ["tr", "tl"], offset: [-8, 0], overflow: { adjustX: 1, adjustY: 1 } } },
            items: [
            ...(canTransfer ? [{ key: "transfer", icon: <SwapOutlined />, label: "移动或复制内容块",
              onClick: () => events.current.openTransfer?.(block) }] : []),
            ...(canRefresh ? [{ key: "refresh", label: "取真实数据", icon: <ReloadOutlined />, onClick: () => events.current.refreshPreview?.() }] : []),
            ...(convertible ? [{ key: "shape", icon: <BarChartOutlined />, label: "图表转换", onClick: () => {
              if (more.current) setAnchor(more.current);
            } }] : []),
            ...(block.type === "row" ? [
              { key: "ungroup", icon: <SplitCellsOutlined />, label: "拆分并排", onClick: () => events.current.ungroupRow(idx) },
            ] : [
              ...(existingRows.length ? [{ key: "insert", icon: <AppstoreOutlined />, label: "插入并排组", children: existingRows }] : []),
              ...(previous !== undefined && previous !== "row" ? [
                { key: "group-up", icon: <ArrowUpOutlined />, label: fits(idx - 1) ? "与上一块并排" : NO_ROOM, disabled: !fits(idx - 1), onClick: () => place(idx - 1, "right") },
              ] : []),
              ...(next !== undefined && next !== "row" ? [
                { key: "group-down", icon: <ArrowDownOutlined />, label: fits(idx + 1) ? "与下一块并排" : NO_ROOM, disabled: !fits(idx + 1), onClick: () => place(idx + 1, "left") },
              ] : []),
            ]),
          ] }}>
            <Button ref={more} type="text" size="small" icon={<MoreOutlined />} title="更多块操作" aria-label={`第 ${idx + 1} 块更多操作`} />
          </Dropdown>}
          {convertible && anchor && <ChartConversion anchor={anchor}
            available={chartAvailability(block)} current={block.type === "chart" ? chartShapeOf(block) : null}
            back={() => setAnchor(undefined)}
            choose={shape => { setAnchor(undefined); events.current.changeBlockShape(idx, shape); }} />}
        </span>
      </div>}
      <ErrorBoundary
        level="block"
        label={`${sectionTitle} · 块${idx + 1}`}
      >
        {pendingSummary ? (
          <div role="status" className="trial-summary">正在试跑摘要，结果返回后更新</div>
        ) : <BlockRenderer
          block={block}
          theme={theme}
          columnNotes={columnNotes}
          loading={loading}
          interactive={manual && block.type === "row"}
          onRatiosChange={manual && block.type === "row" ? (ratios) => events.current.setRowRatios(idx, ratios) : undefined}
          childHandle={manual && block.type === "row" ? (i, label) =>
            <ChildHandle index={i} label={label} items={destinations(i)} /> : undefined}
          onRemoveChild={manual && block.type === "row" ? (childIndex) => events.current.removeRowChild(idx, childIndex) : undefined}
        />}
      </ErrorBoundary>
    </SortableRow>
  );
});
