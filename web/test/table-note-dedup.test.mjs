import assert from "node:assert/strict";
import { test } from "node:test";
import { tableNotes, tableNoteIsRepeated } from "../src/tableNotes.ts";

const block = (note) => ({ type:"table", metric:"m", config:{source_note:"脱敏月报", note}, data:{filter_summary:"已去重"} });

test("exact scope prose displays once and remains in the raw configuration", () => {
  const table=block("注 : 筛选口径: 已去重。");
  assert.equal(tableNoteIsRepeated(table), true);
  assert.deepEqual(tableNotes(table,[]), ["来源：脱敏月报 · 筛选口径：已去重"]);
  assert.equal(table.config.note, "注 : 筛选口径: 已去重。");
});

test("contradictory or additional text is not guessed away", () => {
  for (const note of ["筛选口径：未去重", "筛选口径：已去重。仅用于核对", "{m::total}"]) {
    const table=block(note);
    assert.equal(tableNoteIsRepeated(table), false);
    assert.equal(tableNotes(table,[])[1], "注：" + note);
    assert.deepEqual(tableNotes(table,[],{},false), ["来源：脱敏月报 · 筛选口径：已去重"]);
  }
});
