import { createHash, createHmac, timingSafeEqual } from "node:crypto";

export class CatalogQueryError extends Error {}

const FIELDS = ["id", "name", "label", "title", "alias", "aliases", "module"];

function normalizeQuery(value) {
  if (value == null) return "";
  if (typeof value !== "string") throw new CatalogQueryError("query 必须是文本");
  const query = value.normalize("NFKC").trim().replace(/\s+/g, " ").toLowerCase();
  if (query.length > 120) throw new CatalogQueryError("query 最多 120 个字符");
  return query;
}

function entryText(item) {
  const values = [];
  for (const field of FIELDS) {
    const value = item?.[field];
    if (typeof value === "string") values.push(value);
    if (Array.isArray(value)) values.push(...value.filter(part => typeof part === "string"));
  }
  return values.map(value => value.normalize("NFKC").toLowerCase());
}

function rankEntry(item, query) {
  if (!query) return 0;
  const values = entryText(item);
  const id = typeof item?.id === "string" ? item.id.toLowerCase() : "";
  if (id === query || values.includes(query)) return 0;
  if (values.some(value => value.startsWith(query))) return 1;
  if (id.includes(query)) return 2;
  return values.some(value => value.includes(query)) ? 3 : null;
}

function fingerprint(items) {
  return createHash("sha256").update(JSON.stringify(items)).digest("hex").slice(0, 16);
}

function sign(payload, secret) {
  return createHmac("sha256", secret).update(payload).digest("base64url");
}

function readCursor(cursor, secret, expected) {
  if (typeof cursor !== "string" || !cursor || cursor.length > 1024) throw new CatalogQueryError("cursor 无效");
  const [payload, signature, extra] = cursor.split(".");
  if (!payload || !signature || extra !== undefined) throw new CatalogQueryError("cursor 无效");
  const wanted = Buffer.from(sign(payload, secret));
  const actual = Buffer.from(signature);
  if (wanted.length !== actual.length || !timingSafeEqual(wanted, actual)) throw new CatalogQueryError("cursor 无效");
  let value;
  try {
    value = JSON.parse(Buffer.from(payload, "base64url").toString("utf8"));
  } catch {
    throw new CatalogQueryError("cursor 无效");
  }
  if (!Number.isSafeInteger(value?.o) || value.o < 0) throw new CatalogQueryError("cursor 无效");
  for (const key of ["k", "q", "b", "l"]) {
    if (value[key] !== expected[key]) {
      throw new CatalogQueryError("查询范围、条件或数据版本已变化，请从第一页重新查询");
    }
  }
  return value.o;
}

export function catalogPage({ items, kind, query = "", cursor = "", limit = 20, secret, binding = {} }) {
  if (!Array.isArray(items)) throw new CatalogQueryError("目录数据不可用");
  if (!secret) throw new Error("目录游标签名密钥缺失");
  const normalized = normalizeQuery(query);
  const size = Number.isInteger(limit) ? limit : 20;
  if (size < 1 || size > 50) throw new CatalogQueryError("limit 必须是 1 到 50 的整数");
  const scope = {
    k: kind,
    q: normalized,
    b: fingerprint({ binding, items }),
    l: size,
  };
  let offset = 0;
  if (cursor) offset = readCursor(cursor, secret, scope);
  const ranked = items.map((item, index) => ({ item, index, score: rankEntry(item, normalized) }))
    .filter(entry => entry.score !== null)
    .sort((left, right) => left.score - right.score || left.index - right.index);
  if (offset > ranked.length) throw new CatalogQueryError("cursor 已超出当前查询结果，请重新查询");
  const selected = ranked.slice(offset, offset + size);
  const end = offset + selected.length;
  const hasMore = end < ranked.length;
  const nextCursor = hasMore ? (() => {
    const payload = Buffer.from(JSON.stringify({ ...scope, o: end })).toString("base64url");
    return payload + "." + sign(payload, secret);
  })() : null;
  return {
    items: selected.map(entry => entry.item),
    total: items.length,
    matched: ranked.length,
    offset,
    end,
    hasMore,
    nextCursor,
    query: normalized,
  };
}
