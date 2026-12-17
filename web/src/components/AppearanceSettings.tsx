import { Switch } from "antd";
import { setAppearance, useAppearance } from "../appearance";
import { skins } from "../palette";

const choices = [["sky", "晴空蓝"], ["mist", "薄雾蓝"], ["lake", "湖天蓝"]] as const;

export default function AppearanceSettings() {
  const { skin, frost, temporary } = useAppearance();
  return <section className="appearance" aria-label="工作台外观">
    <div className="skin-heading">
      <strong>外观</strong>
      <span role="status">{temporary ? "浏览器存储不可用，仅本页生效" : "即时生效 · 仅在此浏览器保存"}</span>
    </div>
    <div className="skin-controls">
      <div className="skin-options" role="group" aria-label="工作台配色">
        {choices.map(([id, title]) =>
          <button key={id} type="button" aria-pressed={skin === id} onClick={() => setAppearance({ skin: id })}>
            <span aria-hidden="true" style={{ backgroundColor: skins[id].skyLine }} />{title}
          </button>)}
      </div>
      <label className="skin-toggle"><Switch checked={frost} aria-label="磨砂浮层" onChange={value => setAppearance({ frost: value })} />磨砂浮层</label>
    </div>
    {frost && <small className="glass-fallback">受浏览器支持或系统偏好限制，当前使用不透明底色。</small>}
  </section>;
}
