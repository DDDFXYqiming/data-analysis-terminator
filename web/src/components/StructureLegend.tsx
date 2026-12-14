import { QuestionCircleOutlined } from "@ant-design/icons";
import { Popover } from "antd";

/**
 * 「报告结构」这一栏里的五个词到底指什么（issue #519）。
 *
 * ## 为什么需要它
 *
 * 界面上同时出现五个层级词 —— 模块、指标、块、小节、章节 —— 但没有任何一处
 * 解释它们的关系。小白用户看到「新建指标」和「添加块」会以为是一回事，
 * 实际上「模块」是统计方法的**模板**（比如「按分类统计分布」），
 * 「指标」是这个模板在**当前档案里的一份配置**，而「块」是报告里
 * 真正占位置的那一段（一张图、一张表或一段文字）。
 *
 * ## 为什么不是一段常驻的引导
 *
 * 常驻引导只在第一次有用，之后纯粹占地方。所以做成点开才看：图标放在
 * 「报告结构」标题旁边，不主动弹、不打断任何流程。
 *
 * ## 文案口径来自 README
 *
 * 项目的 README 里把这件事写得比代码注释清楚：「一份报告档案保存字段、
 * 统计指标和版式」「多个章节和台账可以共用同一项指标」。这里沿用同一套
 * 说法，避免界面和文档各说一套。
 */
const LEVELS: Array<{ term: string; meaning: string }> = [
  {
    term: "模块",
    meaning: "统计方法的模板。比如「按分类统计分布」「按月看趋势」。它只是一套算法，还没有接你的数据。",
  },
  {
    term: "指标",
    meaning: "拿某个模块，配上你档案里的字段和参数，存下来的一份配置。多个小节可以共用同一个指标。",
  },
  {
    term: "块",
    meaning: "报告里真正占位置的那一段：一张图、一张表，或一段文字。一个块通常引用一个指标。",
  },
  {
    term: "小节",
    meaning: "若干块的集合，报告里对应一个编号（比如 1.2）。",
  },
  {
    term: "章节",
    meaning: "若干小节的集合，报告里的一级标题。",
  },
];

const CONTENTS = (
  <div className="structure-legend">
    <p className="structure-legend-lead">
      从「算数的方法」到「报告里的一段」，是这么串起来的：
    </p>
    <div className="structure-legend-chain" aria-hidden="true">
      模块 → 指标 → 块 → 小节 → 章节
    </div>
    <dl className="structure-legend-list">
      {LEVELS.map((item) => (
        <div key={item.term} className="structure-legend-item">
          <dt>{item.term}</dt>
          <dd>{item.meaning}</dd>
        </div>
      ))}
    </dl>
    <p className="structure-legend-foot">
      所以「新建指标」是把一个模块接到你的数据上；「添加块」是把一个指标放进报告的某一节。
      同一个指标可以放进多个块，改一次全都跟着变。
    </p>
  </div>
);

export function StructureLegend() {
  return (
    <Popover
      content={CONTENTS}
      title="这五个词是什么关系"
      placement="bottomLeft"
      trigger={["click"]}
      overlayClassName="structure-legend-pop"
    >
      {/*
        和 HintIcon 一样用 span 包一层给稳定命中区，并让键盘能聚焦。
        这里用 click 触发（不是 hover）—— 内容比一行提示长得多，
        悬停路过会误弹，而且键盘用户没法「悬停」。
      */}
      <span className="hint-icon structure-legend-trigger" role="button" aria-label="报告结构说明" tabIndex={0}>
        <QuestionCircleOutlined />
      </span>
    </Popover>
  );
}
