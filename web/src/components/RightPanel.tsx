import { ScrollCue } from "./ScrollCue";
import React from "react";
import { useFreePanel } from "./useFreePanel";
import { Button, Dropdown, Modal, Tooltip } from "antd";
import { HintIcon } from "./HintIcon";
import { CloseOutlined, SettingOutlined, MoreOutlined, FullscreenOutlined, FullscreenExitOutlined, ClearOutlined, ReloadOutlined } from "@ant-design/icons";

export interface RightPanelTab {
  key: string;
  label: string;
  icon?: React.ReactNode;
  disabledHint?: string;
}

export interface RightPanelProps {
  onClose: () => void;
  actions?: React.ReactNode;
  floating?: boolean;
  clear?: { scope: string; disabled: boolean; run: () => void };
  tabs?: RightPanelTab[];
  activeTab?: string;
  mutedActive?: boolean;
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
