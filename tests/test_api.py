import json
from io import BytesIO
from pathlib import Path

from fastapi.testclient import TestClient
from openpyxl import Workbook

from app.server import app

ROOT = Path(__file__).resolve().parent.parent
client = TestClient(app)


def _session() -> str:
    response = client.post("/api/session")
    assert response.status_code == 200
    return response.json()["session_id"]


def _upload(sid: str, name: str, data: bytes, mime: str = "application/octet-stream"):
    return client.post(
        f"/api/session/{sid}/upload",
        files={"file": (name, data, mime)},
    )


def test_health_and_homepage_copy():
    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["port"] == 47241
    assert body["llm"] is False
    page = client.get("/")
    assert page.status_code == 200
    assert "数据探查" in page.text
    assert "本地自动解析，不调用大模型" in page.text
    assert client.get("/static/app.js").status_code == 200
    assert client.get("/static/style.css").status_code == 200


def test_upload_classifies_and_detail_drill_in():
    sid = _session()
    wiki = [
        {
            "id": "wtq_0001",
            "question": "Which player scored the most goals?",
            "table": {
                "header": ["Player", "Club", "Goals"],
                "rows": [["Messi", "Barcelona", "34"], ["Villa", "Barcelona", "18"]],
            },
            "answer": "Messi",
        },
        {
            "id": "wtq_0002",
            "question": "Who scored 18?",
            "table": {"header": ["Player", "Club", "Goals"], "rows": [["Villa", "Barcelona", "18"]]},
            "answer": "Villa",
        },
    ]
    first = _upload(sid, "wikitq.json", json.dumps(wiki, ensure_ascii=False).encode(), "application/json")
    assert first.status_code == 200
    csv_text = "order_id,region,amount\nA1,华东,12.5\nA2,华南,8\n"
    second = _upload(sid, "orders.csv", csv_text.encode())
    assert second.status_code == 200
    catalog = client.get(f"/api/session/{sid}")
    assert catalog.status_code == 200
    groups = {group["format"]: group for group in catalog.json()["groups"]}
    assert [group["format"] for group in catalog.json()["groups"]] == ["JSON", "JSONL", "CSV", "TSV", "Excel"]
    assert len(groups["JSON"]["files"]) == 1
    assert groups["JSON"]["files"][0]["filename"] == "wikitq.json"
    assert groups["JSON"]["files"][0]["row_count"] == 2
    assert groups["JSON"]["files"][0]["has_nested_table"] is True
    assert len(groups["CSV"]["files"]) == 1
    assert groups["JSONL"]["files"] == []
    assert "size_label" in groups["CSV"]["files"][0]
    assert groups["CSV"]["files"][0]["uploaded_at"]

    fid = groups["JSON"]["files"][0]["id"]
    detail = client.get(f"/api/session/{sid}/files/{fid}")
    assert detail.status_code == 200
    payload = detail.json()
    fields = {field["path"]: field for field in payload["fields"]}
    assert fields["table"]["type"] == "nested_table"
    assert fields["question"]["role"] == "问题"
    record = client.get(f"/api/session/{sid}/files/{fid}/records/0")
    assert record.status_code == 200
    nested = record.json()["nested_tables"][0]
    assert nested["columns"][0] == "Player"
    assert nested["rows"][0][0] == "Messi"

    exported = client.get(f"/api/session/{sid}/files/{fid}/export?fmt=md")
    assert exported.status_code == 200
    assert "本地自动解析，不调用大模型" in exported.text
    assert "嵌套表" in exported.text
    json_export = client.get(f"/api/session/{sid}/files/{fid}/export?fmt=json")
    assert json_export.json()["llm"] is False

    removed = client.delete(f"/api/session/{sid}/files/{groups['CSV']['files'][0]['id']}")
    assert removed.status_code == 200
    after = {group["format"]: group["files"] for group in removed.json()["groups"]}
    assert after["CSV"] == []
    assert len(after["JSON"]) == 1


