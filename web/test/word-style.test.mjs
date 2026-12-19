import assert from "node:assert/strict";
import test from "node:test";
import { applyWordStyle } from "../src/wordStyle.ts";

test("Word reference changes supplied settings only and retains existing continuation options", () => {
  const original = {
    template: "prior.docx", numbering: { enabled: true },
    page: { size: "A4", margin_cm: [2.5, 2.5, 3, 3] },
    fonts: { body: { size: 10.5, latin: "Arial", extra: "preserve" },
             levels: [{ size: 20 }, { size: 16, align: "left" }] },
    table: { repeat_header_row: true, format: "native-repeat", custom_table: true, segment_rows: 10 },
    footer: { page_number: true, format: "preserve" },
  };
  const output = applyWordStyle(original, {
    page: { size: null, margin_cm: [2, 2, 3, 3] },
    body: { size: 16, line_spacing_pt: 28, space_after_pt: 0 },
    headings: { 2: { size: 19 } },
    table: { repeat_header_row: false },
    footer: { page_number: false },
  });
  assert.deepEqual(output.page, { size: "A4", margin_cm: [2, 2, 3, 3] });
  assert.equal(output.fonts.body.size, 16);
  assert.equal(output.fonts.body.extra, "preserve");
  assert.equal(output.fonts.body.space_after_pt, 0);
  assert.deepEqual(output.fonts.levels[1], { size: 19, align: "left" });
  assert.deepEqual(output.table, { repeat_header_row: false, format: "native-repeat", custom_table: true, segment_rows: 10 });
  assert.deepEqual(output.footer, { page_number: false, format: "preserve" });
  assert.equal(output.template, "prior.docx");
  assert.equal(output.numbering, original.numbering);
  assert.equal(original.fonts.body.size, 10.5);
});
