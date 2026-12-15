---
version: "alpha"
name: "Violet Ledger"
description: "画像报告生成系统 · 亮色、数据优先的企业级报表工作台。近白画布、瑞士格栅、单一靛紫渐变只留给主操作。"

colors:
  canvas: "#FFFFFF"
  surface: "#F8FAFC"
  surface-sunken: "#F3F3F4"
  ink: "#000000"
  ink-secondary: "#0D162F"
  ink-tertiary: "#868A97"
  ink-muted: "#626879"
  selection: "#F1EFFF"
  focus: "#5549D8"
  ink-deep: "#1A192B"
  hairline: "#E6E7EA"
  hairline-soft: "#EEF0F3"
  primary: "#6056FF"
  primary-deep: "#3B32F9"
  accent-teal: "#0E9384"
  status-warn: "#B8791E"
  status-danger: "#C0392B"

typography:
  display-lg:
    fontFamily: Sora
    fontSize: 36px
    fontWeight: 400
    lineHeight: 1.15
    letterSpacing: -0.9px
  display-md:
    fontFamily: Sora
    fontSize: 28px
    fontWeight: 400
    lineHeight: 1.2
    letterSpacing: -0.6px
  headline-sm:
    fontFamily: Sora
    fontSize: 20px
    fontWeight: 400
    lineHeight: 1.3
    letterSpacing: -0.3px
  brand:
    fontFamily: Sora
    fontSize: 20px
    fontWeight: 600
    lineHeight: 1.25
    letterSpacing: -0.6px
  label-md:
    fontFamily: Inter
    fontSize: 14px
    fontWeight: 500
    lineHeight: 1.45
    letterSpacing: -0.5px
  body-md:
    fontFamily: Inter
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.6
    letterSpacing: 0px
  body-sm:
    fontFamily: Inter
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.55
    letterSpacing: 0px
  caption:
    fontFamily: Inter
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.5
    letterSpacing: 0px
  numeral-lg:
    fontFamily: Sora
    fontSize: 30px
    fontWeight: 500
    lineHeight: 1.1
    letterSpacing: -0.8px
  numeral-md:
    fontFamily: Inter
    fontSize: 20px
    fontWeight: 600
    lineHeight: 1.2
    letterSpacing: -0.4px
  code:
    fontFamily: "JetBrains Mono"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.5

rounded:
  none: 0px
  xs: 3px
  sm: 4.8px
  md: 8px
  lg: 12px
  pill: 9999px

spacing:
  xxs: 4px
  xs: 8px
  sm: 12px
  md: 16px
  lg: 20px
  xl: 24px
  xxl: 40px
  section: 64px

motion:
  hover:
    duration: 150ms
    timingFunction: "cubic-bezier(0.4, 0, 0.2, 1)"
  panel:
    duration: 250ms
    timingFunction: "cubic-bezier(0.4, 0, 0.2, 1)"

components:
  nav-bar:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink-secondary}"
    height: 65px
    padding: 0 24px
  nav-brand:
    textColor: "{colors.ink-deep}"
    font: "{typography.brand}"
    padding: 0px
  nav-status-idle:
    textColor: "{colors.accent-teal}"
    height: 24px
  nav-status-dirty:
    textColor: "{colors.status-warn}"
    height: 24px
  nav-cta:
    backgroundColor: "{colors.primary}"
    textColor: "#FFFFFF"
    rounded: "{rounded.sm}"
    height: 40px
    padding: 10px 20px
  button-primary:
    backgroundColor: "{colors.primary-deep}"
    textColor: "#FFFFFF"
    rounded: "{rounded.pill}"
    height: 40px
    padding: 10px 20px
  button-ghost:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.sm}"
    height: 40px
    padding: 10px 20px
  button-icon-danger:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.status-danger}"
    rounded: "{rounded.xs}"
    size: 32px
  panel-outline:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.none}"
    padding: 16px 12px
  panel-inspector:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.none}"
    padding: 16px 20px
  outline-item-active:
    backgroundColor: "{colors.surface-sunken}"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.xs}"
    height: 32px
  outline-item-idle:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.xs}"
    height: 32px
  card:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
    rounded: "{rounded.md}"
    padding: 20px 24px
  card-flush:
    backgroundColor: "{colors.canvas}"
    rounded: "{rounded.none}"
    padding: 0px
  panel:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.md}"
    padding: 16px 20px
  metric-cell:
    textColor: "{colors.ink}"
    rounded: "{rounded.none}"
    padding: 0px
  metric-cell-accent:
    textColor: "{colors.primary-deep}"
    rounded: "{rounded.none}"
    padding: 0px
  table-row:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
    height: 40px
  table-head:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink-secondary}"
    height: 36px
  table-divider:
    backgroundColor: "{colors.hairline-soft}"
    height: 1px
  divider-hairline:
    backgroundColor: "{colors.hairline}"
    height: 1px
  canvas-page:
    backgroundColor: "{colors.surface}"
    rounded: "{rounded.none}"
    padding: 24px 40px
