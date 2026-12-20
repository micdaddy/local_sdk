"""Zero-dependency library ingestion, semantic search, and HTML browser reader."""

from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import sys
import textwrap
import threading
import urllib.request
from html.parser import HTMLParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable, List, Optional
from urllib.parse import parse_qs, quote, unquote, urlparse

from local_sdk.client import Client
from local_sdk.index import LocalIndex
from local_sdk.ports import get_port, pick_port, register_port

EMBED_MODEL = "nomic-embed-text-v1.5.Q8_0"


class _HTMLText(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.skip, self.out = False, []

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in ("script", "style", "nav", "header", "footer"):
            self.skip = True
        elif tag in ("p", "h1", "h2", "h3", "h4", "br", "div", "li"):
            self.out.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("script", "style", "nav", "header", "footer"):
            self.skip = False

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.out.append(data)


def _extract_pdf_fallback(pdf_path: Path) -> str:
    if shutil.which("pdftotext"):
        r = subprocess.run(
            ["pdftotext", str(pdf_path), "-"], capture_output=True, text=True, errors="replace"
        )
        if r.returncode == 0 and len(r.stdout.strip()) > 200:
            return r.stdout
    if os.name == "nt":
        import winreg

        for exe in ("brave.exe", "chrome.exe", "firefox.exe"):
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                try:
                    with winreg.OpenKey(
                        hive, rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{exe}"
                    ) as k:
                        val, _ = winreg.QueryValueEx(k, "")
                        if val and Path(val).is_file():
                            return [val]
                except OSError:
                    pass
        ps = (
            "Add-Type -AssemblyName System.Runtime.WindowsRuntime;"
            "$e=[System.WindowsRuntimeSystemExtensions].GetMethods();"
            "$ao=($e|?{$_.Name-eq'AsTask'-and$_.GetParameters()[0].ParameterType.Name-eq'IAsyncOperation`1'})[0];"
            "$aa=($e|?{$_.Name-eq'AsTask'-and$_.GetParameters()[0].ParameterType.Name-eq'IAsyncAction'})[0];"
            "function Aw($o,$t){$ao.MakeGenericMethod($t).Invoke($null,@($o)).GetAwaiter().GetResult()};"  # noqa: E501
            "$null=[Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime];"
            "$null=[Windows.Data.Pdf.PdfDocument,Windows.Data.Pdf,ContentType=WindowsRuntime];"
            "$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime];"
            "$null=[Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime];"
            f"$f=Aw([Windows.Storage.StorageFile]::GetFileFromPathAsync('{pdf_path}'))([Windows.Storage.StorageFile]);"
            "$d=Aw([Windows.Data.Pdf.PdfDocument]::LoadFromFileAsync($f))([Windows.Data.Pdf.PdfDocument]);"
            "$o=[Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages();$sb=[Text.StringBuilder]::new();"
            "for($i=0;$i-lt$d.PageCount;$i++){$s=[Windows.Storage.Streams.InMemoryRandomAccessStream]::new();"
            "$p=$d.GetPage($i);$op=[Windows.Data.Pdf.PdfPageRenderOptions]::new();$op.DestinationWidth=1600;"
            "$null=$aa.Invoke($null,@($p.RenderToStreamAsync($s,$op))).GetAwaiter().GetResult();$s.Seek(0);"
            "$dc=Aw([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($s))([Windows.Graphics.Imaging.BitmapDecoder]);"
            "$bm=Aw($dc.GetSoftwareBitmapAsync())([Windows.Graphics.Imaging.SoftwareBitmap]);"
            "$rs=Aw($o.RecognizeAsync($bm))([Windows.Media.Ocr.OcrResult]);"
            '[void]$sb.AppendLine("`n## Page $($i+1)`n"+$rs.Text);$p.Dispose();$s.Dispose()};$sb.ToString()'  # noqa: E501
        )
        r = subprocess.run(
            ["powershell.exe", "-NoProfile", "-Command", ps],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if r.returncode == 0 and len(r.stdout.strip()) > 200:
            return r.stdout
    return ""


_SERVER: Optional[ThreadingHTTPServer] = None


def _find_browser() -> Optional[List[str]]:
    for name in ("brave", "brave-browser", "google-chrome", "chrome", "chromium", "firefox"):
        hit = shutil.which(name)
        if hit:
            return [hit]
    if os.name == "nt":
        roots = [
            os.environ.get("PROGRAMFILES", ""),
            os.environ.get("PROGRAMFILES(X86)", ""),
            os.environ.get("LOCALAPPDATA", ""),
        ]
        rels = [
            r"BraveSoftware\Brave-Browser\Applicationrave.exe",
            r"Google\Chrome\Application\chrome.exe",
            r"Mozilla Firefoxirefox.exe",
        ]
        for r in roots:
            for rel in rels:
                cand = Path(r) / rel
                if r and cand.is_file():
                    return [str(cand)]
    elif sys.platform == "darwin":
        for app in ("Brave Browser", "Google Chrome", "Firefox"):
            if Path(f"/Applications/{app}.app").exists():
                return ["open", "-a", app]
    return None


def _render_html(lib_dir: Path, doc: str = "", query: str = "") -> str:
    docs = sorted(p.name for p in lib_dir.glob("*.md"))
    active = doc if doc in docs else (docs[0] if docs else "")
    nav = "".join(
        f"<a href='/?doc={quote(d)}' class='{'on' if d == active else ''}'>{html.escape(d)}</a>"
        for d in docs
    )
    body = "<p>No Markdown documents in data/library yet.</p>"
    if active:
        lines = (lib_dir / active).read_text(encoding="utf-8", errors="replace").splitlines()
        if query:
            q = query.lower()
            lines = [ln for ln in lines if q in ln.lower() or ln.startswith("#")]
        rendered = []
        for ln in lines[:1200]:
            esc = html.escape(ln)
            if ln.startswith("## "):
                rendered.append(f"<h2>{esc[3:]}</h2>")
            elif ln.startswith("# "):
                rendered.append(f"<h1>{esc[2:]}</h1>")
            else:
                rendered.append(f"<p>{esc}</p>" if esc.strip() else "")
        body = "\n".join(rendered)
    return (
        "<!doctype html><html><head><meta charset='utf-8'><title>local_sdk Library</title>"
        "<style>body{font-family:system-ui,sans-serif;background:#111318;color:#e6e8ee;margin:0;display:flex;min-height:100vh}"
        "aside{width:280px;background:#181b22;padding:16px;border-right:1px solid #2a2f3a}"  # noqa: E501
        "aside a{display:block;color:#9fb0cc;text-decoration:none;padding:6px 8px;border-radius:6px;word-break:break-all;margin-bottom:4px}"  # noqa: E501
        "aside a.on,aside a:hover{background:#262c38;color:#fff}main{flex:1;max-width:860px;padding:28px 40px;line-height:1.65}"  # noqa: E501
        "h1,h2{color:#7dd3fc;border-bottom:1px solid #262c38;padding-bottom:4px}input{width:100%;padding:8px;margin-bottom:12px;"  # noqa: E501
        "background:#0f1116;color:#fff;border:1px solid #303746;border-radius:6px}</style></head><body>"  # noqa: E501
        f"<aside><h3>Library</h3><form method='get'><input type='hidden' name='doc' value='{html.escape(active)}'>"  # noqa: E501  # noqa: E501
        f"<input name='q' value='{html.escape(query)}' placeholder='Filter text...'></form>{nav}</aside>"  # noqa: E501
        f"<main>{body}</main></body></html>"
    )


def build_library_tools(ws: Path) -> List[Callable[..., str]]:
    lib_dir, idx_path = ws / "data" / "library", ws / "data" / "library_index.json"

    def ingest_reference(source: str, title: str = "") -> str:  # noqa: E501  # noqa: E501
        """Fetch HTML URL (with local PDF fallback), save wrapped .md, and update library_index.json."""  # noqa: E501
        lib_dir.mkdir(parents=True, exist_ok=True)
        txt, slug = (
            "",
            re.sub(r"[^a-zA-Z0-9_-]+", "-", title or Path(urlparse(source).path).stem).strip("-")
            or "doc",
        )
        if source.startswith(("http://", "https://")):
            try:
                req = urllib.request.Request(source, headers={"User-Agent": "Mozilla/5.0"})
                raw = (
                    urllib.request.urlopen(req, timeout=20).read().decode("utf-8", errors="replace")
                )
                parser = _HTMLText()
                parser.feed(raw)
                txt = re.sub(r"\n{3,}", "\n\n", "".join(parser.out)).strip()
            except Exception:
                txt = ""
        if len(txt) < 200:
            cand = Path(source) if Path(source).is_file() else (lib_dir / f"{slug}.pdf")
            if cand.is_file() and cand.suffix.lower() == ".pdf":
                txt = _extract_pdf_fallback(cand)
            elif cand.is_file():
                txt = cand.read_text(encoding="utf-8", errors="replace")
        if len(txt.strip()) < 50:
            return f"error: could not extract readable text from {source}"
        wrapped = "\n".join(
            textwrap.fill(ln, 100) if len(ln) > 100 else ln for ln in txt.splitlines()
        )
        out_md = lib_dir / f"{slug}.md"
        out_md.write_text(f"# {title or slug}\nSource: {source}\n\n{wrapped}", encoding="utf-8")
        idx = (
            LocalIndex.load(idx_path, client=Client(), model=EMBED_MODEL)
            if idx_path.is_file()
            else LocalIndex(client=Client(), model=EMBED_MODEL)
        )
        added = idx.index_directory(lib_dir, extensions=(".md", ".txt"), chunk_lines=45, overlap=8)
        idx.save(idx_path)
        return f"Saved {out_md.name} and indexed {added} new chunks ({len(idx.chunks)} total)."

    def search_library(query: str, top_k: int = 5) -> str:
        """Search indexed reference books/documents in data/library."""
        if idx_path.is_file():
            try:
                idx = LocalIndex.load(idx_path, client=Client(), model=EMBED_MODEL)
                hits = idx.search(query, top_k=top_k)
                return (
                    "\n\n".join(f"[{h.score:.3f}] {h.chunk.id}\n{h.chunk.text}" for h in hits)
                    or "No matches."
                )
            except Exception:
                pass
        q = query.lower()
        matches = [
            f"{f.name}:{i + 1}: {ln}"
            for f in sorted(lib_dir.glob("*.md"))
            for i, ln in enumerate(f.read_text(encoding="utf-8", errors="replace").splitlines())
            if q in ln.lower()
        ]
        return "\n".join(matches[: max(1, top_k * 3)]) or "No matches."

    def open_library_reader(doc_name: str = "", query: str = "") -> str:
        """Spin up the local HTML library reader on a dynamic port and open it in Brave/Chrome."""
        global _SERVER
        lib_dir.mkdir(parents=True, exist_ok=True)
        if _SERVER is None:

            class Handler(BaseHTTPRequestHandler):
                def do_GET(self) -> None:
                    qs = parse_qs(urlparse(self.path).query)
                    page = _render_html(
                        lib_dir, unquote(qs.get("doc", [""])[0]), unquote(qs.get("q", [""])[0])
                    ).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.send_header("Content-Length", str(len(page)))
                    self.end_headers()
                    self.wfile.write(page)

                def log_message(self, *args: object) -> None:
                    pass

            port = pick_port(8096, env_var="LOCAL_SDK_LIBRARY_PORT")
            _SERVER = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            register_port("library", port)
            threading.Thread(target=_SERVER.serve_forever, daemon=True).start()
        port = get_port("library", 8096)
        url = f"http://127.0.0.1:{port}/?doc={quote(doc_name)}&q={quote(query)}"
        browser = _find_browser()
        if not browser:
            return (
                f"Library reader serving at {url} (no Brave/Chrome/Firefox binary found on PATH)."
            )
        subprocess.Popen(browser + [url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return f"Opened {url} in {Path(browser[-1]).name}"

    return [ingest_reference, search_library, open_library_reader]
