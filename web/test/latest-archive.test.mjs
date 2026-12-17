import assert from "node:assert/strict";
import { test } from "node:test";
import { archiveKind, latestArchive } from "../src/artifacts/latestArchive.ts";

const entry = (name, generatedAt, extra = {}) => ({
  name, generated_at: generatedAt, generated_at_source: "manifest",
  profile: "本店", has_manifest: true, formats: ["html"], file_counts: {html: 1},
  ...extra,
});

test("只选同方案且清单可信的最新成品；不靠报告期、目录名或 mtime", () => {
  const older = entry("report_99991231", "2026-12-12T12:00:00");
  const newest = entry("report_1", "2026-12-17T03:20:12", {report_month: null});
  const other = entry("report_2", "2026-12-18T03:20:12", {profile: "其他店"});
  const unknown = entry("report_3", "2026-12-19T03:20:12", {profile: null});
  const adopted = entry("report_4", "2026-12-20T03:20:12", {generated_at_source: "mtime"});
  const noManifest = entry("report_5", "2026-12-21T03:20:12", {has_manifest: false});
  const empty = entry("report_6", "2026-12-22T03:20:12", {file_counts: {html: 0}});
  const malformed = entry("report_7", "2099", {});
  assert.equal(latestArchive([other,unknown,older,adopted,noManifest,newest,empty,malformed],"本店").entry,newest);
  assert.equal(latestArchive([unknown,adopted,noManifest,empty,malformed],"本店"),undefined);
  assert.equal(latestArchive([newest],""),undefined);
});

test("同一秒有多条时有稳定顺序；显式时区依绝对时间排列", () => {
  const earlier = entry("report_r", "2026-12-17T15:00:00+08:00");
  const latest = entry("report_b", "2026-12-17T08:00:00Z");
  const tied = entry("report_a", "2026-12-17T08:00:00+00:00");
  assert.equal(latestArchive([latest,earlier,tied], "本店").entry,latest);
});

test("仅归档成品被分组：HTML、Markdown、Word、XLSX，不把图或空文件当正文", () => {
  const files = [
    {format:"html",name:"当期.HTM",size:5},
    {format:"markdown",name:"当期.markdown",size:7},
    {format:"docx",name:"报告.docx",size:8},
    {format:"ledger",name:"台账.xlsx",size:9},
    {format:"html",name:"图.png",size:10},
    {format:"html",name:"空.html",size:0},
    {format:"ledger",name:"旧版.xls",size:11},
  ];
  assert.deepEqual(files.map(archiveKind),["html","markdown","docx","xlsx",undefined,undefined,undefined]);
});
