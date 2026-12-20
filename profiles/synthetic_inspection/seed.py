"""Generate the public #857/#858 archive and two fictional inspection input files."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

import yaml

PROFILE = "synthetic_inspection"
FIELDS = (
    "row_id", "inspection_id", "site", "device_type", "device_code", "device_name", "period",
    "inspection_day", "opened_at", "closed_at", "status", "reading_c", "score", "flag_hit", "note",
)
# Additional explicit action flags use two existing fictional observations.
# They do not assert any completed governance action or receipt.
ACTION_FIELDS = ("candidate_marker", "candidate_completed")
# Open/end spellings intentionally distinguish arithmetic time from a declared
# business period. 007 is under two distinct parents and never a numeric key.
INITIAL = (
    ("R01", "I001", "EAST", "Pump", "007", "East-A", "2026-01", "2026-01-08",
     "2026-01-08T08:00:00+08:00", "2026-01-08T00:00:00Z", "complete", 0, 0, "yes", "sensor inspection"),
    ("R02", "I002", "EAST", "Pump", "007", "East-A", "2026-01", "2026-01-10",
     "2026-01-10T08:00:00+08:00", "2026-01-11T08:00:00+08:00", "complete", 4, 5, "no", "manual inspection"),
    ("R03", "I003", "EAST", "Fan", "009", "East-Fan", "2026-01", "2026-01-31",
     "2026-02-01T00:01:00+08:00", "2026-01-31T23:59:00+08:00", "complete", 3, None, "", "sensor manual"),
    ("R04", "I004", "WEST", "Pump", "007", "West-A", "2026-01", "2026-01-15",
     "2026-01-15T00:00:00Z", "2026-01-16T01:00:00Z", "complete", 5, 4.5, "yes", "sensor sensor"),
    ("R05", "I005", "WEST", "Pump", "007", "West-A", "2026-01", "2026-01-18",
     "invalid-clock", "2026-01-19", "open", None, 3, "", ""),
    ("R06", "I006", "WEST", "Fan", "009", "West-Fan", "2026-01", "2026-01-21",
     "2026-01-21T00:00:00Z", "2026-01-21T02:00:00Z", "complete", 1, 1, "no", "other"),
)
APPEND = (
    ("R07", "I007", "EAST", "Pump", "007", "East-Renamed", "2026-02", "2026-02-05",
     "2026-02-05T00:00:00Z", "2026-02-05T01:00:00Z", "open", 6, 5, "yes", "manual inspection"),
    ("R08", "I007", "EAST", "Pump", "007", "East-Renamed", "2026-02", "2026-02-05",
     "", "2026-02-06T00:00:00Z", "complete", 2, 0, "no", "sensor inspection"),
    ("R09", "I009", "WEST", "Pump", "007", "West-A", "2026-02", "2026-02-01",
     "2026-01-31T23:00:00+08:00", "2026-02-02T00:00:01+08:00", "complete", 0, 2, "no", "sensor manual"),
    ("R10", "I010", "EAST", "Fan", "009", "East-Fan", "2026-02", "2026-02-09",
     "2026-02-09T00:00:00Z", "2026-02-09T06:00:00Z", "complete", 4, None, "", ""),
)

# Standalone versioned synthetic feedback: no row for WEST in January.
# An explicit absence (EAST in v1) is one receipt with zero feedback items.
FEEDBACK_FIELDS = ("period", "region", "ref", "state", "feedback")
FEEDBACK_V1 = (("2026-01", "EAST", "FB01", "无反馈", ""),)
FEEDBACK_V2 = (
    ("2026-01", "EAST", "FB01", "已收到", "Synthetic guard inspection complete"),
    ("2026-02", "WEST", "FB02", "待回复", "Synthetic checklist update"),
)

CLASSIFICATION_FIELDS = ("period", "parent", "child", "definition", "aliases")
CLASSIFICATION_V1 = (
    ("2026-01", "EAST", "Pump", "东站泵组（旧名）", "EastPump"),
    ("2026-01", "WEST", "Pump", "西站泵组", "WestPump"),
    ("2026-01", "WEST", "Meter", "只在字典中的仪表", ""),
)
CLASSIFICATION_V2 = (
    ("2026-01", "EAST", "Pump", "东站泵组（新名）", "EastPump"),
    *CLASSIFICATION_V1[1:],
    ("2026-02", "EAST", "Pump", "东站新防护泵组", ""),
)
REVIEW_FIELDS = ("period", "kind", "ref", "cause", "locked", "evidence_ref")
REVIEW_V1 = (("2026-01", "WEST", "Pump", "人工保留：下一轮现场复核", "否", ""),)

# Independent hand oracle: each row is period, site, type, N, readable, sum, mean,
# completed, reported hits, known hit statuses, valid scores, mean score.
EXPECTED_WIDE = (
    ("2026-01", "EAST", "Fan", 1, 1, 3, 3, 1, 0, 0, 0, None),
    ("2026-01", "EAST", "Pump", 2, 2, 4, 2, 2, 1, 2, 2, 2.5),
    ("2026-01", "WEST", "Fan", 1, 1, 1, 1, 1, 0, 1, 1, 1),
    ("2026-01", "WEST", "Pump", 2, 1, 5, 5, 1, 1, 1, 2, 3.75),
    ("2026-02", "EAST", "Fan", 1, 1, 4, 4, 1, 0, 0, 0, None),
    ("2026-02", "EAST", "Pump", 2, 2, 8, 4, 1, 1, 2, 2, 2.5),
    ("2026-02", "WEST", "Pump", 1, 1, 0, 0, 1, 0, 1, 1, 2),
)
EXPECTED = {
    "columns": ["period","site","device_type","record_count","valid_readings","reading_sum","avg_reading",
                "completed_count","hit_count","known_hits","valid_scores","avg_score"],
    "initial": {
        "total": 6, "monthly": [["2026-01", 6]], "reading": [5, 13, 2.6],
        "quality": {"count":6,"completed":5,"valid_duration":4,"overdue":1,"time_equal":1,"time_reversed":1,
                    "time_invalid":1,"time_missing":0,"valid_score":5,"low_score":2},
        "wide": EXPECTED_WIDE[:4],
    },
    "appended": {
        "total": 10, "monthly": [["2026-01", 6],["2026-02", 4]], "reading": [9, 25, 2.78],
        "quality": {"count":10,"completed":8,"valid_duration":6,"overdue":2,"time_equal":1,"time_reversed":1,
                    "time_invalid":1,"time_missing":1,"valid_score":8,"low_score":4},
        "wide": EXPECTED_WIDE,
        "absent_key":["2026-02","WEST","Fan"], "zero_reading":["2026-02","WEST","Pump"],
        "recalculation":{"rule":"一月东站泵温度","control":4,"before":4,"after":5,"difference":1},
    },
}


def yaml_part(path: Path) -> dict:
    item = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(item, dict):
        raise ValueError(f"{path.name}: Profile part must be a mapping")
    return item


def workbook_entry():
    report = {"title":"合成设备巡检", "chapters":[{"id":"inspection","title":"巡检",
              "sections":[{"id":"wide","title":"同粒度设备巡检", "renderer":"table_section","metrics":["inspection_wide"]}]}],
              "outputs":{"markdown":[{"key":"summary","filename":"inspection.md"}],
                         "docx":[{"key":"word","filename":"inspection.docx"}]}}
    render = {"content_templates":{"sections":{"wide":{"blocks":[{
        "type":"table","title":"同粒度设备巡检", "metric":"inspection_wide","rows":"rows",
        "columns":[{"key":k,"label":label} for k,label in (
            ("period","业务期"),("site","站点"),("device_type","设备类型"),("record_count","巡检量"),
            ("valid_readings","有效温度读数"),("avg_reading","平均温度"))],
    }]}}}}
    return report, render


class ExpandedYaml(yaml.SafeDumper):
    """The import entry accepts safe YAML but deliberately rejects aliases."""
    def ignore_aliases(self, data):
        return True


def archive(output: Path, profile_dir: Path, *, workbook_only=False) -> None:
    if workbook_only:
        report, document = workbook_entry()
    else:
        # Separate owners; only the package assembler writes render.yaml.
        report = yaml_part(profile_dir / "report.yaml")
        document = yaml_part(profile_dir / "document.yaml")
    workbook = yaml_part(profile_dir / "workbook.yaml")
    if workbook.keys() & document.keys():
        raise ValueError("Workbook and document settings must not write the same render keys")
    parts = {"data":yaml_part(profile_dir/"data.yaml"),"metrics":yaml_part(profile_dir/"metrics.yaml"),
             "report":report,"render":{**document,**workbook}}
    write_archive(output, PROFILE, parts)


def write_archive(output: Path, profile: str, parts: dict) -> None:
    with ZipFile(output,"x",compression=ZIP_DEFLATED) as z:
        for part,value in parts.items():
            entry=ZipInfo(f"{profile}/{part}.yaml",date_time=(2026,1,1,0,0,0))
            entry.compress_type=ZIP_DEFLATED
            z.writestr(entry,yaml.dump(value,Dumper=ExpandedYaml,allow_unicode=True,sort_keys=False).encode("utf-8"))


def write_rows(path: Path, fields, rows) -> None:
    with path.open("x", encoding="utf-8-sig", newline="") as stream:
        writer = csv.writer(stream)
        writer.writerow(fields)
        writer.writerows(rows)


def generate(output: Path, profile_dir: Path | None = None, *, workbook_only=False) -> None:
    profile_dir = profile_dir or Path(__file__).resolve().parent
    # Refuse overwrites; never copy local evidence, credentials or workbooks.
    output.mkdir(parents=True,exist_ok=False)
    for filename, records in (("initial.csv", INITIAL), ("append.csv", APPEND)):
        values=((*row,str(row[13]=="yes").lower(),str(row[10]=="complete").lower()) for row in records)
        write_rows(output / filename, (*FIELDS,*ACTION_FIELDS), values)
    for filename, records in (("feedback-v1.csv", FEEDBACK_V1), ("feedback-v2.csv", FEEDBACK_V2)):
        write_rows(output / filename, FEEDBACK_FIELDS, records)
    for filename, records in (("classification-v1.csv", CLASSIFICATION_V1), ("classification-v2.csv", CLASSIFICATION_V2)):
        write_rows(output / filename, CLASSIFICATION_FIELDS, records)
    write_rows(output / "review-v1.csv", REVIEW_FIELDS, REVIEW_V1)
    (output/"expected.json").write_text(json.dumps(EXPECTED,ensure_ascii=False,indent=2)+"\n",encoding="utf-8")
    archive(output/f"{PROFILE}.zip",profile_dir,workbook_only=workbook_only)


def generate_library(output: Path) -> None:
    """Small second-domain check: loan identity is not the book code."""
    output.mkdir(parents=True, exist_ok=False)
    fields = ("loan", "accession", "borrow_date", "branch", "media", "is_returned")
    write_rows(output/"initial.csv", fields, (
        ("L1", "001", "2026-01-09", "Harbor", "Book", "yes"),
        ("L2", "001", "2026-01-10", "Hill", "CD", "no"),
        ("L3", "002", "2026-01-11", "Harbor", "Book", "no"),
    ))
    write_rows(output/"append.csv", fields, (("L4", "001", "2026-02-02", "Harbor", "CD", "yes"),))
    expected = {"initial": [["Harbor", "Book", 2, 1], ["Hill", "CD", 1, 0]],
                "appended": [["Harbor", "Book", 2, 1], ["Harbor", "CD", 1, 1], ["Hill", "CD", 1, 0]]}
    (output/"expected.json").write_text(json.dumps(expected, indent=2)+"\n", encoding="utf-8")
    schema = dict.fromkeys(fields, "keyword")
    schema["borrow_date"] = "date"
    data = {"engine":"duckdb", "adapter":"field_pool", "date_field":"borrow_date",
            "required_fields":list(fields),"identity_fields":["loan"],"no_empty_fields":list(fields),
            "field_types":schema,"field_aliases":dict(zip(fields, fields))}
    columns = [{"key":key,"label":label} for key,label in (
        ("branch","分馆"),("media","媒介"),("loans","借阅量"),("returns","已归还"))]
    metric = {"id":"branch_media", "module":"aggregate", "title":"分馆媒介借阅量",
              "dimensions":[{"key":k,"field":k} for k in ("branch","media")],
              "measures":[{"key":"loans","op":"count","unit":"次"},
                          {"key":"returns","op":"count","unit":"次",
                           "where":[{"field":"is_returned","op":"eq","value":"yes"}]}]}
    rowset = {"metric":"branch_media","rows":"items","columns":columns,"limit_unbounded":True}
    report = {"title":"合成图书馆借阅", "chapters":[{"id":"library","title":"借阅架",
              "sections":[{"id":"loans","title":"分馆媒介","renderer":"table_section","metrics":["branch_media"]}]}],
              "outputs":{"docx":[{"key":"word","filename":"library.docx"}]}}
    render = {"content_templates":{"sections":{"loans":{"blocks":[{"type":"table","title":"分馆媒介",**rowset}]}}},
              "ledger_directory":True,"ledger_filename":"合成借阅台账.xlsx",
              "ledgers":{"loans":{"metric":"branch_media","sheets":[{"sheet_name":"借阅量",**rowset}]}}}
    write_archive(output/"synthetic_library.zip", "synthetic_library",
                  {"data":data,"metrics":{"metrics":[metric]},"report":report,"render":render})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="path to a nonexistent output directory")
    kind = parser.add_mutually_exclusive_group()
    kind.add_argument("--workbook-only", action="store_true", help="stage workbook without the #858 document layout")
    kind.add_argument("--library", action="store_true", help="generate the smaller portable second-domain case")
    options = parser.parse_args()
    if options.library:
        generate_library(options.output)
    else:
        generate(options.output, workbook_only=options.workbook_only)
