import { useCallback, useEffect, useRef, useState } from "react";

type Props = {
  width: number;
  onCommit: (width: number) => void;
  onCollapse: () => void;
  onPreview: (width: number) => void;
  onCancel: () => void;
  minWidth: number;
  maxWidth: number;
  defaultWidth: number;
};

export default function PaneSplitter({
  width,
  onCommit,
  onCollapse,
  onPreview,
  onCancel,
  minWidth,
  maxWidth,
  defaultWidth,
}: Props) {
  /** 拖动状态。用 ref 而不是 state —— move 每帧都触发，state 会重渲染整棵树。 */
  const drag = useRef<{ pointerId: number; startX: number; startW: number; last: number; collapsing: boolean } | null>(
    null,
  );
  const [collapsing, setCollapsing] = useState(false);
  const [dragging, setDragging] = useState(false);

  const overshoot = 40;

  const rafId = useRef<number | null>(null);
  const pendingX = useRef<number | null>(null);
  const applyMoveRef = useRef<((clientX: number) => void) | null>(null);

  const drainScheduled = useCallback(() => {
    if (rafId.current !== null) {
      window.cancelAnimationFrame(rafId.current);
      rafId.current = null;
    }
    const x = pendingX.current;
    pendingX.current = null;
    return x;
  }, []);

  const finish = useCallback(
    (cancelled: boolean) => {
      const s = drag.current;
      if (!s) return;
      const pending = drainScheduled();
      if (pending !== null && !cancelled) applyMoveRef.current?.(pending);
      drag.current = null;
      setCollapsing(false);
      setDragging(false);
      if (cancelled) {
        onCancel();
        return;
      }
      if (s.collapsing) {
        onCancel();
        onCollapse();
        return;
      }
      onCommit(s.last);
    },
    [onCancel, onCollapse, onCommit],
  );

  const onPointerDown = (event: React.PointerEvent<HTMLDivElement>) => {
    if (event.button !== 0 || drag.current) return;
    event.preventDefault();

    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
    }
    drag.current = { pointerId: event.pointerId, startX: event.clientX, startW: width, last: width, collapsing: false };
    setDragging(true);
  };

  const applyMove = useCallback(
    (clientX: number) => {
      const s = drag.current;
      if (!s) return;
      const delta = s.startX - clientX;
      const raw = s.startW + delta;
      const willCollapse = raw < minWidth - overshoot;
      s.collapsing = willCollapse;
      s.last = raw;
      setCollapsing(willCollapse);
      onPreview(willCollapse ? minWidth : Math.max(minWidth, raw));
    },
    [minWidth, onPreview, overshoot],
  );

  applyMoveRef.current = applyMove;

  const flushPending = useCallback(() => {
    rafId.current = null;
    const x = pendingX.current;
    pendingX.current = null;
    if (x !== null) applyMoveRef.current?.(x);
  }, []);

  const scheduleMove = useCallback(
    (event: Pick<PointerEvent, "clientX" | "pointerId">) => {
      if (drag.current?.pointerId !== event.pointerId) return;
      pendingX.current = event.clientX;
      // 这一帧已经排过了：只更新坐标，不排第二个回调
      if (rafId.current !== null) return;
      rafId.current = window.requestAnimationFrame(flushPending);
    },
    [flushPending],
  );

  useEffect(
    () => () => {
      if (rafId.current !== null) window.cancelAnimationFrame(rafId.current);
      rafId.current = null;
      pendingX.current = null;
    },
    [],
  );

  const onPointerUp = useCallback((event: Pick<PointerEvent, "pointerId">) => {
    if (drag.current?.pointerId === event.pointerId) finish(false);
  }, [finish]);
  const onPointerCancel = useCallback((event: Pick<PointerEvent, "pointerId">) => {
    if (drag.current?.pointerId === event.pointerId) finish(true);
  }, [finish]);

  useEffect(() => {
    // 和元素上的 `onPointerMove` 走同一个 `scheduleMove` —— 一条路径按帧合并，
    // 另一条直接改，两条路径就会时不时跳过合并。
    if (!dragging) return;
    window.addEventListener("pointermove", scheduleMove);
    window.addEventListener("pointerup", onPointerUp);
    window.addEventListener("pointercancel", onPointerCancel);
    return () => {
      window.removeEventListener("pointermove", scheduleMove);
      window.removeEventListener("pointerup", onPointerUp);
      window.removeEventListener("pointercancel", onPointerCancel);
    };
  }, [dragging, scheduleMove, onPointerUp, onPointerCancel]);

  const onKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    const step = event.shiftKey ? 40 : 10;
    if (event.key === "ArrowLeft") {
      event.preventDefault();
      onCommit(Math.max(minWidth, width + step));
    } else if (event.key === "ArrowRight") {
      event.preventDefault();
      const next = width - step;
      if (next < minWidth) onCollapse();
      else onCommit(next);
    } else if (event.key === "Home") {
      event.preventDefault();
      onCommit(minWidth);
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      onCommit(maxWidth);
    }
  };

  const finishRef = useRef(finish);
  finishRef.current = finish;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") finishRef.current(true);
    };
    const onBlur = () => finishRef.current(true);
    window.addEventListener("keydown", onKey);
    window.addEventListener("blur", onBlur);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("blur", onBlur);
    };
  }, []);

  return (
    <div
      className={`pane-splitter${collapsing ? " will-collapse" : ""}${dragging ? " is-dragging" : ""}`}
      role="separator"
      aria-orientation="vertical"
      aria-label="调整右栏宽度（双击复位）"
      aria-valuenow={Math.round(width)}
      aria-valuemin={minWidth}
      aria-valuemax={Math.round(maxWidth)}
      tabIndex={0}
      onPointerDown={onPointerDown}
      onPointerMove={scheduleMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerCancel}
      onKeyDown={onKeyDown}
      onDoubleClick={() => onCommit(defaultWidth)}
      title={collapsing ? "松手收起右栏" : "拖动调整宽度，双击复位"}
    >
    </div>
  );
}
