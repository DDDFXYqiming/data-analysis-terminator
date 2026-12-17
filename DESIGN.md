---
version: "alpha"
name: "Violet Ledger"
description: "DAT 报告工作台。哑光内容面、低彩度交互色、局部环境柔光。晴空蓝与局部磨砂浮层。"

colors:
  canvas: "#FFFFFF"
  surface: "#F4F9FD"
  surface-sunken: "#EBF3F9"
  ink: "#1C3446"
  ink-secondary: "#294557"
  ink-tertiary: "#506879"
  ink-muted: "#425F73"
  selection: "#DCEFFC"
  focus: "#204F70"
  ink-deep: "#152F42"
  hairline: "#DFEAF1"
  hairline-soft: "#EBF2F7"
  control-edge: "#638196"
  mist: "#ECF7FF"
  primary: "#265E82"
  primary-deep: "#204F70"
  accent-teal: "#286858"
  status-warn: "#815319"
  status-danger: "#9A4040"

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
    textColor: "{colors.ink-tertiary}"
    height: 24px
  nav-status-dirty:
    textColor: "{colors.status-warn}"
    height: 24px
  nav-cta:
    backgroundColor: "{colors.selection}"
    textColor: "{colors.primary-deep}"
    rounded: "{rounded.sm}"
    height: 34px
    padding: 0 12px

  button-primary:
    backgroundColor: "{colors.primary}"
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
    textColor: "{colors.ink-secondary}"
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

DAT 是长时间阅读、核对数据和编辑报告的工作台。先用文字、间距、明度和对齐组织层次。默认给控件哑光表面，用清淡、不偏紫的天蓝色提示交互。正文、表格和图表是视线停留最久的区域，维持稳定、不透底的背景。

