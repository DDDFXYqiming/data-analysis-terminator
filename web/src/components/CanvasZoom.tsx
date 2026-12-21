import { useEffect, useId, useRef, useState, type PointerEvent } from "react";
import { MinusOutlined, PlusOutlined, UpOutlined, ColumnWidthOutlined } from "@ant-design/icons";
import { Slider } from "antd";
import { ZOOM_MIN, ZOOM_MAX } from "../paneLayout";

type Props = {
  zoom: number;
  fitting: boolean;
  onChange: (value: number | "fit") => void;
};

const min = ZOOM_MIN * 100, max = ZOOM_MAX * 100;

export default function CanvasZoom({ zoom, fitting, onChange }: Props) {
  const [open, setOpen] = useState<"hover" | "click" | null>(null);
  const dock = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const presetsId = useId();
  const hoverTimer = useRef<number | undefined>(undefined);
  const hoverStart = useRef<{ x: number; y: number } | null>(null);
  const cancelHover = () => {
    window.clearTimeout(hoverTimer.current);
    hoverStart.current = null;
  };
  const waitForRest = (event: PointerEvent<HTMLButtonElement>) => {
    if (open || event.pointerType !== "mouse" || event.buttons) return;
    const { clientX: x, clientY: y } = event;
    const last = hoverStart.current;
    // Allow a little hand tremor, but don't open while crossing the button.
    if (last && Math.hypot(x - last.x, y - last.y) < 3) return;
    cancelHover();
    hoverStart.current = { x, y };
    hoverTimer.current = window.setTimeout(() => setOpen("hover"), 360);
  };
  useEffect(() => {
    const cancelPending = (event: KeyboardEvent) => {
      if (event.key === "Escape") cancelHover();
    };
    document.addEventListener("keydown", cancelPending);
    return () => {
      cancelHover();
      document.removeEventListener("keydown", cancelPending);
    };
  }, []);

  const percent = Math.round(zoom * 100);
  const adjust = (n: number) => onChange(Math.min(max, Math.max(min, n)) / 100);

  useEffect(() => {
    if (!open) return;
    const outside = (event: Event) => {
      if (!dock.current?.contains(event.target as Node)) setOpen(null);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key !== "Escape") return;
      if (dock.current?.contains(document.activeElement)) trigger.current?.focus({ preventScroll: true });
      setOpen(null);
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  return (
    <div ref={dock} className="zoom-dock" role="group" aria-label="画布缩放"
      onPointerLeave={() => { if (open === "hover") setOpen(null); }}>
      <div className="zoom-controls">
        <button type="button" aria-label="缩小" disabled={percent <= min} onClick={() => adjust(percent - 10)}>
          <MinusOutlined />
        </button>
        <Slider className="zoom-slider" min={min} max={max} step={1} value={percent} onChange={adjust}
          ariaLabelForHandle="画布缩放比例" ariaValueTextFormatterForHandle={n => `${n}%`} tooltip={{ open: false }} />
        <button type="button" aria-label="放大" disabled={percent >= max} onClick={() => adjust(percent + 10)}>
          <PlusOutlined />
        </button>
        <button type="button" className="zoom-pct" ref={trigger} aria-label={`画布缩放 ${percent}%，常用比例`}
          aria-expanded={!!open} aria-controls={presetsId}
          onPointerEnter={waitForRest} onPointerMove={waitForRest}
          onPointerLeave={cancelHover} onPointerDown={cancelHover} onPointerCancel={cancelHover}
          onClick={() => { cancelHover(); setOpen(open === "click" ? null : "click"); }}>
          {percent}% <UpOutlined />
        </button>
        <span className="zoom-divider" aria-hidden="true" />
        <button type="button" className="zoom-fit" aria-pressed={fitting} onClick={() => { setOpen(null); onChange("fit"); }}>
          <ColumnWidthOutlined />适宽
        </button>
      </div>
      <div id={presetsId} className="zoom-options" inert={!open}>
        <div className="zoom-presets" role="group" aria-label="常用比例">
          {[50, 75, 100, 125, 150, 200].map(n => (
            <button key={n} type="button" aria-pressed={!fitting && percent === n}
              onClick={() => {
                trigger.current?.focus({ preventScroll: true });
                setOpen(null);
                adjust(n);
              }}>{n}%</button>
          ))}
        </div>
      </div>
    </div>
  );
}
