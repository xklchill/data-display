from app.schema import analyze, record_view, to_markdown


def _wiki_records():
    return [
        {
            "id": "wtq_0001",
            "question": "Which player scored the most goals?",
            "table": {
                "header": ["Player", "Club", "Goals", "Assists"],
                "rows": [
                    ["Messi", "Barcelona", "34", "18"],
                    ["Ronaldo", "Madrid", "31", "11"],
                    ["Villa", "Barcelona", "18", "7"],
                ],
            },
            "answer": "Messi",
            "meta": {"source": "WikiTQ", "split": "train", "difficulty": "easy"},
        },
        {
            "id": "wtq_0002",
            "question": "Who had more assists?",
            "table": {
                "header": ["Player", "Club", "Goals", "Assists"],
                "rows": [["Henry", "Arsenal", "25", "12"]],
            },
            "answer": "Henry",
            "meta": {"source": "WikiTQ", "split": "train", "difficulty": "hard"},
        },
        {
            "id": "wtq_0003",
            "question": "Which club shows up twice?",
            "table": {"header": ["Player", "Club"], "rows": []},
            "answer": None,
            "meta": {"source": "WikiTQ", "split": "train"},
        },
    ]


def test_nested_table_roles_and_preview():
    result = analyze(_wiki_records())
    fields = {field["path"]: field for field in result["fields"]}
    assert fields["id"]["role"] == "主键"
    assert fields["question"]["role"] == "问题"
    assert fields["table"]["type"] == "nested_table"
    assert fields["table"]["role"] == "嵌套表"
    assert fields["table"]["example"] == "4 列 × 3 行"
    assert fields["table.header"]["role"] == "表头"
    assert fields["table.header"]["type"] == "string[]"
    assert fields["table.rows"]["role"] == "单元格"
    assert fields["table.rows"]["type"] == "string[][]"
    assert fields["answer"]["role"] == "答案"
    assert "33" in fields["answer"]["null_rate_label"]
    assert fields["meta.difficulty"]["role"] == "难度"
    assert result["has_nested_table"] is True
    assert any(part["label"] == "嵌套表" for part in result["type_parts"])
    view = record_view(_wiki_records()[0], 0, 3, "JSON", None)
    table = view["nested_tables"][0]
    assert table["path"] == "table"
    assert table["columns"] == ["Player", "Club", "Goals", "Assists"]
    assert table["rows"][0][0] == "Messi"
    assert "wtq_0001" in view["raw"]


def test_table_array_not_confused_with_cell_ids():
    records = []
    for index in range(6):
        records.append(
            {
                "feta_id": 1783 + index,
                "question": "What were the key results?",
                "table_array": [
                    ["Round", "Opponent", "Score"],
                    ["Group", "Portugal", "1–0"],
                    ["Final", "Italy", "4–0"],
                ],
                "answer": "Spain beat Portugal 1–0 and Italy 4–0 in a long recap of the tournament.",
                "highlighted_cell_ids": [[1, 2], [2, 2]],
            }
        )
    result = analyze(records)
    fields = {field["path"]: field for field in result["fields"]}
    assert fields["table_array"]["type"] == "nested_table"
    assert fields["table_array"]["role"] == "二维表"
    assert fields["highlighted_cell_ids"]["type"] == "int[][]"
    assert fields["highlighted_cell_ids"]["role"] == "证据格"
    assert fields["answer"]["role"] == "长答案"
    assert fields["feta_id"]["role"] == "主键"
    view = record_view(records[0], 0, len(records), "JSONL", None)
    assert len(view["nested_tables"]) == 1
    assert view["nested_tables"][0]["columns"] == ["Round", "Opponent", "Score"]
    assert view["nested_tables"][0]["rows"][0] == ["Group", "Portugal", "1–0"]
    bar_sum = sum(bar["value"] for bar in fields["table_array"]["bars"])
    assert bar_sum == len(records)


def test_flat_csv_types():
    records = []
    regions = ["华东", "华南", "华北", "西南"]
    for index in range(8):
        records.append(
            {
                "order_id": f"A{index}",
                "region": regions[index % 4],
                "amount": f"{100 + index}.5",
                "qty": str(index % 3 + 1),
                "is_refund": "true" if index % 2 == 0 else "false",
            }
        )
    result = analyze(records)
    fields = {field["path"]: field for field in result["fields"]}
    assert fields["order_id"]["role"] == "主键"
    assert fields["region"]["type"] == "enum"
    assert fields["region"]["role"] == "分类"
    assert fields["amount"]["type"] == "float"
    assert fields["amount"]["role"] == "数值"
    assert fields["qty"]["type"] == "int"
    assert fields["is_refund"]["type"] == "bool"
    assert fields["is_refund"]["role"] == "标志"
    assert sum(bar["value"] for bar in fields["region"]["bars"]) == 8
    assert result["default_cat"] == "region"
    assert result["default_num"] == "amount"


def test_markdown_mentions_local_parse():
    text = to_markdown(
        {"filename": "a.json", "format": "JSON", "row_count": 1, "note": "识别为单条 JSON 对象。"},
        analyze([{"id": "1", "question": "q"}]),
    )
    assert "本地自动解析，不调用大模型" in text
    assert "主键" in text
    assert "question" in text


def test_sibling_header_rows_preview():
    record = {
        "statement": "Messi scored the most.",
        "label": 1,
        "header": ["Player", "Goals"],
        "rows": [["Messi", "34"], ["Villa", "18"]],
    }
    view = record_view(record, 0, 1, "JSON", None)
    assert view["nested_tables"][0]["columns"] == ["Player", "Goals"]
    assert view["nested_tables"][0]["rows"][1][0] == "Villa"
