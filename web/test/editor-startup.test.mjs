import assert from "node:assert/strict";
import { test } from "node:test";
import { fetchEditorContext, fetchLedgers, fetchOpeningLedgers, fetchOpeningPreview, fetchPreview } from "../src/api.ts";

test("editor opening coalesces identical reads, but separates modes, profiles and explicit refreshes", async t => {
  const seen = [];
  const pending = [];
  t.mock.method(globalThis, "fetch", (url, init) => {
    seen.push([url, init?.cache]);
    return new Promise(resolve => pending.push(resolve));
  });
  const first = fetchOpeningPreview("demo", false);
  assert.equal(fetchOpeningPreview("demo", false), first);
  const example = fetchOpeningPreview("demo", true);
  const other = fetchOpeningPreview("other", false);
  const refresh = fetchPreview("demo", true);
  assert.deepEqual(seen, [
    ["/api/reports/preview?profile=demo&structure=true&reuse=true", "no-store"],
    ["/api/reports/preview?profile=demo&mock=true", "no-store"],
    ["/api/reports/preview?profile=other&structure=true&reuse=true", "no-store"],
    ["/api/reports/preview?profile=demo&refresh=true", "no-store"],
  ]);
  for (const resolve of pending.splice(0)) resolve(new Response("{}"));
  await Promise.all([first, example, other, refresh]);
  const reopened = fetchOpeningPreview("demo", false);
  assert.notEqual(reopened, first);
  pending.shift()(new Response("{}"));
  await reopened;
});

test("a failed context request is released and saving ledgers can still read a fresh revision", async t => {
  const requests = [];
  t.mock.method(globalThis, "fetch", url => new Promise(resolve => requests.push({url, resolve})));
  const context = fetchEditorContext("demo-1");
  assert.equal(fetchEditorContext("demo-1"), context);
  assert.equal(requests.length, 1);
  requests[0].resolve(new Response("unavailable", {status: 503}));
  await assert.rejects(context, {status: 503});
  const retry = fetchEditorContext("demo-1");
  requests[1].resolve(new Response(JSON.stringify({parts: {}})));
  assert.deepEqual(await retry, {parts: {}});
  const opened = fetchOpeningLedgers("demo-1");
  assert.equal(fetchOpeningLedgers("demo-1"), opened);
  const afterSave = fetchLedgers("demo-1");
  assert.notEqual(opened, afterSave);
  assert.deepEqual(requests.map(r => r.url), [
    "/api/profiles/demo-1/editor-context", "/api/profiles/demo-1/editor-context",
    "/api/profiles/demo-1/ledgers", "/api/profiles/demo-1/ledgers",
  ]);
  requests[2].resolve(new Response('{"revision":"old"}'));
  requests[3].resolve(new Response('{"revision":"new"}'));
  assert.equal((await opened).revision, "old");
  assert.equal((await afterSave).revision, "new");
});
