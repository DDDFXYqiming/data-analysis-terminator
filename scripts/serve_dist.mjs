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

  const safe = normalize(url.pathname).replace(/^(\.\.[/\\])+/, "");
  let file = join(DIST, safe);
  let isFile = false;
  try {
    isFile = existsSync(file) && statSync(file).isFile();
  } catch {
    isFile = false;
  }

  if (url.pathname === "/" || !isFile) {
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
