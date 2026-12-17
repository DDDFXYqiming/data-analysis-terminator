import { createContext, useCallback, useContext, useEffect, useRef, type ReactNode, type RefObject } from "react";
import {
  DndContext, KeyboardSensor, PointerSensor, closestCenter, pointerWithin,
  useDndContext, useSensor, useSensors, type CollisionDetection,
} from "@dnd-kit/core";
import {
  SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import type { Placement } from "../blockRows";
import { Dropdown, type MenuProps } from "antd";
import { startCanvasDrag } from "./canvasDrag";
import { CSS } from "@dnd-kit/utilities";

const collision: CollisionDetection = (args) =>
  args.pointerCoordinates ? pointerWithin(args) : closestCenter(args);

const pointerOptions = { activationConstraint: { distance: 6 } };
const keyboardOptions = { coordinateGetter: sortableKeyboardCoordinates };

interface ListProps {
  disabled?: boolean;
  ids: string[];
  onMove: (from: number, to: number) => void;
  onArrange?: (from: number, to: number, position: Placement, child?: number) => void;
  children: ReactNode;
}

export function SortableList({ ids, onMove, onArrange, children, disabled = false }: ListProps) {
  const finish = useRef<ReturnType<typeof startCanvasDrag> | null>(null);
  const reset = () => {
    const result = finish.current?.();
    finish.current = null;
    return result;
  };
  useEffect(() => () => { reset(); }, []);
  const sensors = useSensors(
    useSensor(PointerSensor, pointerOptions),
    useSensor(KeyboardSensor, keyboardOptions),
  );
  const position = (id: string | number) => ids.indexOf(String(id)) + 1;
  return (
    <DndContext
      sensors={sensors}
      collisionDetection={collision}
      autoScroll={{ canScroll: (node) => node.matches(".outline-scroll, .pane-center") }}
      accessibility={{
        screenReaderInstructions: {
          draggable: "按空格开始排序，用上下键移动，再按空格放下，按 Escape 取消。",
        },
        announcements: {
          onDragStart: ({ active }) => `已提起第 ${position(active.id)} 项，共 ${ids.length} 项`,
          onDragOver: ({ over }) => over ? `移动到第 ${position(over.id)} 项` : "已离开可放置区域",
          onDragEnd: ({ over }) => over ? `已放在第 ${position(over.id)} 项` : "已取消排序",
          onDragCancel: () => "已取消排序",
        },
      }}
      onDragStart={({ activatorEvent }) => {
        if (!disabled && onArrange && activatorEvent instanceof PointerEvent) {
          const source = (activatorEvent.target as Element).closest<HTMLElement>(".block-card");
          if (source) finish.current = startCanvasDrag(activatorEvent, source);
        }
      }}
      onDragCancel={reset}
      onDragEnd={({ active, over }) => {
        const canvas = !!finish.current;
        const drop = reset();
        if (disabled) return;
        const from = ids.indexOf(String(active.id));
        const target = canvas ? drop?.id : over?.id;
        if (target == null) return;
        const to = ids.indexOf(String(target));
        if (from < 0 || to < 0) return;
        if (drop && (drop.child !== undefined || (drop.position !== "before" && drop.position !== "after"))) {
          onArrange?.(from, to, drop.position, drop.child);
        } else {
          const index = drop ? to + Number(drop.position === "after") - Number(from < to) : to;
          if (index !== from) onMove(from, index);
        }
      }}
    >
      <SortableContext disabled={disabled} items={ids} strategy={verticalListSortingStrategy}>
        {children}
      </SortableContext>
    </DndContext>
  );
}

const RowContext = createContext<ReturnType<typeof useSortable> | null>(null);

interface RowProps {
  id: string;
  className: string;
  onClick?: () => void;
  zoom?: number;
  kind?: string;
  label?: string;
  readableWidth?: number;
  elementRef?: RefObject<HTMLDivElement | null>;
  children: ReactNode;
}

export function SortableRow({ id, className, onClick, zoom = 1, kind, label, readableWidth, elementRef, children }: RowProps) {
  const row = useSortable({ id });
  const setRef = useCallback((element: HTMLDivElement | null) => {
    row.setNodeRef(element);
    if (elementRef) elementRef.current = element;
  }, [row.setNodeRef, elementRef]);
  const { transform, transition, isDragging, isOver } = row;
  const { activatorEvent } = useDndContext();
  const preview = kind && activatorEvent instanceof PointerEvent;
  const translation = preview ? null : transform && { ...transform, x: 0, y: transform.y / zoom };
  return (
    <RowContext.Provider value={row}>
      <div
        ref={setRef}
        data-readable-width={readableWidth}
        data-sort-id={id}
        data-kind={kind}
        data-label={label}
        className={className + (isDragging ? " dragging" : isOver && !preview ? " drop-target" : "")}
        style={{ transform: CSS.Translate.toString(translation), transition: preview ? undefined : transition }}
        onClick={onClick}
      >
        {children}
      </div>
    </RowContext.Provider>
  );
}

export function SortHandle({ label, className = "" }: { label: string; className?: string }) {
  const row = useContext(RowContext);
  if (!row) throw new Error("排序手柄缺少所属行");
  return (
    <button
      type="button"
      ref={row.setActivatorNodeRef}
      {...row.attributes}
      {...row.listeners}
      aria-label={`排序${label}`}
      title={`拖动${label}，或按空格后用上下键移动`}
      className={`sort-handle ${className}`}
      onClick={(event) => event.stopPropagation()}
    >⠿</button>
  );
}

export function ChildHandle({ index, label, items }: { index: number; label: string; items: MenuProps["items"] }) {
  const row = useContext(RowContext);
  if (!row) return null;
  return (
    <Dropdown trigger={["click"]} menu={{ items }}>
      <button type="button" className="sort-handle row-child-handle" data-child={index} data-label={label}
        aria-label={`移动第 ${index + 1} 块：${label}`} title="拖动此块，或点击选择放置位置"
        onPointerDown={event => row.listeners?.onPointerDown?.(event)}
        onClick={event => event.stopPropagation()}>⠿</button>
    </Dropdown>
  );
}
