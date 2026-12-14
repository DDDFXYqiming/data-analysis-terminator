/**
 * 托管 web/dist 的生产静态服务器。
 *
 * 为什么不用 `vite preview`：它自己的文档写明「只用于本地预览，不是生产服务器」，
 * 端口、缓存、chunk 分发都偏开发。这边要的是你在生产构建上体验，
 * 所以这里只做生产该做的事：
 *   1. /assets/* 带内容 hash → 强缓存一年；index.html 不缓存
 *   2. /api 反代到 FastAPI 薄壳（127.0.0.1:8010）
 *
 * 传输层不预压缩：本机 localhost 走的是回环，gzip 省的带宽在这里是 0。
 * 若存在 assets 旁边的 .gz/.br（例如以后接了 compression 插件），会自动优先使用。
 *
 * 跑法：node scripts/serve_dist.mjs [--port 5180] [--api http://127.0.0.1:8010]
 */

import { createServer } from "node:http";
import { createReadStream, existsSync, statSync } from "node:fs";
import { extname, join, normalize, resolve } from "node:path";
import { request as httpRequest } from "node:http";

const argv = process.argv.slice(2);
const argOf = (name, fallback) => {
  const i = argv.indexOf(`--${name}`);
  return i >= 0 && argv[i + 1] ? argv[i + 1] : fallback;
};

const PORT = Number(argOf("port", "5180"));
const API_ORIGIN = new URL(argOf("api", "http://127.0.0.1:8010"));
const DIST = argOf("dist", resolve(import.meta.dirname, "..", "web", "dist"));

if (!existsSync(join(DIST, "index.html"))) {
  console.error(`[serve_dist] 找不到产物：${join(DIST, "index.html")}\n  先跑 cd web && pnpm build`);
  process.exit(1);
}

const MIME = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".mjs": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".woff2": "font/woff2",
  ".woff": "font/woff",
  ".ttf": "font/ttf",
  ".ico": "image/x-icon",
};

function pickEncoding(req, file) {
  const accept = String(req.headers["accept-encoding"] || "");
  if (existsSync(`${file}.br`) && accept.includes("br")) return { file: `${file}.br`, encoding: "br" };
  if (existsSync(`${file}.gz`) && accept.includes("gzip")) return { file: `${file}.gz`, encoding: "gzip" };
  return { file, encoding: null };
}

const server = createServer((req, res) => {
  const url = new URL(req.url, `http://${req.headers.host}`);

  // ---- /api 反代到 FastAPI ----
  if (url.pathname.startsWith("/api/")) {
    const upstream = httpRequest(
      {
        hostname: API_ORIGIN.hostname,
        port: API_ORIGIN.port || 80,
        path: url.pathname + url.search,
        method: req.method,
        headers: { ...req.headers, host: API_ORIGIN.host },
      },
      (up) => {
        res.writeHead(up.statusCode || 502, up.headers);
        up.pipe(res);
      },
    );
    upstream.on("error", (err) => {
      res.writeHead(502, { "content-type": "application/json; charset=utf-8" });
      res.end(JSON.stringify({ error: "upstream unavailable", detail: String(err.message) }));
    });
    req.pipe(upstream);
    return;
  }

  // ---- 静态文件 ----
  const safe = normalize(url.pathname).replace(/^(\.\.[/\\])+/, "");
  let file = join(DIST, safe);
  let isFile = false;
  try {
    isFile = existsSync(file) && statSync(file).isFile();
  } catch {
    isFile = false;
  }

  if (url.pathname === "/" || !isFile) {
    // SPA 单页：非资源路径一律回 index.html
    if (url.pathname.includes(".")) {
      res.writeHead(404, { "content-type": "text/plain; charset=utf-8" });
      res.end("Not Found");
      return;
    }
    file = join(DIST, "index.html");
    isFile = true;
  }

  const { file: served, encoding } = pickEncoding(req, file);
  const ext = extname(file);
  const isHashedAsset = url.pathname.startsWith("/assets/");
  const headers = {
    "content-type": MIME[ext] || "application/octet-stream",
    // 带内容 hash 的产物可以长缓存；入口文件必须每次回源
    "cache-control": isHashedAsset ? "public, max-age=31536000, immutable" : "no-cache",
    vary: "accept-encoding",
  };
  if (encoding) headers["content-encoding"] = encoding;

  res.writeHead(200, headers);
  const stream = createReadStream(served);
  stream.on("error", () => res.destroy());
  stream.pipe(res);
});

server.listen(PORT, "127.0.0.1", () => {
  const distFiles = existsSync(DIST) ? "ok" : "MISSING";
  console.log(`[serve_dist] dist=${distFiles}  http://127.0.0.1:${PORT}  /api -> ${API_ORIGIN.origin}`);
});
