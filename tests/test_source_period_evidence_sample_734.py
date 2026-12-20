from __future__ import annotations

from collections import Counter
import shutil

from docx import Document
from lxml import html
from openpyxl import load_workbook
from openpyxl.utils.cell import range_to_tuple

from scripts.seed_monthly_source_evidence_sample import ROOT, install, write_csv
from terminator.agent_core import TerminatorAgent
from terminator.config.profile import read_profile
from terminator.data import dataset


def verify(paths, version):
    months = {"2026-01": 4, "2026-02": 3}
    if version == 2:
        months["2026-03"] = 1
    archive = load_workbook(paths["ledger"])
    assert archive.sheetnames == ["目录", "当期流水", "历史来源登记", "历史同键核对",
                                  "反馈接入回执", "同账期地区反馈材料", "地区反馈核对"]
    for name, index in zip(archive.sheetnames[1:], range(2, 8), strict=True):
        entry = archive["目录"].cell(index, 1).hyperlink
        assert entry.target is None
        assert range_to_tuple(entry.location) == (name, (1, 1, 1, 1))
        assert archive["目录"].cell(index, 7).value == archive[name].max_row - 1

    def read(name):
        return list(archive[name].values)[1:]

    stats = Counter()
    for period, _, _, source, source_period, count in read("当期流水"):
        assert source == "合成当期流水" and source_period == period
        stats[period] += count
    assert stats == months
    histories = {r[:3]: r[3:] for r in read("历史同键核对")}
    register = {r[:3]: r[3:] for r in read("历史来源登记")}
    archive_key = ("2026-01", "北区", "设备状态")
    assert register[archive_key] == ("合成历史核对登记", "2025-11", "已接入", 2)
    assert histories[archive_key] == (2, 2, 1)
    missing = ("2026-01", "南区", "设备状态")
    assert register[missing] == ("合成历史核对登记", None, "未接入", None)
    assert histories[missing] == (1, None, 1)
    assert histories[("2026-02", "南区", "设备状态")] == (0, 0, 1)
    assert histories[("2026-02", "北区", "设备复核")] == (1, None, 0)
    feedback = {r[:3]: r[3:] for r in read("地区反馈核对")}
    receipts = {r[:3]: r[3:] for r in read("反馈接入回执")}
    notes = {r[:3]: r[3:] for r in read("同账期地区反馈材料")}
    zero = ("2026-02", "南区", "设备状态")
    unknown = ("2026-02", "北区", "设备状态")
    assert receipts[zero] == ("合成地区反馈接入台账", "2026-02", "已接入", 0)
    assert receipts[unknown] == ("合成地区反馈接入台账", None, "未接入", None)
    assert feedback[zero] == (0, 0, 1)
    assert feedback[unknown] == (None, None, 1)
    assert notes[archive_key][:2] == ("2026-02", "F02")
    if version == 2:
        late = ("2026-02", "南区", "设备复核")
        assert notes[late][:2] == ("2026-03", "F06")
        assert ("2026-03", "南区", "设备复核") not in notes
        assert feedback[late] == (1, 1, 1)
        assert feedback[("2026-03", "南区", "设备状态")] == (None, None, 1)
        assert histories[("2026-03", "北区", "设备状态")] == (1, 1, 1)
        assert histories[("2026-03", "南区", "设备状态")] == (None, None, 1)
    else:
        assert len(notes) == 1
    assert all(row[2].startswith("建议") for row in notes.values())
    assert list(archive["同账期地区反馈材料"].values)[0][-1] == "反馈方建议"
    archive.close()

    heading = "有接入回执的反馈（条）"
    zero_row = ("2026-02", "南区", "设备状态", "0", "0", "1")
    unknown_row = ("2026-02", "北区", "设备状态", "—", "—", "1")
    document = Document(paths["docx"])
    found = [[tuple(c.text for c in row.cells) for row in t.rows] for t in document.tables]
    assert any(zero_row in rows and unknown_row in rows for rows in found)
    content = html.fromstring(paths["html"].read_text())
    table = content.xpath(f"//table[.//th[normalize-space()='{heading}']]")
    assert len(table) == 1
    html_rows = [tuple(c.text_content().strip() for c in r.xpath("./td")) for r in table[0].xpath(".//tr[td]")]
    assert zero_row in html_rows and unknown_row in html_rows
    markdown = paths["markdown"].read_text()
    assert "| " + " | ".join(zero_row) + " |" in markdown
    assert "| " + " | ".join(unknown_row) + " |" in markdown


def test_real_source_period_artifacts_before_and_after_appending(tmp_path):
    profile = tmp_path / "profiles" / ROOT.name
    shutil.copytree(ROOT, profile)
    first = install(profile)
    assert (first["version"], first["rowCount"]) == (1, 15)
    assert install(profile) == first

    def render(version):
        agent = TerminatorAgent()
        artifacts = agent.generate_report(tmp_path / f"v{version}", profile_path=str(profile))
        verify(artifacts, version)
        assert {r["format"]:(r["status"],r["rows"]) for r in agent.last_finding_review["artifactChecks"]} == {
            "markdown": ("verified",2), "html": ("verified",2), "docx": ("verified",2),
            "xlsx": ("verified",4+version),
        }

    render(1)
    path = tmp_path / "march.csv"
    write_csv(path, next_month=True)
    info = dataset.import_local(profile, read_profile(str(profile))["data"], path, replace=False, expected=1)["dataset"]
    assert (info["version"], info["rowCount"]) == (2, 23)
    assert install(profile)["version"] == 2
    render(2)
