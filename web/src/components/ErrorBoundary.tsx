import React from "react";
import { palette } from "../palette";
import { HintIcon } from "./HintIcon";

export type BoundaryLevel = "page" | "block";

interface Props {
  level?: BoundaryLevel;
  /** 出问题时显示的位置标识，例如「第2章 · 块3」 */
  label?: string;
  children: React.ReactNode;
}

interface State {
  error: Error | null;
  errorInfo: string;
}

export default class ErrorBoundary extends React.Component<Props, State> {
  state: State = { error: null, errorInfo: "" };

  static getDerivedStateFromError(error: Error): Partial<State> {
    return { error };
  }

  componentDidCatch(error: Error, info: React.ErrorInfo): void {
    // 留一份组件栈在 state 里：页面上折叠显示，控制台里也打一份。
    // 生产环境用户不会开控制台，页面上那份才是他们能拿到的唯一线索。
    this.setState({
      errorInfo: (info.componentStack || "").trim().split("\n").slice(0, 8).join("\n"),
    });
    // eslint-disable-next-line no-console
    console.error("[ErrorBoundary]", this.props.label || this.props.level || "", error, info);
  }

  private reset = (): void => {
    this.setState({ error: null, errorInfo: "" });
  };

  render(): React.ReactNode {
    const { error, errorInfo } = this.state;
    if (!error) return this.props.children;

    const { level = "block", label } = this.props;
    const isPage = level === "page";

    const box: React.CSSProperties = {
      border: "1px solid #F0C4C4",
      background: "#FFF8F8",
      borderRadius: 8,
      padding: isPage ? "28px 32px" : "14px 16px",
      margin: isPage ? 48 : "8px 0",
      maxWidth: isPage ? 720 : undefined,
      fontFamily: "var(--font-sans, system-ui)",
    };

    return (
      <div style={box} role="alert">
        <div style={{ display: "flex", alignItems: "baseline", gap: 8, marginBottom: 8 }}>
          <strong style={{ color: palette.dangerDeep, fontSize: isPage ? 18 : 14 }}>
            {isPage ? "页面出错了" : "这个块渲染失败"}
          </strong>
          {label && (
            <span style={{ color: palette.inkTertiary, fontSize: 12 }}>{label}</span>
          )}
        </div>

        <div
          style={{
            color: palette.primaryDeep,
            fontSize: 13,
            lineHeight: 1.7,
            wordBreak: "break-word",
          }}
        >
          {isPage ? "其他内容不受影响的话可以先继续用。" : "其他内容不受影响。"}
          <HintIcon
            text={
              isPage
                ? "如果整页都动不了，重新加载试试。"
                : "多半是这个块的配置或数据形状不对，改完配置会重新渲染。"
            }
          />
        </div>

        <details style={{ marginTop: 10 }}>
          <summary style={{ cursor: "pointer", color: palette.inkTertiary, fontSize: 12 }}>
            技术细节
          </summary>
          <pre
            style={{
              marginTop: 8,
              background: palette.canvas,
              border: `1px solid ${palette.hairline}`,
              borderRadius: 6,
              padding: 10,
              fontSize: 11,
              lineHeight: 1.6,
              overflow: "auto",
              maxHeight: 220,
              whiteSpace: "pre-wrap",
              wordBreak: "break-word",
            }}
          >
            {String(error?.message || error)}
            {errorInfo ? `\n\n${errorInfo}` : ""}
          </pre>
        </details>

        <div style={{ marginTop: 12, display: "flex", gap: 8 }}>
          {isPage ? (
            <button
              onClick={() => window.location.reload()}
              style={{
                padding: "6px 14px",
                borderRadius: 6,
                border: "1px solid #D9DAE0",
                background: palette.canvas,
                cursor: "pointer",
                fontSize: 13,
              }}
            >
              重新加载
            </button>
          ) : (
            <button
              onClick={this.reset}
              style={{
                padding: "5px 12px",
                borderRadius: 6,
                border: "1px solid #D9DAE0",
                background: palette.canvas,
                cursor: "pointer",
                fontSize: 12,
              }}
            >
              重试
            </button>
          )}
        </div>
      </div>
    );
  }
}
