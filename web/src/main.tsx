import React from "react";
import ReactDOM from "react-dom/client";
import { ConfigProvider, type ConfigProviderProps } from "antd";
import zhCN from "antd/locale/zh_CN";
import App from "./App";
import ErrorBoundary from "./components/ErrorBoundary";
import { palette, cssVars } from "./palette";
import { installFocusModality } from "./focusModality";
import "./index.css";
import "./canvasMode.css";
import "./motion.css";
import "./workspace.css";

// 字体自托管（不依赖外网 CDN）：Sora 只负责展示，Inter 负责其他一切
import "@fontsource/sora/400.css";
import "@fontsource/sora/500.css";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";

/*
 * 把 palette 写进 :root。
 *
 * 这是「CSS 从 antd 派生」那条路的实现：变量值来自 `palette.ts`，
 * 和下面 antd token 读的是**同一个常量**，所以两边不可能再漂。
 *
 * 用内联 style 而不是再生成一个 css 文件：这一份变量只有十几个，
 * 内联在首屏 HTML 里直接生效，不需要额外的请求或构建步骤。
 */
for (const [name, value] of Object.entries(cssVars())) {
  document.documentElement.style.setProperty(name, value);
}
installFocusModality();

// 普通组件与 Modal.confirm 等独立挂载的静态弹窗共用状态色。
const provider: ConfigProviderProps = {
  locale: zhCN,
  wave: { disabled: true },
  theme: {
    token: {
      colorPrimary: palette.primary,
      colorPrimaryHover: palette.primaryDeep,
      colorPrimaryActive: palette.inkDeep,
      colorPrimaryBg: palette.selection,
      colorPrimaryBgHover: palette.selection,
      colorPrimaryBorder: palette.controlEdge,
      colorPrimaryBorderHover: palette.primaryDeep,
      colorPrimaryText: palette.primaryDeep,
      colorPrimaryTextHover: palette.inkSecondary,
      colorPrimaryTextActive: palette.inkDeep,
      colorInfo: palette.primary,
      colorLink: palette.primaryDeep,
      colorLinkHover: palette.inkSecondary,
      colorLinkActive: palette.inkDeep,
      colorSuccess: palette.teal,
      colorWarning: palette.warn,
      colorError: palette.danger,
      colorErrorHover: palette.dangerDeep,
      colorErrorActive: palette.dangerDeep,
      colorErrorBorder: palette.danger,
      colorErrorBorderHover: palette.dangerDeep,
      colorIcon: palette.inkMuted,
      colorIconHover: palette.inkSecondary,
      colorBorder: palette.controlEdge,
      colorBorderSecondary: palette.hairlineSoft,
      colorBorderDisabled: palette.hairline,
      colorBgLayout: palette.canvas,
      colorBgContainer: palette.canvas,
      colorBgContainerDisabled: palette.surfaceSunken,
      colorBgElevated: palette.canvas,
      colorText: palette.ink,
      colorTextSecondary: palette.inkSecondary,
      colorTextTertiary: palette.inkTertiary,
      colorTextQuaternary: palette.inkTertiary,
      colorTextPlaceholder: palette.inkTertiary,
      colorTextDisabled: palette.inkTertiary,
      colorFillAlter: palette.surface,
      controlItemBgActive: palette.selection,
      controlItemBgActiveHover: palette.selection,
      lineWidthFocus: 2,
      controlOutlineWidth: 0,
      controlTmpOutline: palette.primaryDeep,
      borderRadius: 8,
      borderRadiusSM: 4.8,
      borderRadiusLG: 12,
      fontSize: 13,
      fontFamily:
        'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
      controlHeight: 34,
    },
    components: {
      Button: {
        fontWeight: 500,
        primaryShadow: "none",
        defaultShadow: "none",
        dangerShadow: "none",
        defaultColor: palette.inkSecondary,
        defaultHoverColor: palette.ink,
        defaultHoverBorderColor: palette.inkMuted,
        defaultActiveColor: palette.ink,
        defaultActiveBorderColor: palette.inkSecondary,
        defaultActiveBg: palette.surfaceSunken,
      },
      Input: { activeShadow: "none", errorActiveShadow: "none" },
      InputNumber: { activeShadow: "none", errorActiveShadow: "none" },
      Select: { activeOutlineColor: "transparent", optionSelectedBg: palette.selection },
      Table: {
        headerBg: palette.surface,
        headerColor: palette.inkSecondary,
        borderColor: palette.hairlineSoft,
        rowHoverBg: "#FCFCFD",
        rowSelectedBg: palette.selection,
        rowSelectedHoverBg: palette.selection,
      },
    },
  },
};

ConfigProvider.config({ holderRender: children => <ConfigProvider {...provider}>{children}</ConfigProvider> });

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ConfigProvider {...provider}>
      <ErrorBoundary level="page">
        <App />
      </ErrorBoundary>
    </ConfigProvider>
  </React.StrictMode>,
);
