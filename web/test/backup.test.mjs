import assert from "node:assert/strict";
import test from "node:test";
import { readBackup } from "../src/backup.ts";

const payload = '{"_id":"a","_source":{"name":"甲"}}\n';
const headers = {
  "Content-Type": "application/x-ndjson",
  "Content-Disposition": "attachment; filename*=UTF-8''%E5%9B%BE%E4%B9%A6.jsonl",
  "Content-Length": String(Buffer.byteLength(payload)),
  "X-Backup-Records": "1",
};

test("完整下载保留 UTF-8 内容、文件名和记录数", async () => {
  const result = await readBackup(new Response(payload, { headers }));
  assert.equal(result.filename, "图书.jsonl");
  assert.equal(result.count, "1");
  assert.equal(await result.file.text(), payload);
});

test("已核实的空索引可以导出空文件", async () => {
  const result = await readBackup(new Response("", {
    headers: { ...headers, "Content-Length": "0", "X-Backup-Records": "0" },
  }));
  assert.equal(result.count, "0");
  assert.equal(result.file.size, 0);
});

test("不把错误、缺失的核对信息或截断的正文当作备份", async () => {
  const error = new Response(JSON.stringify({ detail: "索引不可用" }), { status: 503 });
  await assert.rejects(readBackup(error), /索引不可用/);
  for (const response of [
    new Response(payload, { headers: { "Content-Type": "application/x-ndjson" } }),
    new Response("{}", { headers: { ...headers, "Content-Type": "application/json" } }),
    new Response(payload.slice(0, 8), { headers }),
    new Response("", { headers: { ...headers, "Content-Length": "0" } }),
    new Response(payload, { headers: { ...headers, "X-Backup-Records": "0" } }),
  ]) await assert.rejects(readBackup(response), /备份/);
});
