"""Lightweight zero-dependency local Web Viewer sharing the exact same WorkbenchKernel."""
from __future__ import annotations

import json
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .workbench import WorkbenchKernel


def build_viewer_html(file_path: str | Path, kernel: WorkbenchKernel | None = None) -> str:
    """Render a self-contained HTML workbench page for a CktIR design."""
    kern = kernel or WorkbenchKernel()
    val = kern.validate(file_path)
    ren = kern.render_svg(file_path)
    idx = kern.index(file_path)
    net = kern.netlist(file_path) if val["ok"] else {"netlist": "(Design has validation errors)"}
    status_badge = "PASS" if val["ok"] else "FAIL"
    badge_color = "#16a34a" if val["ok"] else "#dc2626"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <title>CktIR Workbench — {escape(val["root"])}</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; background: #f1f5f9; color: #0f172a; }}
    header {{ background: #0f172a; color: #f8fafc; padding: 14px 24px; display: flex; justify-content: space-between; align-items: center; }}
    .badge {{ background: {badge_color}; color: #fff; padding: 3px 10px; border-radius: 999px; font-size: 12px; font-weight: 700; }}
    main {{ max-width: 1180px; margin: 20px auto; padding: 0 20px; display: grid; gap: 18px; }}
    .card {{ background: #fff; border-radius: 10px; padding: 18px; box-shadow: 0 1px 4px rgba(15,23,42,0.08); }}
    pre {{ background: #0f172a; color: #e2e8f0; padding: 14px; border-radius: 8px; overflow-x: auto; font-size: 12px; }}
    .svg-wrap {{ overflow-x: auto; }}
  </style>
</head>
<body>
  <header>
    <div><strong>CktIR Workbench</strong> &middot; {escape(val["root"])}</div>
    <span class="badge">ERC {status_badge} | score {ren["metrics"]["layout_score"]}</span>
  </header>
  <main>
    <section class="card">
      <h3>Analog Schematic</h3>
      <div class="svg-wrap">{ren["svg"]}</div>
    </section>
    <section class="card">
      <h3>Topological Index</h3>
      <pre>{escape(idx["text"])}</pre>
    </section>
    <section class="card">
      <h3>SPICE Netlist</h3>
      <pre>{escape(net["netlist"])}</pre>
    </section>
  </main>
</body>
</html>
"""


def serve_web_viewer(file_path: str | Path, *, host: str = "127.0.0.1", port: int = 8765) -> None:
    """Start a local HTTP server serving the CktIR Workbench Viewer (Web == CLI == MCP)."""
    target = Path(file_path).resolve()
    kernel = WorkbenchKernel()

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/api/design":
                payload = json.dumps(kernel.validate(target), indent=2).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(payload)
                return
            if self.path == "/api/svg":
                svg_bytes = kernel.render_svg(target)["svg"].encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "image/svg+xml; charset=utf-8")
                self.end_headers()
                self.wfile.write(svg_bytes)
                return
            html_bytes = build_viewer_html(target, kernel).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(html_bytes)

        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = HTTPServer((host, port), _Handler)
    print(f"CktIR Workbench Viewer running at http://{host}:{port}/ (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
