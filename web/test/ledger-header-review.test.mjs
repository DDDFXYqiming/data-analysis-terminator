import assert from "node:assert/strict";
import test from "node:test";
import { attachHeaderReview, headerProofs, ledgerOptionsForSave, headerScopeMessage } from "../src/ledgerHeaderReview.ts";

test("header review marks only pending drafts; formal options preserve everything else", () => {
  const token = "4".repeat(32);
  const ledgers = attachHeaderReview([{key:"new1",options:{portable:true}}, {key:"new2",options:{}}],token);
  assert.deepEqual(headerProofs([{key:"old",options:{legacy:1}},...ledgers]),[{token,keys:["new1","new2"]}]);
  assert.deepEqual(ledgerOptionsForSave(ledgers[0].options),{portable:true});
  assert.deepEqual(ledgerOptionsForSave(ledgers[1].options),{});
});

test("real empty, returned partial, unknown and invalid selection are separate states", () => {
  const scope = {filtered:0,returned:0};
  assert.match(headerScopeMessage({exportScope:{...scope,upstream:"declared"}}),/确实为空/);
  assert.match(headerScopeMessage({exportScope:{...scope,upstream:"limited"}}),/不能断言为空/);
  assert.match(headerScopeMessage({exportScope:{...scope,upstream:"unknown"}}),/范围未知/);
  assert.match(headerScopeMessage({exportScope:{...scope,returned:null}}),/不能当作空表/);
  assert.match(headerScopeMessage({exportScope:{...scope},columnError:"bad"}),/缺少/);
  assert.match(headerScopeMessage({mock:true}),/示例数据/);
});
