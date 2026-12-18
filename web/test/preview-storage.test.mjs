import assert from "node:assert/strict";
import test from "node:test";
import { loadRealPreviews, realPreviewFetchedAt, storeRealPreview } from "../src/previewStorage.ts";

function storage(t, maxEntries = 3) {
  const original = Object.getOwnPropertyDescriptor(globalThis, "sessionStorage");
  let raw = null;
  Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: {
    getItem: () => raw,
    setItem: (_, value) => {
      if (JSON.parse(value).length > maxEntries) throw new DOMException("", "QuotaExceededError");
      raw = value;
    },
    removeItem: () => { raw = null; },
  } });
  t.after(() => {
    if (original) Object.defineProperty(globalThis, "sessionStorage", original);
    else delete globalThis.sessionStorage;
  });
  return value => { raw = value; };
}

function result(profile, title = profile) {
  return { data: { profile, chapters: [{ title, sections: [] }], mock: false }, lastSuccessAt: "2026-06-01T12:00:00Z", stale: false };
}

test("刷新已有档案会保留最新预览，页面和重新打开时都最多保留三份", t => {
  storage(t);
  const cache = loadRealPreviews();
  for (const profile of ["a", "b", "c"]) storeRealPreview(cache, profile, result(profile));
  storeRealPreview(cache, "a", result("a", "新标题"));
  storeRealPreview(cache, "d", result("d"));
  assert.deepEqual([...cache.keys()], ["c", "a", "d"]);
  assert.deepEqual(loadRealPreviews(), cache);
  assert.equal(loadRealPreviews().get("a").data.chapters[0].title, "新标题");
});

test("示例、其他档案和损坏的会话数据都不能冒充本档案的真实取数", t => {
  const seed = storage(t);
  const cache = loadRealPreviews();
  const sample = result("a");
  sample.data.mock = true;
  storeRealPreview(cache, "a", result("a"));
  storeRealPreview(cache, "a", sample);
  storeRealPreview(cache, "a", result("b"));
  assert.deepEqual(cache.get("a"), result("a"));
  assert.deepEqual(loadRealPreviews(), cache);
  seed(JSON.stringify([["a", sample], ["b", result("a")], ["c", result("c")]]));
  assert.deepEqual([...loadRealPreviews().keys()], ["c"]);
  seed("{");
  assert.equal(loadRealPreviews().size, 0);
});

test("会话空间不足时优先持久化最近更新的档案，当前页仍可用其他结果", t => {
  storage(t, 1);
  const cache = loadRealPreviews();
  storeRealPreview(cache, "a", result("a"));
  storeRealPreview(cache, "b", result("b"));
  storeRealPreview(cache, "a", { ...cache.get("a"), stale: true });
  assert.equal(cache.size, 2);
  assert.deepEqual([...loadRealPreviews()], [["a", { ...result("a"), stale: true }]]);
});

test("单份预览超限也不能在重开时复活已失效的数据", t => {
  const seed = storage(t, 0);
  seed(JSON.stringify([["a", result("a")]]));
  const cache = loadRealPreviews();
  storeRealPreview(cache, "a", result("a", "新标题"));
  assert.equal(loadRealPreviews().size, 0);
  assert.equal(cache.get("a").data.chapters[0].title, "新标题");
});

test("只展示本方案非示例结果中的服务端原取数时间，不展示旧的浏览器写入时间", t => {
  const seed = storage(t);
  const legacy = result("a");
  seed(JSON.stringify([["a", legacy]]));
  assert.equal(realPreviewFetchedAt("a", loadRealPreviews().get("a").data), null);
  const fetched = {...legacy.data, previewFetchedAt: "2026-05-03T12:00:01Z"};
  assert.equal(realPreviewFetchedAt("a", fetched), "2026-05-03T12:00:01Z");
  assert.equal(realPreviewFetchedAt("b", fetched), null);
  assert.equal(realPreviewFetchedAt("a", {...fetched, mock: true}), null);
  assert.equal(realPreviewFetchedAt("a", {...fetched, previewFetchedAt: "broken"}), null);
});
