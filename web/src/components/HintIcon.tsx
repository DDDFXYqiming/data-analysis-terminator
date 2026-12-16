import { useEffect, useState } from "react";
import { QuestionCircleOutlined } from "@ant-design/icons";
import { Tooltip } from "antd";

export function HintIcon({ text, placement = "top" }: {
  text: React.ReactNode;
  placement?: "top" | "left" | "right" | "bottom";
}) {
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (!open) return;
    const dismiss = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
    };
    document.addEventListener("keydown", dismiss, true);
    return () => document.removeEventListener("keydown", dismiss, true);
  }, [open]);
  return (
    <Tooltip title={text} placement={placement} trigger={["hover", "focus"]}
      open={open} onOpenChange={setOpen} mouseLeaveDelay={.2}>
      <span className="hint-icon" role="button" aria-label="说明" aria-expanded={open}
        tabIndex={0} onClick={e => { e.stopPropagation(); e.preventDefault(); setOpen(true); }}
        onKeyDown={e => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            e.stopPropagation();
            setOpen(true);
          }
        }}>
        <QuestionCircleOutlined />
      </span>
    </Tooltip>
  );
}
