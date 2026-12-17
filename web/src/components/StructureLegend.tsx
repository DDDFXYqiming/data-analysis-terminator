import { QuestionCircleOutlined } from "@ant-design/icons";
import { Popover } from "antd";

const LEVELS: Array<{ term: string; meaning: string }> = [
  {
    term: "模块",
    meaning: "统计方法的模板。比如「按分类统计分布」「按月看趋势」。它只是一套算法，还没有接你的数据。",
  },
  {
    term: "指标",
    meaning: "拿某个模块，配上你方案里的字段和参数，存下来的一份配置。多个小节可以共用同一个指标。",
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
      <span className="hint-icon structure-legend-trigger" role="button" aria-label="报告结构说明" tabIndex={0}>
        <QuestionCircleOutlined />
      </span>
    </Popover>
  );
}
