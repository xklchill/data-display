# 数据探查

本仓库是 [data-display](https://github.com/xklchill/data-display)。源码在仓库根目录，直接在根目录安装并运行。

本地数据集结构探查。上传一个文件后，按 **JSON / JSONL / CSV / TSV / Excel** 归进列表；点进某一个文件，查看单条记录的字段、推断类型和角色、整集分布，以及 JSON 里的嵌套表。

**本地自动解析，不调用大模型。** 不需要 API Key，不会把数据发给任何模型服务。

## 环境

- Python 3.10 及以上（开发时使用 3.12）
- 仅本机访问

## 安装

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Windows 激活虚拟环境用 `.venv\Scripts\activate`。

## 运行

在项目根目录执行：

```bash
python main.py
```

如果系统里没有 `python` 命令，用 `python3 main.py`。浏览器打开 [http://127.0.0.1:47241](http://127.0.0.1:47241)。端口固定为 **47241**，只监听本机 `127.0.0.1`。

## 怎么用

1. **上传**：一次一个文件，可点击选择或拖入。也可以先载入 `samples/` 里的试用样例。
2. **按类型归类**：首页只显示分类列表。每个文件记下文件名、大小、行数、上传时间。
3. **点进文件**：最上方是「单条数据格式」——一条样本的干净完整结构（不带类型/角色注释）和「当前样本原文」，可直接照这个结构读取 / 调用；往下是嵌表预览、字段表（路径 / 类型 / 角色 / 缺失率 / 唯一值 / 示例）、类型构成、分布，以及嵌套表预览。
4. **换一条 / 换工作表**：用记录序号切换样本；Excel 若有多个工作表，在详情里切换后再看结构。
5. **导出**：下载 schema 摘要的 JSON 或 Markdown，方便交给 data agent 当字段说明。导出的是结构摘要，不是整份原文件。

同一会话里可以连续上传多种格式，再在列表里互相点开。点「移除」会从内存丢掉该文件。

## 支持的格式

| 格式 | 扩展名 | 解析方式 |
| --- | --- | --- |
| JSON | `.json` | 单个对象，或对象数组。二维数组会用首行当表头。 |
| JSONL | `.jsonl` / `.ndjson` | 一行一条 JSON，空行跳过。 |
| CSV | `.csv` | 逗号分隔，首行是表头。 |
| TSV | `.tsv` | 制表符分隔，首行是表头。 |
| Excel | `.xlsx` | 首行为表头。多个工作表时可切换。不支持旧版 `.xls`。 |

编码优先 UTF-8（含 BOM），失败时再试 GB18030。

嵌套表（本地结构规则，不是模型判断）：

- 对象里同时有表头（`header` / `headers` / `columns`）和行（`rows` / `data` 等），例如 WikiTQ 的 `table.header` + `table.rows`
- 字段名像 `table_array`、`table`、`grid` 的二维数组（FeTaQA 一类），首行当表头
- 和问句、标签写在同一层的 `header` + `rows` 也会单独预览

类型在整列取值上推断：`int` / `float` / `bool` / `date` / `string` / `enum` / 数组 / `nested_table`。角色（主键、问题、答案、分类、数值、嵌套表等）按字段名和类型做规则猜测。

单个文件上限 100MB。超过 20000 行时只分析前 20000 行，并在页面上说明。

## 样例

`samples/` 里每种格式各有一份，可在页面上直接载入：

- `wikitq_sample.json` — JSON 对象数组，内嵌 `table.header` + `table.rows`
- `fetaqa_dev.jsonl` — 一行一条，含 `table_array` 和 `highlighted_cell_ids`
- `orders_sample.csv` — 订单扁平行
- `eval_predictions.tsv` — 评测导出（gold / pred / em / f1）
- `agent_bench.xlsx` — 工作表 `train` 与 `dev`

这些文件只是为了试用。你自己的 FeTaQA、WikiTQ 等数据按上面的格式上传即可，解析逻辑相同。

## 数据放在哪里

上传内容只留在当前进程的内存会话里，**不会写到磁盘**。重启 `python main.py` 后列表清空。没有账号，也没有密钥配置。

## 测试

```bash
pytest
```

覆盖 JSON / JSONL / CSV / TSV / Excel 解析、嵌套表识别、分类列表和详情接口。
