import { QuestionCircleOutlined } from "@ant-design/icons";
import { Tooltip } from "antd";

export function HintIcon({
  text,
  placement = "top",
}: {
  text: React.ReactNode;
  placement?: "top" | "left" | "right" | "bottom";
}) {
  return (
    <Tooltip title={text} placement={placement} trigger={["hover", "focus"]}>
      {/*
        用 span 包一层：图标本身不好点，包一层能给出稳定的命中区域。

        `tabIndex={0}` 让它能被 keyboard 聚焦 —— 只用鼠标能看提示，
        对着键盘用户就是「这个图标什么都不是」。role="img" + aria-label
        给读屏软件一个名字，而不是让它念一个空的 span。
      */}
      <span
        className="hint-icon"
        role="img"
        aria-label="说明"
        tabIndex={0}
      >
        <QuestionCircleOutlined />
      </span>
    </Tooltip>
  );
}
