import React from "react";
import { Tooltip } from "antd";
import { HintIcon } from "./HintIcon";
import { CloseOutlined } from "@ant-design/icons";

/**
 * 右栏的一个内容位。
 *
 * 右栏「能放什么」应该是**可见**的：用户不该只能从顶部导航绕进去，
 * 也不该在点块之后才发现对话被换掉了。这里把可选内容列成标签，
 * 框架只负责画，选中谁由调用方的 `layout.right` 决定。
 */
export interface RightPanelTab {
  /** 与 `layout.right` 的枚举值对应 */
  key: string;
  /** 标签文字（很短：属性 / 对话） */
  label: string;
  icon?: React.ReactNode;
  /** 不可用时的说明，比如没选中块时的属性页 */
  disabledHint?: string;
}

export interface RightPanelProps {
  onClose: () => void;
  /** 头部右侧的自定义操作（比如「新对话」） */
  actions?: React.ReactNode;
  /**
   * 这一栏还能放什么 —— 画成标签，让用户看得见、点得到。
   *
   * 不传就不画（比如将来的台账配置页只有一种内容时没必要）。
   */
  tabs?: RightPanelTab[];
  /** 当前激活的 tab key */
  activeTab?: string;
  /**
   * #81（第三次）：当前标签是「有内容的当前标签」还是「只是当前标签」。
   * true 时激活态降为普通墨色（不点主色）—— 属性面板没选中块时里面没有内容，
   * 不该给出「有选中内容」那种强调态。
   */
  mutedActive?: boolean;
  /** 切换 tab */
  onTabChange?: (key: string) => void;
  footer?: React.ReactNode;
  children: React.ReactNode;
}

export function RightPanelEmpty({
  icon,
  label,
  hint,
  onClick,
  entries,
  activeKey,
}: {
  icon: React.ReactNode;
  label: string;
  hint: string;
  onClick?: () => void;
  /** 窄条上的入口图标：这一栏还能放什么 */
  entries?: { key: string; label: string; icon: React.ReactNode; onClick: () => void }[];
  /** 当前标签的 key（如 "inspector"/"chat"）：对应按钮整块高亮，不只染文字（#66）。
   *  主入口就是 inspector（属性）标签，key 固定为 "inspector"。 */
  activeKey?: string;
}) {
  return (
    <div className="pane-inspector-empty">
      <button
        type="button"
        className={"empty-rail-main" + (activeKey === "inspector" ? " is-active" : "")}
        onClick={onClick}
        aria-label={label}
        aria-current={activeKey === "inspector" ? "true" : undefined}
      >
        {icon}
        <span className="ins-empty-text">{label}</span>
      </button>
      <span className="empty-rail-help">
        <HintIcon text={hint} placement="left" />
      </span>
      {entries && entries.length > 0 && (
        <div className="empty-rail-entries">
          {entries.map((e) => (
            <Tooltip key={e.key} title={e.label} placement="left">
              <button
                type="button"
                className={"empty-rail-btn" + (activeKey === e.key ? " is-active" : "")}
                aria-label={e.label}
                aria-current={activeKey === e.key ? "true" : undefined}
                onClick={(ev) => {
                  ev.stopPropagation();
                  e.onClick();
                }}
              >
                {e.icon}
                <span className="ins-empty-text">{e.label}</span>
              </button>
            </Tooltip>
          ))}
        </div>
      )}
    </div>
  );
}

export function RightPanel({
  onClose,
  actions,
  tabs,
  activeTab,
  mutedActive,
  onTabChange,
  footer,
  children,
}: RightPanelProps) {
  return (
    <aside className="pane-inspector right-panel">
      <div className="inspector-head">
        <div className="right-panel-tabs" role="tablist" aria-label="右侧面板">
          {tabs?.map((tab) => {
            const active = tab.key === activeTab;
            const disabled = !!tab.disabledHint && !active;
            return (
              <Tooltip key={tab.key} title={disabled ? tab.disabledHint : undefined}>
                <button
                  type="button"
                  role="tab"
                  aria-selected={active}
                  disabled={disabled}
                  className={"right-panel-tab" + (active ? " active" : "") + (active && mutedActive ? " muted" : "")}
                  onClick={() => onTabChange?.(tab.key)}
                >
                  {tab.icon}
                  <span>{tab.label}</span>
                </button>
              </Tooltip>
            );
          })}
        </div>
        <div className="right-panel-actions">
          {actions}
          <Tooltip title="关闭面板">
            <button type="button" className="ins-close-btn" onClick={onClose} aria-label="关闭面板">
              <CloseOutlined />
            </button>
          </Tooltip>
        </div>
      </div>
      <div className="inspector-body right-panel-body">{children}</div>
      {footer && <div className="right-panel-footer">{footer}</div>}
    </aside>
  );
}