---

## Overview

**画像报告生成系统** 是一个把 Excel 数据经 ES 聚合成 Markdown/HTML/DOCX/XLSX 报告的引擎，操作者的日常动作是「挑章节 → 调块 → 写回 YAML → 跑报告」。所以界面是**作业软件**，不是营销页。

整体气质：亮色、数据优先的企业级 SaaS。接近白色的画布，瑞士格栅式的规矩，唯一的饱和色（靛紫渐变）只留给主操作。它应该像一套穿去董事会的作业软件——安静、密、可信，让人一眼看出「这里在干正事」。

先让人看清当前任务、影响范围和下一步。数据表可以紧凑，涉及选择、输入和确认的区域要分组。新建或修改交互界面时，连同展开后的状态一起按[二三级界面验收](#二三级界面验收)检查。

## Colors

**画布是白的。** `#FFFFFF` 承担约 90% 的面积——画布、卡片、面板的底。侧栏与次级面板用带紫调的米白 `#F8FAFC` / `#F3F3F4`，**绝不是真灰**：真灰（`#F5F5F5` 那种）会让页面读起来像 2010 年的 Bootstrap 后台。

**文字是三步墨色，不是一根灰阶。**
- `#000000` 主文案：正文、表格单元格、KPI 数字
- `#0D162F` 次级/UI 标签：导航项、卡片标题、表单 label
- `#868A97` 三级注释：渲染器名、条数、占位说明

**边框只有一种：发丝线 `#E6E7EA`。** 表格行、卡片边、导航胶囊、栏间分隔全用它。需要更轻的分隔（表格内部行线）用 `#EEF0F3`。

**唯一的饱和色是靛紫。** `#6056FF → #3B32F9`。它只出现在三类地方：
1. 主操作按钮（保存、运行报告）
2. 激活态（当前章节、当前视图）
3. 四角的径向渐变晕染

其他一切都保持灰度。这条纪律的存在意义是：**让紫色在任何出现的地方都被读成「动作」**。一旦次级按钮也用了紫，主按钮就不再是唯一的行动召唤。

**次级青 `#0E9384` 极少用**：只给「正常 / 通过」这类状态。**警示色不要用纯橙纯红**——用 `#B8791E`（土黄）和 `#C0392B`（暗红），压住饱和度，让它们和灰度家族待在同一个色温里。

## Typography

**两套字体，一个都不许换。**

**Sora 只负责展示**：报告标题、章节标题、KPI 大数字。特征是**负字距很紧**（36px 时 -0.9px），字重 400 而非 bold。这让标题有一种「工程绘制」的性格，而不是营销口号的重量。

**显示字体的中文回退必须显式指定。** Sora 只覆盖拉丁字形，汉字会落到回退链。中文环境的回退链写成无衬线黑体族：`Sora, "Source Han Sans SC", "Noto Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif`。思源和 Noto 不一定装了，最后两个系统字体兜底，不能只写 `sans-serif` 让浏览器按默认衬线或意外字体去猜。

**Inter 负责其他一切**：正文、label、表格、按钮、表单。它是这个系统里唯一的数据字体——数字必须 `font-variant-numeric: tabular-nums`，保证列对齐时数字不跳舞。

**禁止衬线体，禁止把等宽体当正文。** 等宽（JetBrains Mono）只给 block 类型名、metric id、参数 key 这类「机器标识」，且要小、要灰。

## Layout

**内容上限 1300px 居中。** 三栏是这个系统的骨架：

- 大纲栏 `248px` 固定，`#F8FAFC` 底，发丝线右边
- 画布 `flex: 1`，白底，`padding: 24px 40px 96px`，**最大宽度 1300px 居中**
- 属性栏以 336px 为基准，可调整宽度，布局按面板实际宽度切换

**卡片家族分两种，绝不混用：**
- **媒体满铺型**（图表、表格容器）：零圆角、零内边距，内容直接顶到边
- **内容型**（block 卡片、指标库卡片）：8px 圆角、`20px 24px` 内边距，白底 + 发丝线

数据表默认行高 40px，卡片间距 12px。长内容允许换行撑高。表单按任务分组，组间距大于组内距。

## Elevation & Depth

**层次靠发丝线和白底上的柔和多层阴影，不靠加深面板。**

卡片阴影是复合三层，缺一层就不对：
```
rgba(13, 22, 47, 0.06) 0px 1px 2px 0px,
rgba(13, 22, 47, 0.14) 0px 6px 18px -4px,
rgba(255, 255, 255, 0.9) 0px 1px 0px 0px inset
```
第三层那个内顶亮边是关键——它给卡片一条「光是从上打下来的」的物理暗示。

**扁平控件（输入框、次级按钮）用轻量版**：
```
rgba(255, 255, 255, 0.8) 0px 1px 0px 0px inset,
rgba(13, 22, 47, 0.07) 0px 2px 8px 0px
```

**绝不用重投影**（`0 8px 30px rgba(0,0,0,0.3)` 那种），**绝不用深色面板**。浮层（下拉、弹窗）用 `backdrop-filter: blur(12px)` + 半透明白，让它看起来悬在纸面之上。

## Shapes

**圆角分三档，语义不同：**

- `0px` — 媒体满铺型卡片、KPI 格、表格。**截图和图表永远不许圆角**，即使旁边卡片是 8px
- `4.8px` — 导航栏里的按钮。**刻意比胶囊方一点**，这是规范里明确写死的：nav 上的按钮不是主 CTA，不该享受胶囊待遇
- `8px` — 内容型卡片、面板
- `9999px` — 真正的主按钮胶囊。只有画布里的主行动（保存、运行报告）配得上

## Motion & Micro-interaction

**默认用 `0.15s cubic-bezier(0.4, 0, 0.2, 1)`**，面板级属性变化用 `0.25s` 同曲线。**不做弹跳、不做回弹、不做延迟入场。**

- 按钮 hover：**加深阴影**（`0 1.6px 6.4px` → `0 3.2px 12px`），**不改颜色**
- 卡片 hover：边框从 `#E6E7EA` 到 `#D8DAE0`，阴影从无到复合阴影
- 选中态用 1px 细边、浅底和勾选标记。键盘焦点另用 2px 实线环，外留 2px，避免改变布局。
- 拖拽中：源块 `opacity: 0.45`，落点显示 `inset 0 0 0 2px` 主色虚线感
- 加载：骨架用 shimmer（`#F3F3F4` 到 `#FFFFFF` 的横向扫光）

**禁止把动效写成「好玩的动画」。** 这里每一下动都应该在回答「我刚才那下点到了吗」。

## Voice & Content Strategy

文案是**操作者视角**，不是产品介绍口吻。

- 说「已写回 YAML」，不说「保存成功！」
- 说「该模块未声明输出字段」，不说「暂无数据」
- 说「未保存」，不说「有未提交的更改」
- 报错给出**下一步动作**：「无法连接后端，请确认 API 已启动（8010 端口）」

**不用感叹号。不用「请」「您」。** 这个系统的用户是同行，不是客户。

**空态必须解释原因**，不能只放一个空框：45 个模块里 38 个没写 `output_fields`，那不是界面坏了，界面上要直说「（该模块未声明）」。

### 解释性文字的边界

默认界面只保留**任务所需**的东西：标签、内容、状态、动作。

**优先删掉**：

- 重复按钮已经说过的意思（按钮写着「预览成品」，旁边就别再写「这里只表达结构，成品请点预览成品」）
- 介绍系统能力的句子（「本工具支持 12 种图表类型」）
- 预先解释操作原理的句子（「先选章节，再选小节，然后就能加块了」）

这些话对第一次用的人有点用，之后每一次都是噪音，还和真正的状态信息抢版面。

**确有帮助的简短说明收进 `HintIcon`**：一个低调但可辨识的圆圈问号，悬停 / 键盘聚焦 / 触屏点按可看，关掉不占一行。

**必须留在外面的**（收进气泡等于挖坑）：

- **示意数据标记**：假的数字必须一眼看出来，那两个字不能藏
- 待审状态、保存失败原因
- 输入限制（字数、必填、格式）
- 删除的影响面（会连带删掉几个小节）
- 空态里「为什么没有」和「能做什么」

判据是**看不看得见会不会让人做错事**，不是这句话长不长。

删的时候按**信息用途**逐处判断，不要按 CSS 类名统一删 —— 同一个类名下面可能一半是噪音、一半是警告。

**报告正文里的列口径、业务内容不在清理范围内**：那是成品的一部分，不是界面文案。

长教程后续由站内帮助或右栏问答承接，不在界面上铺开。

## Components

**Nav bar** — 65px 高，白底，底部发丝线。左起：品牌字标（`brand` 档：Sora 20px/600，字距 -0.6px，`#1A192B`）→ 视图切换（编辑器/指标库）→ profile 下拉 → 弹簧空间 → mock 标记 / 保存状态 → 预览 / 运行报告（ghost）→ 保存（主 CTA）。

**品牌字标就是一行系统名。** 用 `brand` 档，中文走黑体族回退（见 Typography 一节），不带任何装饰性图形：不加圆点、图标、色块或渐变标记。

品牌区**只放系统身份**，不放当前 profile 的报告标题——换个 profile 就穿帮。报告标题属于正文，由 `report.yaml` 提供。

**Outline panel** — `#F8FAFC` 底。章节行可折叠，标题用 Inter label-md `#0D162F`。小节 13px `#868A97`，当前小节用整行浅底和 600 字重标识（阅读模式用 `primary-soft` 底，编辑模式用 `#F3F3F4` 底），不加侧边线、描边或阴影。切换时保持标题缩进和行宽，键盘焦点、拖拽落点独立提示。

底部两个入口（指标库、数据源设置）沉底，用发丝线上分隔。

**Block card** — 白底、8px 圆角、发丝线、`20px 24px` 内边距。标题行依次为抓手、业务名称、类型和操作入口。技术标识放在详情中。

选中态用细边和选中标记。悬停或键盘聚焦时显示工具，触屏保留可见的操作入口。

**KPI 行** — 每个数字是独立格子，透明底、零圆角、零内边距。结构自下而上：小灰 label（12px `#868A97`）→ 大数字（Sora 30px `#000000`，tabular-nums）→ 变化注释（12px，本来该是青色或土黄）。**环比这类强调数字用主色**，因为它是「值得看的变化」。

**Table** — 全宽、透明底、零圆角。表头 `#F8FAFC` 底 + Inter 12px/500 `#0D162F`，行高 40px，行间 `#EEF0F3` 发丝线，末行无底线。短标识首列不折行不压缩（`width:1%; white-space:nowrap`），数值列右对齐 + tabular-nums。

**Chart** — ECharts SVG 渲染。系列色只用主色单色 + 灰阶阶梯，**不要五彩斑斓**。网格线 `#EEF0F3`，坐标轴文字 `#868A97` 11px，柱宽上限 36px。

**Catalog（指标库）** — 全屏工作区，`#F8FAFC` 底。顶部工具条：搜索 + 四档筛选 + 计数。卡片网格 `minmax(330px, 1fr)`，展开时 `grid-column: 1/-1`。参数表四列。

**Inspector** — 白底，可调整宽度。分组标题 12px/600。标签放不下时移到输入框上方，试跑与删除分区。

**Settings modal** — 浮层，`backdrop-filter: blur(12px)` + 半透明白。敏感项显示空 + placeholder「`***（21 字符） — 留空保持不变`」。

## 二三级界面验收

适用于弹窗、抽屉、右栏、展开卡片及其内部的选择器、预览和确认层。以下规则也适用于组件库的默认控件。保留现有报告输出样式。

### 展开后先看什么

- 标题写动作和对象，业务名称优先。技术 ID、配置键和原始字段名放到可复制的详情，重名时就近显示区分信息。
- 首屏先给必填项和常用选择。依赖某个选项的字段在启用后展开。高级组按内容命名，例如「超时与重试」，收起时显示非默认项或错误数量。
- 弹窗按标题、可滚动内容、操作区排列。外沿留 24px，窄面板可收至 16px。组间 16–24px，组内 8–12px，标签与控件间 4–8px。共用左边线，换行说明对齐正文。页脚不得遮住最后一项或焦点。
- 同一层只突出一个下一步。取消和返回保持中性。进入子层后保留来源的筛选、滚动和未提交输入。Esc 先关闭最上层，焦点回到触发控件。有未保存输入时提供保留或放弃的选择。

### 选择、列表与风险

- 窄栏改用单列。卡片先显示用途、适用状态和可执行动作，再展开示例、依赖和参数。长列表提供搜索和分组，模式切换与对象选择分开。展开后保持标题可见，避免内容全落在视口外。
- 文件与重复编辑行使用共享列轨道，名称可换行，数值右对齐，操作列位置固定。窄屏将次要信息换到下一行。图标沿用同一套线性图标，约 16px，点击区域至少 32×32px。纯图标按钮有可访问名称，写清动作和对象，例如「删除工作表 各门店订单量」。
- 导入时默认合并更新。整份替换单独成组选取，选中后就近显示受影响对象、备份入口和明确的确认动作。说明与链接独立于选项点击区，用描述关联控件。风险不能只靠斜体、颜色或悬停传达。

### 色彩与反馈

- 弹层仅主操作使用品牌渐变。上传图标、普通链接、重复操作和关闭按钮默认用中性墨色。选中底用 `selection`，键盘焦点用 `focus`。必要说明用 `ink-muted` 或更深颜色，正文对背景至少 4.5∶1，关键图标和焦点至少 3∶1。
- 悬停、按下、选中和焦点能分别辨认，避免多重紫色描边和光晕。沿用 150ms 控件、250ms 面板过渡。开启 `prefers-reduced-motion: reduce` 时去掉位移和扫光，保留状态变化。
- 提交时标明进度并防止重复提交。失败保留输入，定位到错误并给出恢复动作。成功说明影响对象。空态给出下一步，禁用原因可通过键盘获得。

### 提交前在浏览器核对

1. 用实际入口打开到最深一层，检查默认、展开、长名称和无结果状态。涉及异步操作时补查进行中、失败和恢复。
2. 在常用桌面尺寸和 1280×720 下检查，右栏另缩至约 320px。确认无控件重叠、误截断、整页横向滚动或操作列漂移。宽数据表可在表内横向滚动。
3. 用 Tab、Shift+Tab、Enter 和 Esc 走一遍。模态框内焦点不逸出，非模态右栏可返回画布。用键盘区分各级同名操作。
4. PR 写明入口、验证尺寸和未覆盖状态。视觉改动附展开后的脱敏截图，危险操作用虚构数据验证。

## Do's and Don'ts

**Do**
- 白底承载 90% 的面积，米白只用在侧栏和次级面板
- 靛紫只给主 CTA、激活态、四角晕染
- Sora 只出现在标题和 KPI 数字上，其他一律 Inter
- 数字一律 tabular-nums
- 媒体卡片（图表/表格）保持 0 圆角
- 空态解释原因，报错给出下一步
- 动效只为回答「点到了吗」

**Don't**
- ❌ 整屏铺紫渐变。四角各约 3% 面积，首屏保持白为主
- ❌ 导航 CTA 做 9999px 胶囊。它是 4.8px，刻意方一点
- ❌ 次级/ghost 按钮染紫。保持灰（`#0D162F` 文字 + 透明底）
- ❌ 重投影或深色表面。层次来自发丝线 + 柔和多层阴影
- ❌ 衬线体或把等宽体当正文
- ❌ 媒体满铺卡片圆角
- ❌ 真灰（`#F5F5F5` / `#FAFAFA`）——必须是带紫调的米白
- ❌ 五彩图表。主色单色 + 灰阶
- ❌ antd 默认蓝 `#1677ff` 出现在任何地方
- ❌ 感叹号、营销口吻、「请」「您」