先让人看清当前任务、影响范围和下一步。数据表可以紧凑，涉及选择、输入和确认的区域要分组。新建或修改交互界面时，连同展开后的状态一起按[二三级界面验收](#二三级界面验收)检查。

## Colors

### 从角色选色

本文件头部是新界面与逐步迁移的目标色板。新增组件先复用对应语义色。已有实现与规范不一致时，在所改组件的 PR 说明差异和迁移范围，避免照抄旧渐变、内联色值和组件库默认亮蓝。运行时色值集中在 `web/src/palette.ts`，同步核对 CSS 变量和 `web/src/main.tsx` 的组件主题、悬停色、选中色和阴影。

| 使用场景 | 默认选择 | 强调方式 |
| --- | --- | --- |
| 正文、表格、表单、编辑右栏 | `canvas`，次级分区用 `surface` | 标题字重、间距、装饰分隔线 `hairline` |
| 普通文字、说明和图标 | `ink-secondary`、`ink-muted` | 需独立辨认的控件边界用 `control-edge`，不用浅分隔线代替 |
| 工具栏和重复操作 | 透明底、墨色字 | 悬停用 `surface-sunken`，按下用 `selection`，键盘焦点另画 `focus` |
| 当前项、待保存入口 | `selection` 底、`primary-deep` 字 | 勾选、字重或明确动词。无常驻发光、彩色侧边条或双描边 |
| 确认提交等唯一主动作 | 必要时用 `primary` 实底白字，悬停用 `primary-deep` | 每个独立操作区至多一个，可为零。禁用彩色投影和按钮渐变 |
| 成功、风险、失败 | `accent-teal`、`status-warn`、`status-danger` | 在浅底用图标与文字解释，不将整片区域染成状态色 |

### 外观与色彩层次

「系统配置 → 外观」集中设置皮肤和磨砂浮层。默认晴空蓝，磨砂开启。切换立即预览并在当前浏览器记住，不与连接配置共用保存按钮。三套皮肤保留布局、控件尺寸和焦点顺序。晴空蓝使用双侧对称渐变，薄雾蓝使用淡蓝底、细描边和外晕，湖天蓝使用双侧渐变、软阴影和 2px 上浮。目录、标题字重、输入区和工具按钮随皮肤调整，关闭磨砂不取消选中反馈。原型外框、背景装饰与切换器不进入工作台。

| 皮肤 | 侧栏 surface | 选中 selection | 柔光高点 | 装饰线 | 操作文字 primary |
| --- | --- | --- | --- | --- | --- |
| 晴空蓝 | #F4F9FD | #DCEFFC | #B7DDF6 | #72AFD6 | #265E82 |
| 薄雾蓝 | #F5F8FB | #E4EEF5 | #C7DDEA | #88ACC5 | #355B74 |
| 湖天蓝 | #F0F8FF | #CEE9FB | #9DD2F6 | #589ECE | #1C577C |

纸面留白，目录与属性栏稍冷，AI 用户气泡、选中的小节和主要编辑入口使用浅蓝底、深蓝字。装饰线仅作辅助，关键图标和键盘焦点使用深色。真实数据属于来源状态，使用蓝色和文字标明。绿色仅表示明确的业务改善或成功。工作台配色不得覆盖自定义图表系列、报告主题或导出文件。

**新增颜色的门槛。** 用 OKLCH 的 C 检查彩度，避免只看 HSL 饱和度。常驻大面积底色与环境渐变各色标 C ≤ 0.025，局部选中浅底 C ≤ 0.045，普通交互强调色 C ≤ 0.10。半透明表面检查实际合成色。语义告警、系统高对比配色、数据系列和用户报告主题不套用该上限。新增例外在 PR 列出用途、色值和可读性验证，不能以“更醒目”为唯一理由。

**对比度独立验收。** 普通文字至少 4.5∶1，大字、识别操作所需的图形、边界和焦点至少 3∶1。白字在 `primary` 上约 6.84∶1。焦点环贴近深色按钮时用浅色间隔隔开。渐变检查最弱位置，透明层检查实际底图。不降低父容器 opacity 来弱化文字或图标。

## Typography

**两套字体，一个都不许换。**

**Sora 只负责展示**：报告标题、章节标题、KPI 大数字。特征是**负字距很紧**（36px 时 -0.9px），字重 400 而非 bold。这让标题有一种「工程绘制」的性格，而不是营销口号的重量。

**显示字体的中文回退必须显式指定。** Sora 只覆盖拉丁字形，汉字会落到回退链。中文环境的回退链写成无衬线黑体族：`Sora, "Source Han Sans SC", "Noto Sans SC", "PingFang SC", "Microsoft YaHei", sans-serif`。思源和 Noto 不一定装了，最后两个系统字体兜底，不能只写 `sans-serif` 让浏览器按默认衬线或意外字体去猜。

**Inter 负责其他一切**：正文、label、表格、按钮、表单。它是这个系统里唯一的数据字体——数字必须 `font-variant-numeric: tabular-nums`，保证列对齐时数字不跳舞。

**禁止衬线体，禁止把等宽体当正文。** 等宽（JetBrains Mono）只给 block 类型名、metric id、参数 key 这类「机器标识」，且要小、要灰。

## Layout

**内容上限 1300px 居中。** 三栏是这个系统的骨架：

- 大纲栏 `248px` 固定，`#F4F9FD` 底，发丝线右边
- 画布 `flex: 1`，白底，`padding: 24px 40px 96px`，**最大宽度 1300px 居中**
- 属性栏以 336px 为基准，可调整宽度，布局按面板实际宽度切换

**卡片家族分两种，绝不混用：**
- **媒体满铺型**（图表、表格容器）：零圆角、零内边距，内容直接顶到边
- **内容型**（block 卡片、指标库卡片）：8px 圆角、`20px 24px` 内边距，白底 + 发丝线

数据表默认行高 40px，卡片间距 12px。长内容允许换行撑高。表单按任务分组，组间距大于组内距。

## Elevation & Depth

### 哑光、柔光与玻璃

1. **哑光为默认。** 固定顶栏、目录、属性、菜单、弹窗、输入框和卡片保持不透明。相邻区域用明度与间距区分。普通按钮无阴影，浮起的表面最多用一层中性阴影，例如 `0 4px 16px rgb(13 22 47 / 8%)`。不在每一行描亮边。
2. **柔光属于工作区。** 优先在「我的报告」标题与搜索区背后的空白、模块库顶部留白试用。一个视图最多一处静态柔光。白底上从角落的 `mist` 平滑淡到 `canvas`，建议在 240–360px 内消失，窄屏收短。与页面背景连续，无可见接缝。不叠四角光斑，不给每张卡片重复上色，不为渐变增加占位列。看不出层次收益就回到纯色。
3. **磨砂只用于浮层。** 图表数值浮卡、适宽与选区工具组、悬浮对话外壳、帮助气泡、保存详情、轻提示和短操作菜单可透出背景的明暗。白色 84%–94% 不透明度，背景模糊 16–20px，细亮边与一层浅蓝灰阴影。图标与数字实色，适宽图标和文字共用蓝色。卡片内不再套玻璃，长表单和报告内容保持实底。避免遮住指针所指的数值。确认对话框、危险警告不透明。

玻璃只在支持背景模糊且对比达标时启用。系统要求减少透明度、强制颜色、打印或渲染性能不足时关闭透明和模糊，使用实底或系统色。浏览器可能无法报告透明度偏好，基础样式必须能独立使用。滚动时不动画模糊半径。透明度偏好和减少动效分别处理。

**边界。** 展示模式关闭右栏时，白色滚动区延伸至右边缘。正文排版单独维持稳定，不借隐藏侧栏露出渐变。报告预览的内容层、导出的 HTML、DOCX、XLSX 和已有报告主题不继承工作台材质。

## Shapes

**圆角按对象区分。**

- `0px` — 媒体满铺型卡片、KPI 格、表格。**截图和图表永远不许圆角**，即使旁边卡片是 8px
- `4.8px` — 导航栏里的按钮。**刻意比胶囊方一点**，这是规范里明确写死的：nav 上的按钮不是主 CTA，不该享受胶囊待遇
- `8px` — 内容型卡片、面板
- `9999px` — 悬浮工具组或独立主按钮可用，工具栏内不逐个使用胶囊。

## Motion & Micro-interaction

**默认用 `0.15s cubic-bezier(0.4, 0, 0.2, 1)`**，面板级属性变化用 `0.25s` 同曲线。**不做弹跳、不做回弹、不做延迟入场。**

- 按钮悬停只改变表面明度，文字、图标和布局保持稳定。
- 可点击卡片悬停改变边界或底色，不叠加彩色投影。
- 选中态用 1px 细边、浅底和勾选标记。键盘焦点另用 2px 实线环，外留 2px，避免改变布局。
- 拖拽中：源块 `opacity: 0.45`，落点显示 `inset 0 0 0 2px` 主色虚线感
- 加载优先静态骨架或进度。保留已验收的展示与编辑双向柔光，进入编辑 480ms、退出 400ms，可中途反向。此时长只适用于模式切换，减少动态效果时直接呈现终态。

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

**Nav bar** — 白色固定顶栏，65px 高。左起品牌字标、视图切换、profile 下拉和方案菜单；右侧依次为数据与生成报告、约 22px 分隔线、保存状态 / 保存修改 / 完成编辑、AI 对话。工具组用间距和分隔线组织，按钮统一 34px 高、6px 圆角、14px/500 文字、16px 线性图标，普通操作透明底、无阴影。保存随状态出现，只表达已保存、待保存、保存中和失败重试，不再常驻主 CTA；AI 对话只在展开时显示选中态。

**品牌字标就是一行系统名。** 用 `brand` 档，中文走黑体族回退（见 Typography 一节），不带任何装饰性图形：不加圆点、图标、色块或渐变标记。

品牌区**只放系统身份**，不放当前 profile 的报告标题——换个 profile 就穿帮。报告标题属于正文，由 `report.yaml` 提供。

**Outline panel** — 目录用 `surface` 底。展示与编辑都用整行 `selection` 浅底、深蓝字、600 字重、10px 圆角与一层极轻投影。选中项略浮起，不加圆点、竖线或描边。保持标题缩进、行宽和滚动位置，键盘焦点、拖拽落点独立提示。

底部两个入口（指标库、数据源设置）沉底，用发丝线上分隔。

**Block card** — 白底、8px 圆角、发丝线、`20px 24px` 内边距。标题行依次为抓手、业务名称、类型和操作入口。技术标识放在详情中。

选中态用细边和选中标记。悬停或键盘聚焦时显示工具，触屏保留可见的操作入口。

**KPI 行** — 数字用墨色和等宽数字，标签用 `ink-muted`。变化值标方向和单位，按业务含义决定是否使用状态色。

**Table** — 全宽、透明底、零圆角。表头 `#F4F9FD` 底 + Inter 12px/500 `#294557`，行高 40px，行间 `#EBF2F7` 发丝线，末行无底线。短标识首列不折行不压缩（`width:1%; white-space:nowrap`），数值列右对齐 + tabular-nums。

**Chart** — 默认使用对比明确的线条、标记和图例区分系列，绘图区不加装饰渐变。保留报告主题的系列色与导出样式。

**Catalog（指标库）** — 全屏工作区，`#F4F9FD` 底。顶部工具条：搜索 + 四档筛选 + 计数。卡片网格 `minmax(330px, 1fr)`，展开时 `grid-column: 1/-1`。参数表四列。

**Inspector** — 白底，可调整宽度。分组标题 12px/600。标签放不下时移到输入框上方，试跑与删除分区。

**Settings modal** — 实底分组表单。敏感项用「已配置，留空保持不变」提示，不回显原值。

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

- 弹层使用上方角色色板。上传图标、重复操作和关闭按钮默认中性，链接用下划线或明确动词提示。
- 悬停、按下、选中和焦点能分别辨认，避免多重彩色描边和光晕。沿用 150ms 控件、250ms 面板过渡。开启 `prefers-reduced-motion: reduce` 时去掉位移和扫光，保留状态变化。
- 提交时标明进度并防止重复提交。失败保留输入，定位到错误并给出恢复动作。成功说明影响对象。空态给出下一步，禁用原因可通过键盘获得。

### 提交前在浏览器核对

1. 用实际入口打开到最深一层，检查默认、展开、长名称和无结果状态。涉及异步操作时补查进行中、失败和恢复。
2. 在常用桌面尺寸和 1280×720 下检查，右栏另缩至约 320px。确认无控件重叠、误截断、整页横向滚动或操作列漂移。宽数据表可在表内横向滚动。
3. 用 Tab、Shift+Tab、Enter 和 Esc 走一遍。模态框内焦点不逸出，非模态右栏可返回画布。用键盘区分各级同名操作。
4. PR 写明入口、验证尺寸和未覆盖状态。视觉改动附展开后的脱敏截图，危险操作用虚构数据验证。

## Do's and Don'ts

**Do**
- 新增或调整颜色、材质时，PR 给出对应语义色、默认与交互截图、最弱对比度及实底回退结果。检查白底、深色折线、密集表格和滚动经过工具条的场景。
- 先检查新增的 HEX、RGB、渐变、阴影、滤镜和组件主题覆盖。未复用色板的逐项说明理由，避免在各组件复制配色。

- Sora 只出现在标题和 KPI 数字上，其他一律 Inter
- 数字一律 tabular-nums
- 媒体卡片（图表/表格）保持 0 圆角
- 空态解释原因，报错给出下一步
- 动效只为回答「点到了吗」

**Don't**
- ❌ 用高彩度纯色块、彩色光晕、重复渐变或大面积玻璃争夺注意力。
- ❌ 导航 CTA 做 9999px 胶囊。它是 4.8px，刻意方一点
- ❌ 次级/ghost 按钮使用高彩度底色。保持灰（`#294557` 文字 + 透明底）
- ❌ 重投影或深色表面。层次来自发丝线 + 单层中性阴影
- ❌ 衬线体或把等宽体当正文
- ❌ 媒体满铺卡片圆角
- ❌ 仅把高彩度颜色调透明就当作可读性验证。
- ❌ 把工作台品牌色强制写入用户的图表和报告主题。
- ❌ antd 默认蓝 `#1677ff` 出现在任何地方
- ❌ 感叹号、营销口吻、「请」「您」

## 设计依据

- [Apple · Meet Liquid Glass](https://developer.apple.com/videos/play/wwdc2025/219/) 与 [Microsoft · Acrylic](https://learn.microsoft.com/en-us/windows/apps/design/style/acrylic) 参考悬浮控件与内容的分层、可读性和材质退化。
- [Carbon · Color](https://carbondesignsystem.com/elements/color/overview/) 参考中性层级与语义色。[CSS Color 4](https://www.w3.org/TR/css-color-4/#ok-lab) 定义 OKLCH。本文彩度上限、渐变范围和玻璃参数是 DAT 的设计取值。
- [WCAG 文字对比](https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html)、[非文字对比](https://www.w3.org/WAI/WCAG22/Understanding/non-text-contrast.html) 与 [MDN 减少透明度](https://developer.mozilla.org/en-US/docs/Web/CSS/Reference/At-rules/%40media/prefers-reduced-transparency) 用于验收。
