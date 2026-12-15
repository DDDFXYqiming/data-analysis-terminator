import React from "react";
import ReactDOM from "react-dom/client";
import { ConfigProvider } from "antd";
import zhCN from "antd/locale/zh_CN";
import App from "./App";
import ErrorBoundary from "./components/ErrorBoundary";
import { palette, cssVars, alpha } from "./palette";
import "./index.css";
import "./canvasMode.css";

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

/**
 * antd 主题对齐 DESIGN.md 的 token。
 *
 * 关键不是「换个主色」，而是让 antd 的默认蓝 #1677ff 在任何地方都不出现——
 * 规范里唯一的饱和色是靛紫渐变，只留给主操作。次级控件一律保持灰度。
 *
 * 色值全部来自 `palette`，不在这里写十六进制：
 * 同一个颜色写在两个文件里，改一处忘一处就是「同一屏两种紫」。
 * `colorPrimary` 取 `primaryDeep` 而非 `primary` 是**有意的** ——
 * 前者更深，按钮底和链接上的文字才有足够对比度；大面积填充仍用 `primary`。
 */
ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <ConfigProvider
      locale={zhCN}
      theme={{
        token: {
          colorPrimary: palette.primaryDeep,
          colorInfo: palette.primaryDeep,
          colorLink: palette.primaryDeep,
          colorSuccess: palette.teal,
          colorWarning: palette.warn,
          colorError: palette.danger,
          borderRadius: 8,
          borderRadiusSM: 4.8,
          borderRadiusLG: 12,
          fontSize: 13,
          fontFamily:
            'Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif',
          colorBorder: palette.hairline,
          colorBorderSecondary: palette.hairlineSoft,
          colorBgLayout: palette.canvas,
          colorBgContainer: palette.canvas,
          colorBgElevated: palette.canvas,
          colorText: palette.ink,
          colorTextSecondary: palette.inkSecondary,
          colorTextTertiary: palette.inkTertiary,
          /*
           * `#C4C7CE` 不在 palette 里 —— 它只有一个 token 用，也没有对应的
           * CSS 变量，还不构成「同一色写两遍」。硬塞进色板会让色板混进
           * 只有 antd 才认的值，反而模糊了它的边界。留在这里，写一句出处。
           */
          colorTextQuaternary: "#C4C7CE",
          colorFillAlter: palette.surface,
          controlHeight: 34,
        },
        components: {
          Button: {
            fontWeight: 500,
            // 和 --shadow-cta 同源：同一个 rgba 不该在 CSS 里再抄一遍
            primaryShadow: `${alpha(palette.primaryDeep, 0.25)} 0px 1.6px 6.4px 0px`,
          },
          Table: {
            headerBg: palette.surface,
            headerColor: palette.inkSecondary,
            borderColor: palette.hairlineSoft,
            // rowHoverBg `#FCFCFD` 同理：唯一用途、无对应 CSS 变量
            rowHoverBg: "#FCFCFD",
          },
        },
      }}
    >
      <ErrorBoundary level="page">
        <App />
      </ErrorBoundary>
    </ConfigProvider>
  </React.StrictMode>
);