def test_excel_sheet_switch_and_ndjson_group():
    sid = _session()
    workbook = Workbook()
    train = workbook.active
    train.title = "train"
    train.append(["id", "domain", "question", "has_table", "n_cols"])
    train.append(["E-01", "finance", "上季度毛利率是多少？", True, 6])
    train.append(["E-02", "sports", "谁进球最多？", False, None])
    dev = workbook.create_sheet("dev")
    dev.append(["id", "domain", "question", "has_table", "n_cols"])
    dev.append(["E-09", "science", "哪种元素？", True, 4])
    buffer = BytesIO()
    workbook.save(buffer)
    uploaded = _upload(sid, "agent_bench.xlsx", buffer.getvalue())
    assert uploaded.status_code == 200
    fid = uploaded.json()["file"]["id"]
    assert uploaded.json()["file"]["format"] == "Excel"
    assert uploaded.json()["file"]["row_count"] == 2
    detail = client.get(f"/api/session/{sid}/files/{fid}").json()
    fields = {field["path"]: field for field in detail["fields"]}
    assert fields["has_table"]["role"] == "是否带表"
    assert fields["n_cols"]["role"] == "表列数"
    assert fields["domain"]["role"] == "领域"
    switched = client.post(f"/api/session/{sid}/files/{fid}/sheet", json={"sheet": "dev"})
    assert switched.status_code == 200
    assert switched.json()["file"]["active_sheet"] == "dev"
    assert switched.json()["file"]["row_count"] == 1
    record = client.get(f"/api/session/{sid}/files/{fid}/records/0").json()
    assert "science" in record["raw"]

    nd = _upload(sid, "dev.ndjson", b'{"feta_id": 1, "question": "q"}\n')
    assert nd.status_code == 200
    catalog = client.get(f"/api/session/{sid}").json()
    groups = {group["format"]: group["files"] for group in catalog["groups"]}
    assert len(groups["JSONL"]) == 1
    assert len(groups["Excel"]) == 1


def test_samples_round_trip():
    listed = client.get("/api/samples")
    assert listed.status_code == 200
    names = {item["name"] for item in listed.json()["samples"]}
    expected = {
        "wikitq_sample.json",
        "fetaqa_dev.jsonl",
        "orders_sample.csv",
        "eval_predictions.tsv",
        "agent_bench.xlsx",
    }
    assert expected <= names
    sid = _session()
    loaded = client.post(f"/api/session/{sid}/samples/wikitq_sample.json")
    assert loaded.status_code == 200
    file = loaded.json()["file"]
    assert file["format"] == "JSON"
    assert file["row_count"] >= 10
    assert file["has_nested_table"] is True
    detail = client.get(f"/api/session/{sid}/files/{file['id']}").json()
    fields = {field["path"]: field for field in detail["fields"]}
    assert fields["table"]["type"] == "nested_table"
    assert fields["meta.difficulty"]["role"] == "难度"
    record = client.get(f"/api/session/{sid}/files/{file['id']}/records/0").json()
    assert record["nested_tables"][0]["columns"][0] == "Player"

    feta = client.post(f"/api/session/{sid}/samples/fetaqa_dev.jsonl")
    assert feta.status_code == 200
    feta_id = feta.json()["file"]["id"]
    feta_detail = client.get(f"/api/session/{sid}/files/{feta_id}").json()
    feta_fields = {field["path"]: field for field in feta_detail["fields"]}
    assert feta_fields["table_array"]["role"] == "二维表"
    feta_row = client.get(f"/api/session/{sid}/files/{feta_id}/records/0").json()
    assert feta_row["nested_tables"][0]["columns"][:3] == ["Round", "Opponent", "Score"]

    book = client.post(f"/api/session/{sid}/samples/agent_bench.xlsx")
    excel = book.json()["file"]
    assert "train" in excel["sheets"] and "dev" in excel["sheets"]
    switched = client.post(
        f"/api/session/{sid}/files/{excel['id']}/sheet",
        json={"sheet": "dev"},
    )
    assert switched.json()["file"]["row_count"] != excel["row_count"]

    groups = {group["format"]: group["files"] for group in client.get(f"/api/session/{sid}").json()["groups"]}
    assert len(groups["JSON"]) == 1
    assert len(groups["JSONL"]) == 1
    assert len(groups["Excel"]) == 1


def test_reject_bad_upload_and_missing_session():
    sid = _session()
    bad = _upload(sid, "bad.json", b"{")
    assert bad.status_code == 400
    assert "JSON" in bad.json()["detail"]
    missing = client.get("/api/session/does-not-exist")
    assert missing.status_code == 404
    assert "会话" in missing.json()["detail"]
    assert (ROOT / "samples").is_dir()
