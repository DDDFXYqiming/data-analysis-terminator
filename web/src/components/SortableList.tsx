import { createContext, useContext, type ReactNode } from "react";
import {
  DndContext, KeyboardSensor, PointerSensor, closestCenter, pointerWithin,
  useSensor, useSensors, type CollisionDetection,
} from "@dnd-kit/core";
import {
  SortableContext, sortableKeyboardCoordinates, useSortable, verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";

// 指针移到别章时取消落点。键盘没有指针坐标，按同列表的元素中心定位。
const collision: CollisionDetection = (args) =>
  args.pointerCoordinates ? pointerWithin(args) : closestCenter(args);

interface ListProps {
  disabled?: boolean;
  ids: string[];
  onMove: (from: number, to: number) => void;
  onArrange?: (from: number, to: number, edge: "left" | "right") => void;
  children: ReactNode;
}

export function SortableList({ ids, onMove, onArrange, children, disabled = false }: ListProps) {
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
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
      onDragEnd={({ active, over }) => {
        if (disabled || !over || active.id === over.id) return;
        const from = ids.indexOf(String(active.id));
        const to = ids.indexOf(String(over.id));
        if (from < 0 || to < 0) return;
        const rect = active.rect.current.translated ?? active.rect.current.initial;
        const edgeWidth = Math.max(28, Math.min(88, over.rect.width * 0.22));
        const center = rect ? rect.left + rect.width / 2 : over.rect.left + over.rect.width / 2;
        const edge = center < over.rect.left + edgeWidth
          ? "left"
          : center > over.rect.right - edgeWidth ? "right" : null;
        if (edge && onArrange) onArrange(from, to, edge);
        else onMove(from, to);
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
  children: ReactNode;
}

export function SortableRow({ id, className, onClick, zoom = 1, children }: RowProps) {
  const row = useSortable({ id });
  const { transform, transition, isDragging, isOver } = row;
  // dnd-kit 测量的是视口像素。画布使用 CSS zoom，位移换回纸面坐标。
  const translation = transform && { ...transform, x: 0, y: transform.y / zoom };
  return (
    <RowContext.Provider value={row}>
      <div
        ref={row.setNodeRef}
        data-sort-id={id}
        className={className + (isDragging ? " dragging" : isOver ? " drop-target" : "")}
        style={{ transform: CSS.Translate.toString(translation), transition }}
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
