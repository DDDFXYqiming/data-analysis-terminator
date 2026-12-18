import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import test from "node:test";
import { addDesignCard, parseDesignCard, selectAnswer } from "../src/chat/designCards.ts";
const ID = ch => ch.repeat(32);
const cardInput = { v:1, revision:1, turnId:ID("a"), scope:ID("b"), cardId:ID("c"), stepId:"tool17",
  expiresAt:10, title:"选一个口径", fallback:"可以直接写答案", kind:"choice",
  options:[{id:ID("d"),label:"数记录"},{id:ID("e"),label:"数读者"}] };
test("拒绝未知格式、重复、迟到和串方案卡片；选项只构造可编辑文字",()=>{
  assert.equal(parseDesignCard({...cardInput,v:2}),null);
  assert.equal(parseDesignCard({...cardInput,options:[{id:ID("d"),label:"a".repeat(111)},{id:ID("e"),label:"正常"}]}),null);
  const card=parseDesignCard(cardInput);
  const initial=[];
  assert.strictEqual(addDesignCard(initial,card,ID("f"),ID("a")),initial);
  assert.strictEqual(addDesignCard(initial,card,ID("b"),ID("f")),initial);
  const cards=addDesignCard(initial,card,ID("b"),ID("a"));
  assert.strictEqual(addDesignCard(cards,{...card,revision:1},ID("b"),ID("a")),cards);
  assert.equal(selectAnswer(card,card.options[0]).text,"选一个口径：数记录");
});

test("聊天启动的卡片模块在大小写不敏感的文件系统上仍只有一个候选", () => {
  const dir = new URL("../src/chat/", import.meta.url);
  const sources = readdirSync(dir);
  const extensionOrder = [".mjs", ".js", ".mts", ".ts", ".jsx", ".tsx", ".json"];
  function resolvedExport(source, symbol, extension) {
    const code = readFileSync(new URL(source, dir), "utf8");
    const imports = code.matchAll(/^import\s+\{([^}]+)\}\s+from\s+"\.\/([^"/]+)";$/gm);
    const stem = [...imports].find(([, names]) => names.split(",").some(name => name.trim() === symbol))?.[2];
    assert.ok(stem, source + " must import " + symbol);
    const caseFolded = extensionOrder.flatMap(ext =>
      sources.filter(name => name.toLowerCase() === (stem + ext).toLowerCase()));
    assert.deepEqual(caseFolded, [stem + extension], source + ": " + stem + " must resolve without a case or extension ambiguity");
    const resolved = readFileSync(new URL(caseFolded[0], dir), "utf8");
    assert.ok(resolved.includes("export function " + symbol + "("));
    return caseFolded[0];
  }
  const host = resolvedExport("ChatPanel.tsx", "DesignCardHost", ".tsx");
  resolvedExport(host, "selectAnswer", ".ts");
});
