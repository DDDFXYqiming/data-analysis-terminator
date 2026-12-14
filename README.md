# Data Analysis Terminator（DAT）

DAT 是一个通用的数据分析与报告生成平台。你可以导入 Excel 明细，定义统计指标，编排章节和图表，再生成 Markdown、HTML、Word 报告和 Excel 台账。

![云海市图书馆的虚构借阅月报。左侧是章节大纲，中间是各类图书的借阅占比，右侧可切换图表类型](.github/assets/library-editor.jpg)

在这份虚构的图书馆月报中，左侧是章节大纲，中间是报告画布。选中「类别结构」里的图表，就能在右侧把柱状图改成饼图。

一份 **报告档案（Profile）** 保存字段、统计指标和版式。下个月拿到新的借阅记录，可以沿用这份档案。要分析门店销售额，则可以另建档案，按门店和商品类别分组。

## 生成第一份报告

<picture>
  <source media="(max-width: 600px)" srcset=".github/assets/report-workflow-mobile.svg">
  <img src=".github/assets/report-workflow.svg" alt="从 Excel 建档，按需编排报告，导入数据，运行报告，预览并下载成品。下期沿用档案，从导入数据开始">
</picture>

下面用三条虚构的借阅记录生成一份分类统计。建档时会自动生成首张统计表，可以跳过手动编排，也无需配置大模型。

### 1. 启动编辑器

准备 Python 3.10+、Elasticsearch 8.x，以及运行前端所需的 Node.js 和 pnpm。请使用独立的测试环境。DAT 默认连接 `http://localhost:9200`，其他地址或需要认证的实例请按[运行与配置指南](docs/interfaces.md)设置连接参数。

在仓库根目录打开终端，安装依赖并启动 API。

```bash
python -m pip install -e ".[api]"
python -m uvicorn terminator.api.app:app --port 8010
```

另开一个终端，从仓库根目录启动网页。

```bash
cd web
pnpm install
pnpm dev
```

打开 [DAT 编辑器](http://localhost:5180)。请以终端显示的实际地址为准。

### 2. 从 Excel 创建档案

将下表放在 Excel 第一张工作表的左上角，首行保留列名，保存为 `loans.xlsx`。每行代表一次借阅。

| 借阅编号 | 图书类别 |
| --- | --- |
| B001 | 文学 |
| B002 | 历史 |
| B003 | 文学 |

1. 选择编辑器顶部的 **档案 → 新建或复制档案**，将「报告标题」填为「图书借阅统计」，将「档案标识」填为 `demo_loans`。
2. 选择 **从 Excel / CSV 提取字段**，打开 `loans.xlsx`，保留两列。
3. 将「首张统计表的分组字段」从默认的「借阅编号」改为 **图书类别**，点击 **创建**。

![新建档案时保留借阅编号和图书类别两列，将首张统计表的分组字段设为图书类别](.github/assets/loans-fields.jpg)

### 3. 导入借阅记录

建档时只读取了表头和样例。选择 **档案 → 导入数据（Excel / CSV）**，再次选择 `loans.xlsx`。核对两列的表头映射，保持「重建索引」未勾选，点击 **开始导入**。

![导入窗口中的表头映射。借阅编号和图书类别均匹配同名字段，示例索引读到 3 条，成功 3 条](.github/assets/loans-import.jpg)

确认索引为 `demo_loans_index`，窗口显示「读到 3 条，成功 3 条」，然后关闭窗口。

### 4. 运行报告并预览成品

点击 **运行报告**，核对档案和数据源，点击 **确认运行**。完成后打开 **成品 → 预览成品**，切到 **Markdown**。文学类有 2 次借阅（66.67%），历史类有 1 次（33.33%）。

![图书借阅统计的 Markdown 成品预览，包含分类、数量、占比和下载入口](.github/assets/loans-report.jpg)

点击预览右上角的 **下载** 即可保存当前文件。示例生成的 Markdown 和 HTML 文件也保存在 `outputs/` 下的本次报告目录中。

> 画布上标有「示意」的内容仅用于排版。网页端在 Elasticsearch 不可达时可能使用模拟数据生成文件。交付前请核对任务日志、数据来源和统计结果。

## 复用和调整分析方案

| 想调整的内容 | 对应的档案配置 |
| --- | --- |
| 工作簿列名、字段类型、目标索引和统计范围 | `data` |
| 统计方法、分组字段、筛选条件和指标依赖 | `metrics` |
| 章节顺序、小节引用的指标和正文输出格式 | `report` |
| 表格列、图表、Word 样式和 Excel 台账 | `render`（可选） |
| 由模型生成的章节解读及备用文本 | `narrative`（可选） |

档案位于 `profiles/<档案名>/`，各部分可用 YAML 或 JSON 编写。多个章节和台账可以共用同一项指标。例如，分类表和借阅占比饼图可以使用同一项分类统计。

只改了版式或指标时，保存档案后即可基于已有索引重新生成报告，无需再次导入工作簿。例如，在仓库根目录运行以下命令，即可重新生成借阅报告。

```bash
python -m terminator report --profile profiles/demo_loans
```

## 接入现有系统

- **命令行与 Python SDK**　通过脚本导入数据、试跑指标或批量生成报告。参见[运行与配置指南](docs/interfaces.md)。
- **HTTP API**　从其他应用提交任务、查询进度和下载成品。参见[接口规范](docs/integration.md)和 [OpenAPI 定义](web/openapi.json)。
- **扩展开发**　添加数据适配器、指标模块或渲染器。参见[架构与开发指南](docs/architecture.md)。

## 数据与隐私

新建档案请使用独立名称。仓库只跟踪列明的虚构示例，直接改写这些示例会留下 Git 差异。请把真实数据和输出放在本地的 `import/`、`data/`、`outputs/` 或仓库外，凭据写入 `.env`。提交前检查暂存区，反馈问题时请提供能复现的虚构样本。

本地编辑器默认面向可信用户。对外部署前请设置访问控制，限制档案、历史报告、配置和文件下载权限。启用模型分析或文件推送前，核对目标服务和发送范围。

## 许可

本项目采用 [MIT 许可证](LICENSE)。
