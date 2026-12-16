import { ScrollCue } from "./ScrollCue";
import React from "react";
import { useFreePanel } from "./useFreePanel";
import { Button, Dropdown, Modal, Tooltip } from "antd";
import { HintIcon } from "./HintIcon";
import { CloseOutlined, SettingOutlined, MoreOutlined, FullscreenOutlined, FullscreenExitOutlined, ClearOutlined, ReloadOutlined } from "@ant-design/icons";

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
  floating?: boolean;
  clear?: { scope: string; disabled: boolean; run: () => void };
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

export function RightPanelEmpty({ onClick }: { onClick: () => void }) {
  return (
    <div className="pane-inspector-empty">
      <button type="button" className="empty-rail-main" onClick={onClick} aria-label="属性">
        <SettingOutlined />
        <span className="ins-empty-text">属性</span>
      </button>
      <span className="empty-rail-help">
        <HintIcon text="选中画布中的内容块后，可查看和编辑它的属性" placement="left" />
      </span>
    </div>
  );
}

export function RightPanel({
  onClose,
  actions,
  floating, clear,
  tabs,
  activeTab,
  mutedActive,
  onTabChange,
  footer,
  children,
}: RightPanelProps) {
  const body = React.useRef<HTMLDivElement>(null);
  const panel = useFreePanel(!!floating);
  const more = React.useRef<HTMLButtonElement | HTMLAnchorElement>(null);
  const [menu,setMenu] = React.useState(false);
  const [modal,context] = Modal.useModal();
  const showTabs = (tabs?.length ?? 0) > 1;
  const label = panel.full ? "还原浮窗" : "最大化浮窗";
  return (
    <aside ref={panel.ref} aria-label={activeTab === "chat" ? "AI 对话" : undefined}
      data-free={panel.active ? "" : undefined} data-dragging={panel.dragging ? "" : undefined}
      data-aligned={panel.aligned ? "" : undefined} style={panel.style}
      className="pane-inspector right-panel" onKeyDown={e => {
      if (e.key === "Escape" && menu) {
        e.preventDefault(); e.stopPropagation(); setMenu(false); more.current?.focus(); return;
      }
      if (activeTab === "chat" && e.key === "Escape" && !e.defaultPrevented && !e.nativeEvent.isComposing &&
        e.currentTarget.contains(e.target as Node)) onClose();
    }}>
      {context}
      {panel.active && !panel.full && ["n","e","s","w","ne","se","sw","nw"].map(edge=>
        <div aria-hidden="true" key={edge} data-edge={edge} className="panel-edge" {...panel.handle(edge)} />)}
      <div className="inspector-head">
        {showTabs && <div className="right-panel-tabs" role="tablist" aria-label="右侧面板">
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
        </div>}
        {panel.active && <button type="button" className="panel-grip" aria-label="移动对话浮窗" aria-description="方向键移动，Shift 加方向键调整大小，回车最大化或还原"
          title="拖动或用方向键移动，Shift + 方向键调整大小，双击或按回车最大化与还原"
          {...panel.handle("")} onKeyDown={panel.keyboard} onDoubleClick={panel.toggle}
          onClick={e=>{if(e.detail===0) panel.toggle()}} />}
        <div className="right-panel-actions">
          {actions}
          {panel.active && <Tooltip title={label}><Button type="text" size="small" aria-label={label}
            icon={panel.full ? <FullscreenExitOutlined/> : <FullscreenOutlined/>} onClick={panel.toggle}/></Tooltip>}
          {clear && <Dropdown trigger={["click"]} placement="bottomRight" open={menu}
            onOpenChange={open=>setMenu(open)} menu={{items:[
              ...(panel.active ? [{key:"reset",label:"重置浮窗位置和大小",icon:<ReloadOutlined/>,
                onClick:()=>{setMenu(false);panel.reset()}}] : []),
              {key:"clear",label:"清空对话",danger:true,disabled:clear.disabled,icon:<ClearOutlined/>,onClick:()=>{
                setMenu(false);
                modal.confirm({title:"清空"+clear.scope+"？",content:"将开始新会话，清除当前输入草稿。不会修改报告或其他对话。",
                  okText:"清空",cancelText:"取消",okButtonProps:{danger:true},onOk:clear.run});
              }},
            ]}}>
            <Button ref={more} type="text" size="small" aria-label="更多对话操作" aria-haspopup="menu" aria-expanded={menu} icon={<MoreOutlined/>}/>
          </Dropdown>}
          <Tooltip title="关闭面板">
            <button type="button" className="ins-close-btn" onClick={onClose} aria-label="关闭面板">
              <CloseOutlined />
            </button>
          </Tooltip>
        </div>
      </div>
      <div ref={body} role={activeTab === "inspector" ? "region" : undefined}
        aria-label={activeTab === "inspector" ? "属性设置" : undefined} className="inspector-body right-panel-body">{children}</div>
      {activeTab === "inspector" && <ScrollCue target={body} />}
      {footer && <div className="right-panel-footer">{footer}</div>}
    </aside>
  );
}
