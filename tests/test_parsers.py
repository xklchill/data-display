import json
from io import BytesIO

from openpyxl import Workbook

from app.parsers import ParseError, parse_bytes


def test_json_array_and_single_object():
    array = parse_bytes("a.json", json.dumps([{"id": 1}, {"id": 2}]).encode())
    assert array.format_label == "JSON"
    assert len(array.records) == 2
    single = parse_bytes("a.json", json.dumps({"id": "only"}).encode())
    assert len(single.records) == 1
    assert single.records[0]["id"] == "only"


def test_json_extra_data_hints_jsonl():
    try:
        parse_bytes("a.json", b'{"a": 1}\n{"a": 2}\n')
    except ParseError as exc:
        assert "jsonl" in str(exc)
    else:
        raise AssertionError("expected parse error")


def test_jsonl_skips_blank_lines():
    text = '\n{"id": 1, "question": "q"}\n\n{"id": 2, "question": "q2"}\n'
    parsed = parse_bytes("dev.jsonl", text.encode())
    assert parsed.format_label == "JSONL"
    assert [row["id"] for row in parsed.records] == [1, 2]
    ndjson = parse_bytes("dev.ndjson", text.encode())
    assert ndjson.format_label == "JSONL"


def test_csv_quotes_and_types_stay_strings():
    text = "order_id,region,note\nA1,华东,\"hello, world\"\nA2,华南,\n"
    parsed = parse_bytes("orders.csv", text.encode())
    assert parsed.format_label == "CSV"
    assert parsed.records[0]["note"] == "hello, world"
    assert parsed.records[1]["note"] == ""
    assert parsed.records[0]["region"] == "华东"


def test_tsv():
    text = "qid\tgold\tpred\tem\tf1\nsplit_12\tMessi\tMessi\t1\t1.0\n"
    parsed = parse_bytes("eval.tsv", text.encode())
    assert parsed.format_label == "TSV"
    assert parsed.records[0]["qid"] == "split_12"
    assert parsed.records[0]["f1"] == "1.0"


def test_xlsx_sheets():
    workbook = Workbook()
    train = workbook.active
    train.title = "train"
    train.append(["id", "domain", "n_cols"])
    train.append(["E-01", "finance", 6])
    train.append(["E-02", "sports", None])
    dev = workbook.create_sheet("dev")
    dev.append(["id", "domain", "n_cols"])
    dev.append(["E-09", "science", 3])
    buffer = BytesIO()
    workbook.save(buffer)
    data = buffer.getvalue()
    parsed = parse_bytes("bench.xlsx", data)
    assert parsed.format_label == "Excel"
    assert parsed.sheets == ["train", "dev"]
    assert parsed.active_sheet == "train"
    assert len(parsed.records) == 2
    assert parsed.records[1]["n_cols"] == ""
    switched = parse_bytes("bench.xlsx", data, sheet="dev")
    assert switched.active_sheet == "dev"
    assert switched.records[0]["domain"] == "science"


def test_bad_json_message():
    try:
        parse_bytes("bad.json", b"{")
    except ParseError as exc:
        assert "JSON" in str(exc)
    else:
        raise AssertionError("expected parse error")
