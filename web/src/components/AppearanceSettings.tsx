import { Switch } from "antd";
import { CheckOutlined } from "@ant-design/icons";
import { setAppearance, useAppearance } from "../appearance";
import { skins } from "../palette";

const choices = [["sky", "晴空蓝"], ["mist", "薄雾蓝"], ["lake", "湖天蓝"]] as const;

export default function AppearanceSettings() {
  const { skin, frost, temporary } = useAppearance();
  return <section className="appearance" aria-label="工作台外观">
    <strong>外观</strong>
    <div className="skin-options" role="group" aria-label="工作台配色">
      <span className="skin-current" aria-hidden="true"
        style={{ transform: `translateX(${100 * choices.findIndex(([id]) => id === skin)}%)` }} />
      {choices.map(([id, title]) => (
        <button key={id} type="button" aria-pressed={skin === id} onClick={() => setAppearance({ skin: id })}>
          <span className="skin-dot" aria-hidden="true" style={{ backgroundColor: skin === id ? skins[id].primary : skins[id].skyLine }}>
            {skin === id && <CheckOutlined />}
          </span>
          {title}
        </button>
      ))}
    </div>
    <label className="skin-toggle">
      <Switch checked={frost} aria-label="磨砂浮层" onChange={value => setAppearance({ frost: value })} />磨砂浮层
    </label>
    {temporary && <span role="status">浏览器存储不可用，仅本页生效</span>}
  </section>;
}
