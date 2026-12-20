import { test } from "node:test";
import assert from "node:assert/strict";
import { fieldChoices, ledgerPreviewFields, ledgerTrialKey, observedGroups } from "../src/ledgerFieldChoices.ts";

test("real observed rowset overrides hints only for the same rowset", () => {
  const catalog = { result_schema: { rowSets: { months: { date: {}, obsolete: {} }, absent: { test: {} } } } };
  const observed = observedGroups({ months: [{ date: "01", nested: { key: "001" } }], mapping: { abc: 40 } });
  const result = fieldChoices(catalog, observed);
  assert.deepEqual(result.groups.get("months"), ["date", "nested.key"]);
  assert.deepEqual(result.groups.get("absent"), ["test"]);
  assert.deepEqual(result.groups.get("mapping"), ["key", "count"]);
  assert.equal(result.origins.get("months"), "observed");
  assert.equal(result.origins.get("absent"), "declared");
});

test("sample, erroneous result and differently identified results cannot provide real hints", () => {
  const template = { chapters: [{ sections: [{ blocks: [
    { metric:"good", data:{ id:"good", rows:[{ a:0, _trace:"not a column" }] } },
    { metric:"sample", sample:true, data:{ rows:[{ fake:0 }] } },
    { metric:"mismatch", data:{ id:"some-other-metric", rows:[{ another:0 }] } },
    { metric:"error", data:{ _error:"missing", rows:[{ fake:0 }] } },
  ] }] }] };
  assert.deepEqual(ledgerPreviewFields({ ...template, mock:true }), new Map());
  const result = ledgerPreviewFields({ ...template, mock:false });
  assert.deepEqual(result.get("good")?.get("rows"), ["a"]);
  assert.equal(result.has("sample"), false);
  assert.equal(result.has("mismatch"), false);
  assert.equal(result.get("error")?.size, 0);
});

test("trial request keys agree with the cancellable backend header", () => {
  const first = ledgerTrialKey();
  assert.match(first, /^[0-9a-f]{32}$/);
  assert.notEqual(first, ledgerTrialKey());
});
