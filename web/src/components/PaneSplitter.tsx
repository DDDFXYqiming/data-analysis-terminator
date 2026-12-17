import { useCallback, useEffect, useRef, useState } from "react";

import { COLLAPSED_WIDTH, maxWidthFor } from "../usePaneWidth";

type Props = {
  width: number;
  onCommit: (width: number) => void;
  onCollapse: () => void;
  onPreview: (width: number) => void;
  onCancel: () => void;
  minWidth: number;
};

export default function PaneSplitter({
  width,
  onCommit,
  onCollapse,
  onPreview,
  onCancel,
  minWidth,
}: Props) {
  const drag = useRef<{ startX: number; startW: number; last: number; collapsing: boolean } | null>(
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
    if (event.button !== 0) return;
    event.preventDefault();

    try {
      event.currentTarget.setPointerCapture(event.pointerId);
    } catch {
    }
    drag.current = { startX: event.clientX, startW: width, last: width, collapsing: false };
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
    (clientX: number) => {
      pendingX.current = clientX;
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

  const onPointerMove = (event: React.PointerEvent<HTMLDivElement>) => scheduleMove(event.clientX);
  const onPointerUp = () => finish(false);
  const onPointerCancel = () => finish(true);

  useEffect(() => {
    const onMove = (e: PointerEvent) => scheduleMove(e.clientX);
    const onUp = () => finish(false);
    const onCancel = () => finish(true);
    window.addEventListener("pointermove", onMove);
    window.addEventListener("pointerup", onUp);
    window.addEventListener("pointercancel", onCancel);
    return () => {
      window.removeEventListener("pointermove", onMove);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("pointercancel", onCancel);
    };
  }, [scheduleMove, finish]);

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
      onCommit(maxWidthFor(window.innerWidth));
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
      aria-label="调整右栏宽度（双击放到最大）"
      aria-valuenow={Math.round(width)}
      aria-valuemin={minWidth}
      aria-valuemax={Math.round(maxWidthFor(typeof window === "undefined" ? 1182 : window.innerWidth))}
      tabIndex={0}
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={onPointerUp}
      onPointerCancel={onPointerCancel}
      onKeyDown={onKeyDown}
      onDoubleClick={() => onCommit(360)}
      title={collapsing ? "松手收起右栏" : "拖动调整宽度，双击复位"}
    >
    </div>
  );
}

export function CollapsedRailSpacer() {
  return <div className="pane-splitter-spacer" style={{ width: COLLAPSED_WIDTH }} aria-hidden="true" />;
}
