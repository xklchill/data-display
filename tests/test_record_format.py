import json

from fastapi.testclient import TestClient

from app.parsers import parse_bytes
from app.record_format import record_format
from app.schema import analyze, to_markdown
from app.server import app
from app.store import reset

client = TestClient(app)

FETA = {
    "feta_id": 2275,
    "table_source_json": "totto_source/dev_json/example-2274.json",
    "table_array": [
        ["Year", "Award", "Result"],
        ["2013", "Drama Desk Award", "Nominated"],
        ["2017", "Laurence Olivier Award", "Won"],
        ["2017", "Tony Award", "Nominated"],
    ],
    "highlighted_cell_ids": [[1, 2], [2, 2]],
    "question": "When did Andy Karl win the Olivier Award?",
    "answer": "In 2017.",
}

WIKI = {
    "id": "wtq_0001",
    "question": "Which player scored the most goals?",
    "table": {"header": ["Player", "Goals"], "rows": [["Messi", "34"], ["Ronaldo", "30"]]},
    "answer": "Messi",
    "meta": {"source": "WikiTQ", "split": "dev"},
}


def _fmt(records, index=0, label="JSON"):
    return record_format(records, index, label, analyze(records)["fields"])


def test_fetaqa_template_shows_whole_record_with_nested_table():
    fmt = _fmt([FETA, dict(FETA, feta_id=1)], 0, "JSONL")
    text = fmt["format_text"]
    assert text.startswith("{") and text.rstrip().endswith("}")
    for key in FETA:
        assert f'"{key}"' in text
    assert "//" not in text
    assert all(line["comment"] == "" for line in fmt["format_lines"])
    assert '["Year", "Award", "Result"],' in text
    assert any(item["type"] == "nested_table" and "3 列 × 3 行" in item.get("note", "") for item in fmt["access"])
    assert "/* … 其余 1 行 */" in text
    assert "/* … 其余 1 行 */" in text
    assert "JSONL" in fmt["root_label"]
    template = fmt["format_template"]
    assert template["table_array"]["_type"] == "nested_table"
    assert template["feta_id"]["_example"] == 2275
    assert any(item["expr"] == 'record["table_array"][0]' for item in fmt["access"])


def test_wikitq_nested_object_keeps_key_names():
    text = _fmt([WIKI])["format_text"]
    assert '"table": {' in text
    assert '"header": ["Player", "Goals"]' in text
    assert '"rows": [' in text
    assert '"meta": {' in text
    assert '"source": "WikiTQ"' in text


def test_csv_row_is_object_and_marks_stored_strings():
    parsed = parse_bytes("orders.csv", b"order_id,amount,is_refund\nA1,80.0,true\nA2,3.5,false\n")
    fmt = _fmt(parsed.records, 0, "CSV")
    text = fmt["format_text"]
    assert '"order_id": "A1"' in text
    assert '"amount": "80.0"' in text
    assert "//" not in text
    # 类型推断仍在字段表里，只是不再以注释形式出现在格式模板中
    fields = {f["path"]: f["type"] for f in analyze(parsed.records)["fields"]}
    assert "amount" in fields
    assert "CSV" in fmt["root_label"]
    assert any("DictReader" in line for line in fmt["usage"])


def test_switching_record_updates_example_values():
    records = [dict(WIKI, id="a"), dict(WIKI, id="b")]
    first = _fmt(records, 0)["format_text"]
    second = _fmt(records, 1)["format_text"]
    assert '"id": "a"' in first and '"id": "b"' in second


def test_key_only_in_other_records_has_no_inline_comment():
    records = [{"id": 1, "extra": "x"}, {"id": 2}]
    fmt = _fmt(records, 1, "JSONL")
    assert '"extra": "x"' in fmt["format_text"]
    assert "本条没有这个字段" not in fmt["format_text"]
    assert "//" not in fmt["format_text"]
    assert "其他记录还有字段：extra" in fmt["note"]
    assert fmt["format_template"]["extra"]["_missing_in_this_record"] is True


def test_empty_records():
    fmt = record_format([], 0, "JSON", [])
    assert fmt["format_text"] == "{}"


def test_api_detail_and_record_include_format_and_export():
    reset()
    sid = client.post("/api/session").json()["session_id"]
    body = "\n".join(json.dumps(item, ensure_ascii=False) for item in [FETA, dict(FETA, feta_id=99)])
    uploaded = client.post(f"/api/session/{sid}/upload", files={"file": ("feta.jsonl", body.encode("utf-8"))})
    fid = uploaded.json()["file"]["id"]
    detail = client.get(f"/api/session/{sid}/files/{fid}").json()
    assert '"feta_id": 2275' in detail["record_format"]["format_text"]
    record = client.get(f"/api/session/{sid}/files/{fid}/records/1").json()
    assert '"feta_id": 99' in record["record_format"]["format_text"]
    assert '"feta_id": 99' in record["raw"]
    md = client.get(f"/api/session/{sid}/files/{fid}/export?fmt=md").text
    assert "## 单条数据格式" in md
    exported = client.get(f"/api/session/{sid}/files/{fid}/export?fmt=json").json()
    assert exported["record_format"]["format_template"]["feta_id"]["_example"] == 2275
    assert "format_skeleton" not in exported


def test_markdown_without_format_still_works():
    text = to_markdown({"filename": "a.json", "format": "JSON", "row_count": 1}, analyze([{"id": "1"}]))
    assert "## 字段" in text


def test_inline_comments_are_off_by_default():
    from app import record_format as rf

    assert rf.SHOW_INLINE_COMMENTS is False
    for records in ([FETA], [WIKI]):
        fmt = _fmt(records)
        assert "//" not in fmt["format_text"]
        assert "← 表头行" not in fmt["format_text"]
        assert all(line["comment"] == "" for line in fmt["format_lines"])
