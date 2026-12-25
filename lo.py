#!/usr/bin/env python3
"""
Pixeldrain ZIP Explorer (Zero-dependency Python 3 server)
Duyệt thư mục và tải riêng từng file trong tệp .zip / ZIP64 (>4GB) trên Pixeldrain
mà không cần tải toàn bộ file nén và không bị chặn hotlink_detected từ Cloudflare Workers.

Cách chạy:
  python3 pixeldrain_zip_explorer.py
Mở trình duyệt:
  http://localhost:8000
"""

import io
import json
import os
import re
import struct
import urllib.error
import urllib.parse
import urllib.request
import zipfile
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
CHUNK_SIZE = 256 * 1024  # 256 KB
PD_API_KEY = os.environ.get("PIXELDRAIN_API_KEY", "").strip()


def pd_headers(extra=None):
    headers = {"User-Agent": UA}
    if PD_API_KEY:
        import base64
        token = base64.b64encode(f":{PD_API_KEY}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {token}"
    if extra:
        headers.update(extra)
    return headers


def extract_pixeldrain_id(raw: str) -> str:
    s = (raw or "").strip()
    m = re.search(r"(?:pixeldrain\.com|pixeldra\.in)/(?:u|api/file)/([A-Za-z0-9]+)", s, re.I)
    if m:
        return m.group(1)
    if re.fullmatch(r"[A-Za-z0-9]{4,20}", s):
        return s
    return ""


class HTTPRangeFile(io.IOBase):
    """Đọc file từ xa qua HTTP Range (hỗ trợ cả ZIP thường & ZIP64)."""

    def __init__(self, url: str, size: int):
        self.url = url
        self.size = size
        self.pos = 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, offset, whence=io.SEEK_SET):
        if whence == io.SEEK_SET:
            self.pos = offset
        elif whence == io.SEEK_CUR:
            self.pos += offset
        elif whence == io.SEEK_END:
            self.pos = self.size + offset
        return self.pos

    def tell(self):
        return self.pos

    def read(self, n=-1):
        if self.pos >= self.size:
            return b""
        end = self.size - 1 if (n is None or n < 0) else min(self.pos + n - 1, self.size - 1)
        req = urllib.request.Request(
            self.url,
            headers=pd_headers({"Range": f"bytes={self.pos}-{end}"}),
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = resp.read()
        self.pos += len(data)
        return data


HTML_PAGE = r"""<!doctype html>
<html lang="vi">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>Pixeldrain ZIP Explorer</title>
  <style>
    :root {
      --text: #0f172a;
      --muted: #64748b;
      --primary: #2563eb;
      --primary-2: #0ea5e9;
      --glass-bg: rgba(255, 255, 255, 0.72);
      --glass-inner: rgba(255, 255, 255, 0.58);
      --glass-border: rgba(255, 255, 255, 0.88);
      --line: rgba(148, 163, 184, 0.25);
      --danger: #dc2626;
      --danger-bg: rgba(254, 226, 226, 0.75);
    }

    * { box-sizing: border-box; }

    body {
      margin: 0;
      min-height: 100vh;
      font-family: Inter, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      color: var(--text);
      padding: 28px 16px 64px;
      background:
        radial-gradient(circle at 12% 18%, rgba(56, 189, 248, 0.38), transparent 42%),
        radial-gradient(circle at 88% 15%, rgba(167, 139, 250, 0.30), transparent 45%),
        radial-gradient(circle at 50% 92%, rgba(96, 165, 250, 0.28), transparent 48%),
        linear-gradient(135deg, #eef6ff 0%, #f8fafc 48%, #f1f5ff 100%);
      background-attachment: fixed;
    }

    .container { max-width: 880px; margin: 0 auto; }

    .glass-card {
      background: var(--glass-bg);
      backdrop-filter: blur(22px) saturate(165%);
      -webkit-backdrop-filter: blur(22px) saturate(165%);
      border: 1px solid var(--glass-border);
      border-radius: 26px;
      padding: 26px;
      box-shadow:
        0 20px 50px -18px rgba(15, 23, 42, 0.14),
        0 4px 14px -2px rgba(37, 99, 235, 0.06),
        inset 0 1px 0 rgba(255, 255, 255, 0.95);
    }

    .header { display: flex; align-items: center; gap: 14px; margin-bottom: 18px; }

    .logo {
      width: 46px; height: 46px; border-radius: 14px;
      display: grid; place-items: center; font-size: 22px;
      background: linear-gradient(135deg, var(--primary), var(--primary-2));
      color: #fff;
      box-shadow: 0 10px 22px -8px rgba(37, 99, 235, 0.55);
      flex-shrink: 0;
    }

    h1 { font-size: 22px; font-weight: 700; letter-spacing: -0.02em; margin: 0; }
    .sub { margin: 3px 0 0; font-size: 13.5px; color: var(--muted); }

    .search-bar {
      display: flex; gap: 10px; flex-wrap: wrap;
      background: var(--glass-inner);
      border: 1px solid rgba(255, 255, 255, 0.95);
      border-radius: 16px; padding: 8px;
      box-shadow: inset 0 2px 6px rgba(15, 23, 42, 0.04);
    }

    input[type="text"] {
      flex: 1; min-width: 220px; border: none; background: transparent;
      color: var(--text); padding: 10px 12px; font-size: 14.5px; outline: none;
    }
    input[type="text"]::placeholder { color: #94a3b8; }

    .btn-primary {
      border: none; border-radius: 12px; padding: 11px 20px;
      background: linear-gradient(135deg, var(--primary), var(--primary-2));
      color: #fff; font-weight: 600; font-size: 14px; cursor: pointer;
      box-shadow: 0 8px 18px -8px rgba(37, 99, 235, 0.65);
      transition: transform 0.14s ease, box-shadow 0.14s ease, opacity 0.14s ease;
    }
    .btn-primary:hover { transform: translateY(-1px); box-shadow: 0 12px 24px -10px rgba(37, 99, 235, 0.72); }
    .btn-primary:active { transform: translateY(0); }
    .btn-primary:disabled { opacity: 0.6; cursor: not-allowed; transform: none; }

    .status {
      margin-top: 14px; padding: 12px 14px; border-radius: 14px;
      background: var(--danger-bg); border: 1px solid rgba(248, 113, 113, 0.45);
      color: var(--danger); font-size: 13.5px; line-height: 1.45; word-break: break-word;
    }

    .results { margin-top: 20px; padding-top: 18px; border-top: 1px solid var(--line); }

    .meta-row {
      display: flex; align-items: center; justify-content: space-between;
      flex-wrap: wrap; gap: 10px; margin-bottom: 14px;
    }
    .zip-title { font-weight: 650; font-size: 15px; word-break: break-all; }
    .pills { display: flex; gap: 8px; flex-wrap: wrap; }
    .pill {
      padding: 5px 11px; border-radius: 999px; font-size: 12.5px; font-weight: 600;
      color: #1e3a8a; background: rgba(219, 234, 254, 0.72);
      border: 1px solid rgba(191, 219, 254, 0.85);
    }

    .filter-wrap {
      margin-bottom: 12px; background: rgba(255, 255, 255, 0.62);
      border: 1px solid rgba(255, 255, 255, 0.9); border-radius: 12px;
      padding: 2px 6px; display: flex; align-items: center;
    }
    .filter-wrap span { padding-left: 8px; color: #64748b; font-size: 14px; }

    .tree-box {
      background: rgba(255, 255, 255, 0.52);
      border: 1px solid rgba(255, 255, 255, 0.85);
      border-radius: 18px; padding: 10px;
    }

    .folder-head {
      display: flex; align-items: center; justify-content: space-between;
      padding: 10px 12px; border-radius: 12px; cursor: pointer;
      user-select: none; transition: background 0.14s ease;
    }
    .folder-head:hover { background: rgba(255, 255, 255, 0.75); }
    .folder-name { display: flex; align-items: center; gap: 9px; font-weight: 600; font-size: 14.5px; }
    .folder-meta { font-size: 12px; color: var(--muted); font-weight: 500; }

    .children {
      margin-left: 16px; padding-left: 10px;
      border-left: 1.5px solid rgba(148, 163, 184, 0.35);
    }

    .file-row {
      display: flex; align-items: center; justify-content: space-between;
      gap: 12px; padding: 10px 12px; border-radius: 12px; transition: background 0.14s ease;
    }
    .file-row:hover { background: rgba(255, 255, 255, 0.78); }
    .file-info { min-width: 0; }
    .file-name { font-size: 14px; font-weight: 500; word-break: break-all; }
    .file-size { font-size: 12px; color: var(--muted); margin-top: 2px; }

    .dl-btn {
      padding: 7px 14px; border-radius: 10px;
      border: 1px solid rgba(37, 99, 235, 0.18);
      background: rgba(239, 246, 255, 0.92); color: var(--primary);
      font-size: 13px; font-weight: 600; text-decoration: none;
      white-space: nowrap; transition: all 0.14s ease;
    }
    .dl-btn:hover {
      background: var(--primary); color: #fff; border-color: var(--primary);
      box-shadow: 0 6px 14px -6px rgba(37, 99, 235, 0.6);
    }

    .hidden { display: none; }
    .footer { text-align: center; margin-top: 16px; font-size: 12px; color: #64748b; }

    @media (max-width: 560px) {
      .glass-card { padding: 18px; border-radius: 20px; }
      .btn-primary { width: 100%; }
      .file-row { align-items: flex-start; flex-direction: column; gap: 8px; }
      .dl-btn { align-self: flex-end; }
    }
  </style>
</head>
<body>
  <div class="container">
    <div class="glass-card">
      <div class="header">
        <div class="logo">📦</div>
        <div>
          <h1>Pixeldrain ZIP Explorer</h1>
          <p class="sub">Dán link hoặc ID Pixeldrain để xem thư mục và tải riêng từng file nén</p>
        </div>
      </div>

      <div class="search-bar">
        <input id="input" type="text" placeholder="Ví dụ: https://pixeldrain.com/u/vfzPcU9z hoặc vfzPcU9z" />
        <button id="scanBtn" class="btn-primary">Quét file</button>
      </div>

      <div id="status" class="status hidden"></div>

      <div id="resultBox" class="results hidden">
        <div class="meta-row">
          <div class="zip-title" id="zipName"></div>
          <div class="pills">
            <span class="pill" id="zipSize"></span>
            <span class="pill" id="zipCount"></span>
          </div>
        </div>

        <div class="filter-wrap">
          <span>🔍</span>
          <input id="search" type="text" placeholder="Lọc nhanh tên file (vd: boot.img, dtbo)..." />
        </div>

        <div id="tree" class="tree-box"></div>
      </div>
    </div>

    <div class="footer">Hỗ trợ ZIP &amp; ZIP64 (&gt; 4 GB) • Tải luồng trực tiếp qua HTTP Range</div>
  </div>

  <script>
    const $ = (id) => document.getElementById(id);
    let currentData = null;

    function fmtBytes(b) {
      if (!b) return "0 B";
      const u = ["B", "KB", "MB", "GB", "TB"];
      const i = Math.floor(Math.log(b) / Math.log(1024));
      return (b / Math.pow(1024, i)).toFixed(i === 0 ? 0 : 2) + " " + u[i];
    }

    function buildTree(files) {
      const root = { folders: {}, files: [] };
      for (const f of files) {
        const parts = f.path.split("/");
        const fname = parts.pop();
        let node = root;
        for (const p of parts) {
          if (!node.folders[p]) node.folders[p] = { folders: {}, files: [] };
          node = node.folders[p];
        }
        node.files.push({ ...f, name: fname });
      }
      return root;
    }

    function countFiles(node) {
      let c = node.files.length;
      for (const k of Object.keys(node.folders)) c += countFiles(node.folders[k]);
      return c;
    }

    function sumSize(node) {
      let s = node.files.reduce((a, f) => a + f.usize, 0);
      for (const k of Object.keys(node.folders)) s += sumSize(node.folders[k]);
      return s;
    }

    function renderNode(node, id, container, expandAll) {
      const folderNames = Object.keys(node.folders).sort();
      for (const fname of folderNames) {
        const sub = node.folders[fname];
        const wrap = document.createElement("div");

        const head = document.createElement("div");
        head.className = "folder-head";
        head.innerHTML =
          '<span class="folder-name"><span class="ico">' + (expandAll ? "📂" : "📁") + '</span><span class="lbl"></span></span>' +
          '<span class="folder-meta"></span>';
        head.querySelector(".lbl").textContent = fname;
        head.querySelector(".folder-meta").textContent =
          countFiles(sub) + " file • " + fmtBytes(sumSize(sub));

        const children = document.createElement("div");
        children.className = expandAll ? "children" : "children hidden";

        head.onclick = () => {
          const isHidden = children.classList.toggle("hidden");
          head.querySelector(".ico").textContent = isHidden ? "📁" : "📂";
        };

        renderNode(sub, id, children, expandAll);
        wrap.appendChild(head);
        wrap.appendChild(children);
        container.appendChild(wrap);
      }

      const sortedFiles = [...node.files].sort((a, b) => a.name.localeCompare(b.name));
      for (const f of sortedFiles) {
        const row = document.createElement("div");
        row.className = "file-row";

        const info = document.createElement("div");
        info.className = "file-info";
        const nm = document.createElement("div");
        nm.className = "file-name";
        nm.textContent = "📄 " + f.name;
        const sz = document.createElement("div");
        sz.className = "file-size";
        sz.textContent = fmtBytes(f.usize) + " • tải ~" + fmtBytes(f.csize);
        info.appendChild(nm);
        info.appendChild(sz);

        const a = document.createElement("a");
        a.className = "dl-btn";
        const q = new URLSearchParams({
          id,
          offset: f.offset,
          csize: f.csize,
          usize: f.usize,
          method: f.method,
          name: f.name,
        });
        a.href = "/api/download?" + q.toString();
        a.textContent = "⬇ Tải về";

        row.appendChild(info);
        row.appendChild(a);
        container.appendChild(row);
      }
    }

    function renderTree() {
      if (!currentData) return;
      const kw = $("search").value.trim().toLowerCase();
      const filtered = kw
        ? currentData.files.filter((f) => f.path.toLowerCase().includes(kw))
        : currentData.files;

      const treeEl = $("tree");
      treeEl.innerHTML = "";
      if (!filtered.length) {
        treeEl.innerHTML = '<div style="color:#64748b;padding:14px;font-size:14px;text-align:center">Không tìm thấy file phù hợp.</div>';
        return;
      }
      renderNode(buildTree(filtered), currentData.id, treeEl, Boolean(kw));
    }

    async function scan() {
      const val = $("input").value.trim();
      if (!val) return;
      $("scanBtn").disabled = true;
      $("scanBtn").textContent = "Đang quét...";
      $("status").classList.add("hidden");
      $("resultBox").classList.add("hidden");

      try {
        const res = await fetch("/api/list?id=" + encodeURIComponent(val));
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || "Không thể đọc file.");
        currentData = data;
        $("zipName").textContent = data.name;
        $("zipSize").textContent = fmtBytes(data.size);
        $("zipCount").textContent = data.count + " file";
        $("search").value = "";
        renderTree();
        $("resultBox").classList.remove("hidden");
      } catch (e) {
        $("status").textContent = e.message;
        $("status").classList.remove("hidden");
      } finally {
        $("scanBtn").disabled = false;
        $("scanBtn").textContent = "Quét file";
      }
    }

    $("scanBtn").onclick = scan;
    $("input").addEventListener("keydown", (e) => { if (e.key === "Enter") scan(); });
    $("search").addEventListener("input", renderTree);

    const initId = new URLSearchParams(location.search).get("id");
    if (initId) {
      $("input").value = initId;
      scan();
    }
  </script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[{self.address_string()}] {fmt % args}")

    def send_json(self, code: int, payload: dict):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)

        # 1. API liệt kê file trong ZIP / ZIP64
        if parsed.path == "/api/list":
            raw = qs.get("id", [""])[0]
            file_id = extract_pixeldrain_id(raw)
            if not file_id:
                return self.send_json(400, {"error": "Link hoặc ID Pixeldrain không hợp lệ."})

            try:
                info_req = urllib.request.Request(
                    f"https://pixeldrain.com/api/file/{file_id}/info",
                    headers=pd_headers(),
                )
                with urllib.request.urlopen(info_req, timeout=20) as resp:
                    info = json.loads(resp.read().decode("utf-8"))

                name = info.get("name", "")
                total_size = int(info.get("size", 0))
                if not name.lower().endswith(".zip") and info.get("mime_type") != "application/zip":
                    return self.send_json(
                        400,
                        {"error": f'Tệp "{name}" không phải định dạng .zip nên không thể duyệt thư mục từ xa.'},
                    )

                file_url = f"https://pixeldrain.com/api/file/{file_id}"
                with zipfile.ZipFile(HTTPRangeFile(file_url, total_size), "r") as zf:
                    files = [
                        {
                            "path": i.filename,
                            "usize": i.file_size,
                            "csize": i.compress_size,
                            "method": i.compress_type,
                            "offset": i.header_offset,
                        }
                        for i in zf.infolist()
                        if not i.is_dir()
                    ]

                return self.send_json(
                    200,
                    {"id": file_id, "name": name, "size": total_size, "count": len(files), "files": files},
                )
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", errors="ignore")[:220]
                return self.send_json(e.code if e.code == 404 else 502, {"error": f"Pixeldrain HTTP {e.code}: {body}"})
            except Exception as e:
                return self.send_json(500, {"error": str(e)})

        # 2. API tải & giải nén trực tiếp từng file (stream)
        if parsed.path == "/api/download":
            try:
                file_id = extract_pixeldrain_id(qs.get("id", [""])[0])
                offset = int(qs.get("offset", ["0"])[0])
                csize = int(qs.get("csize", ["0"])[0])
                usize = int(qs.get("usize", ["0"])[0])
                method = int(qs.get("method", ["8"])[0])
                name = qs.get("name", ["file.bin"])[0]

                if not file_id:
                    return self.send_json(400, {"error": "Thiếu ID Pixeldrain."})
                if method not in (0, 8):
                    return self.send_json(415, {"error": f"Chưa hỗ trợ kiểu nén method={method}"})

                file_url = f"https://pixeldrain.com/api/file/{file_id}"
                hdr_req = urllib.request.Request(
                    file_url,
                    headers=pd_headers({"Range": f"bytes={offset}-{offset + 29}"}),
                )
                with urllib.request.urlopen(hdr_req, timeout=20) as resp:
                    hdr = resp.read()
                fnlen, exlen = struct.unpack("<HH", hdr[26:30])
                data_start = offset + 30 + fnlen + exlen
                data_end = data_start + csize - 1

                data_req = urllib.request.Request(
                    file_url,
                    headers=pd_headers({"Range": f"bytes={data_start}-{data_end}"}),
                )
                decompressor = zlib.decompressobj(-15) if method == 8 else None

                encoded_name = urllib.parse.quote(name)
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{encoded_name}")
                self.send_header("Content-Length", str(usize))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()

                with urllib.request.urlopen(data_req, timeout=120) as resp:
                    while True:
                        chunk = resp.read(CHUNK_SIZE)
                        if not chunk:
                            break
                        out = decompressor.decompress(chunk) if decompressor else chunk
                        if out:
                            self.wfile.write(out)
                    if decompressor:
                        tail = decompressor.flush()
                        if tail:
                            self.wfile.write(tail)
            except BrokenPipeError:
                pass
            except urllib.error.HTTPError as e:
                body = e.read().decode("utf-8", errors="ignore")[:220]
                return self.send_json(502, {"error": f"Pixeldrain HTTP {e.code}: {body}"})
            except Exception as e:
                return self.send_json(500, {"error": str(e)})
            return

        # 3. Giao diện web
        html_bytes = HTML_PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html_bytes)))
        self.end_headers()
        self.wfile.write(html_bytes)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8000"))
    print(f"Pixeldrain ZIP Explorer đang chạy tại http://localhost:{port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()