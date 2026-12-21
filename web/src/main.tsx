import React from "react";
import ReactDOM from "react-dom/client";
import { ConfigProvider, type ConfigProviderProps } from "antd";
import zhCN from "antd/locale/zh_CN";
import App from "./App";
import ErrorBoundary from "./components/ErrorBoundary";
import { alpha, chrome, skins, cssVars, type Palette, type Skin } from "./palette";
import { useAppearance } from "./appearance";
import { installFocusModality } from "./focusModality";
import "./index.css";
import "./canvasMode.css";
import "./motion.css";
import "./workspace.css";
import "./appearance.css";
import "./interactions.css";
import "./editorHeader.css";
import { installGlassLight } from "./glassLight";

import "@fontsource/sora/400.css";
import "@fontsource/sora/500.css";
import "@fontsource/inter/400.css";
import "@fontsource/inter/500.css";
import "@fontsource/inter/600.css";

installFocusModality();
const stopGlassLight = installGlassLight();
if (import.meta.hot) import.meta.hot.dispose(stopGlassLight);

const themeFor = (palette: Palette, ui: (typeof chrome)[Skin]): ConfigProviderProps => ({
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
      borderRadius: ui.radius,
      borderRadiusSM: Math.max(4, ui.radius - 2),
      borderRadiusLG: ui.popupRadius,
      colorBgMask: alpha(palette.inkDeep, .26),
      colorFillSecondary: palette.surfaceSunken,
      colorFillTertiary: palette.surface,
      controlItemBgHover: palette.surfaceSunken,
      boxShadowSecondary: `0 10px 32px ${alpha(palette.primaryDeep, .14)}`,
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
      Input: { activeShadow: `0 0 0 3px ${palette.selection}`, errorActiveShadow: "none" },
      InputNumber: { activeShadow: `0 0 0 3px ${palette.selection}`, errorActiveShadow: "none" },
      Select: { activeOutlineColor: palette.selection, optionSelectedBg: palette.selection,
        optionActiveBg: palette.surfaceSunken, optionSelectedColor: palette.primaryDeep },
      Tabs: { inkBarColor: palette.primary, itemActiveColor: palette.primaryDeep,
        itemHoverColor: palette.primary, itemSelectedColor: palette.primaryDeep },
      Segmented: { trackBg: palette.surfaceSunken, itemSelectedBg: palette.selection,
        itemSelectedColor: palette.primaryDeep, itemHoverBg: palette.surface },
      Menu: { itemHoverBg: palette.surfaceSunken, itemSelectedBg: palette.selection,
        itemSelectedColor: palette.primaryDeep, itemBorderRadius: ui.radius },
      Modal: { titleColor: palette.inkDeep, headerBg: "transparent" },
      Table: {
        headerBg: palette.surface,
        headerColor: palette.inkSecondary,
        borderColor: palette.hairlineSoft,
        rowHoverBg: palette.surface,
        rowSelectedBg: palette.selection,
        rowSelectedHoverBg: palette.selection,
      },
    },
  },
});

function Workbench({ children }: React.PropsWithChildren) {
  const { skin, frost } = useAppearance();
  const provider = React.useMemo(() => themeFor(skins[skin], chrome[skin]), [skin]);
  React.useLayoutEffect(() => {
    const root = document.documentElement;
    root.dataset.skin = skin;
    root.dataset.frost = frost ? "on" : "off";
    for (const [name, value] of Object.entries(cssVars(skin))) root.style.setProperty(name, value);
  }, [skin, frost]);
  return <ConfigProvider {...provider}>{children}</ConfigProvider>;
}

ConfigProvider.config({ holderRender: children => <Workbench>{children}</Workbench> });

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <Workbench>
      <ErrorBoundary level="page">
        <App />
      </ErrorBoundary>
    </Workbench>
  </React.StrictMode>,
);
