"""Interactive zero-dependency local Web Workbench Viewer sharing WorkbenchKernel."""
from __future__ import annotations

import json
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .workbench import WorkbenchKernel


def build_viewer_html(file_path: str | Path, kernel: WorkbenchKernel | None = None) -> str:
    """Render an interactive self-contained HTML workbench page for a CktIR design."""
    kern = kernel or WorkbenchKernel()
    val = kern.validate(file_path)
    ren = kern.render_svg(file_path)
    idx = kern.index(file_path)
    net = kern.netlist(file_path) if val["ok"] else {"netlist": "(Design has validation errors)"}
    status_badge = "PASS" if val["ok"] else "FAIL"
    badge_color = "#16a34a" if val["ok"] else "#dc2626"
    diag_json = json.dumps(val["diagnostics"], indent=2, ensure_ascii=False)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8"/>
  <title>CktIR Workbench — {escape(val["root"])}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; background: #f1f5f9; color: #0f172a; }}
    header {{ background: #0f172a; color: #f8fafc; padding: 14px 24px; display: flex; justify-content: space-between; align-items: center; }}
    .badge {{ background: {badge_color}; color: #fff; padding: 4px 12px; border-radius: 999px; font-size: 12px; font-weight: 700; }}
    .tabs {{ display: flex; gap: 8px; padding: 12px 24px; background: #e2e8f0; border-bottom: 1px solid #cbd5e1; }}
    .tab-btn {{ border: none; background: transparent; padding: 8px 14px; border-radius: 6px; cursor: pointer; font-weight: 600; color: #334155; }}
    .tab-btn.active {{ background: #ffffff; color: #0f172a; box-shadow: 0 1px 2px rgba(0,0,0,0.08); }}
    main {{ max-width: 1280px; margin: 18px auto; padding: 0 20px; }}
    .panel {{ display: none; }}
    .panel.active {{ display: block; }}
    .sch-grid {{ display: grid; grid-template-columns: 1fr 290px; gap: 16px; align-items: start; }}
    .card {{ background: #fff; border-radius: 10px; padding: 16px; box-shadow: 0 1px 4px rgba(15,23,42,0.08); }}
    .toolbar {{ display: flex; gap: 8px; margin-bottom: 10px; align-items: center; }}
    .toolbar button {{ padding: 4px 10px; border: 1px solid #cbd5e1; background: #f8fafc; border-radius: 5px; cursor: pointer; font-size: 12px; }}
    .svg-wrap {{ overflow: auto; border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px; background: #f8fafc; }}
    .svg-wrap svg {{ transition: transform 0.15s ease; transform-origin: top left; }}
    .device, .instance {{ cursor: pointer; }}
    .device.selected, .instance.selected {{ filter: drop-shadow(0 0 4px #2563eb); }}
    pre {{ background: #0f172a; color: #e2e8f0; padding: 14px; border-radius: 8px; overflow-x: auto; font-size: 12px; }}
    .meta-row {{ font-size: 13px; margin: 6px 0; color: #334155; }}
  </style>
</head>
<body>
  <header>
    <div><strong>CktIR Workbench</strong> &middot; {escape(val["root"])}</div>
    <span class="badge">ERC {status_badge} | score {ren["metrics"]["layout_score"]}</span>
  </header>
  <nav class="tabs">
    <button class="tab-btn active" onclick="showTab('schematic', this)">Schematic</button>
    <button class="tab-btn" onclick="showTab('netlist', this)">SPICE Netlist</button>
    <button class="tab-btn" onclick="showTab('index', this)">Topological Index</button>
    <button class="tab-btn" onclick="showTab('erc', this)">ERC ({len(val["diagnostics"])})</button>
  </nav>
  <main>
    <section id="tab-schematic" class="panel active">
      <div class="sch-grid">
        <div class="card">
          <div class="toolbar">
            <button onclick="setZoom(zoom + 0.15)">Zoom +</button>
            <button onclick="setZoom(Math.max(0.5, zoom - 0.15))">Zoom -</button>
            <button onclick="setZoom(1.0)">Reset</button>
            <span style="font-size:12px;color:#64748b;margin-left:auto;">Click any device or block to inspect</span>
          </div>
          <div class="svg-wrap" id="svg-container">{ren["svg"]}</div>
        </div>
        <aside class="card" id="inspector">
          <h4 style="margin-top:0;">Inspector</h4>
          <div class="meta-row"><strong>Module:</strong> {escape(ren["module"])}</div>
          <div class="meta-row"><strong>Devices:</strong> {ren["metrics"]["device_count"]}</div>
          <div class="meta-row"><strong>Motifs:</strong> {escape(", ".join(ren["motifs"]) or "general")}</div>
          <hr style="border:none;border-top:1px solid #e2e8f0;margin:12px 0;"/>
          <div id="sel-detail" style="font-size:13px;color:#475569;">Select a device on the schematic.</div>
        </aside>
      </div>
    </section>
    <section id="tab-netlist" class="panel card">
      <h3>SPICE Netlist</h3>
      <pre>{escape(net["netlist"])}</pre>
    </section>
    <section id="tab-index" class="panel card">
      <h3>Topological Index</h3>
      <pre>{escape(idx["text"])}</pre>
    </section>
    <section id="tab-erc" class="panel card">
      <h3>ERC Diagnostics</h3>
      <pre>{escape(diag_json)}</pre>
    </section>
  </main>
  <script>
    let zoom = 1.0;
    function setZoom(z) {{
      zoom = z;
      const svg = document.querySelector('#svg-container svg');
      if (svg) svg.style.transform = `scale(${{zoom}})`;
    }}
    function showTab(name, btn) {{
      document.querySelectorAll('.panel').forEach(p => p.classList.remove('active'));
      document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
      document.getElementById('tab-' + name).classList.add('active');
      btn.classList.add('active');
    }}
    document.querySelectorAll('.device, .instance').forEach(el => {{
      el.addEventListener('click', () => {{
        document.querySelectorAll('.selected').forEach(s => s.classList.remove('selected'));
        el.classList.add('selected');
        const ref = el.getAttribute('data-ref') || 'unknown';
        const titleEl = el.querySelector('title');
        const desc = titleEl ? titleEl.textContent : ref;
        document.getElementById('sel-detail').innerHTML =
          `<strong>Selected:</strong> ${{ref}}<br/><span style="color:#2563eb;">${{desc}}</span>`;
      }});
    }});
  </script>
</body>
</html>
"""


def serve_web_viewer(file_path: str | Path, *, host: str = "127.0.0.1", port: int = 8765) -> None:
    """Start a local HTTP server serving the interactive CktIR Workbench Viewer."""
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
            if self.path == "/api/netlist":
                payload = json.dumps(kernel.netlist(target), indent=2).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(payload)
                return
            if self.path == "/api/index":
                payload = json.dumps(kernel.index(target), indent=2).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(payload)
                return
            if self.path.startswith("/api/metrics"):
                from urllib.parse import parse_qs, urlparse

                from .parser import load_design
                from .schematic import compile_schematic

                qs = parse_qs(urlparse(self.path).query)
                solver_name = qs.get("solver", ["grid"])[0]
                compiler_name = qs.get("compiler", ["default"])[0]
                d_obj = load_design(target)
                cs = compile_schematic(d_obj.root, solver=solver_name, compiler=compiler_name)
                metrics_payload = {
                    "module": d_obj.root.name,
                    "solver": solver_name,
                    "compiler": compiler_name,
                    "hard_gates_passed": cs.metrics.hard_gates_passed,
                    "metrics": cs.metrics.to_dict(),
                }
                payload = json.dumps(metrics_payload, indent=2).encode("utf-8")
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
