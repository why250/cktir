"""Interactive zero-dependency local Web Workbench Viewer v2 sharing WorkbenchKernel."""
from __future__ import annotations

import json
from html import escape
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .workbench import WorkbenchKernel


def build_viewer_html(file_path: str | Path, kernel: WorkbenchKernel | None = None) -> str:
    """Render an interactive self-contained HTML workbench v2 page for a CktIR design."""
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
  <title>CktIR Workbench v2 — {escape(val["root"])}</title>
  <style>
    * {{ box-sizing: border-box; }}
    body {{ font-family: system-ui, -apple-system, sans-serif; margin: 0; background: #f1f5f9; color: #0f172a; }}
    header {{ background: #0f172a; color: #f8fafc; padding: 14px 24px; display: flex; justify-content: space-between; align-items: center; }}
    .badge {{ background: {badge_color}; color: #fff; padding: 4px 12px; border-radius: 999px; font-size: 12px; font-weight: 700; }}
    .tabs {{ display: flex; gap: 8px; padding: 12px 24px; background: #e2e8f0; border-bottom: 1px solid #cbd5e1; flex-wrap: wrap; }}
    .tab-btn {{ border: none; background: transparent; padding: 8px 14px; border-radius: 6px; cursor: pointer; font-weight: 600; color: #334155; }}
    .tab-btn.active {{ background: #ffffff; color: #0f172a; box-shadow: 0 1px 2px rgba(0,0,0,0.08); }}
    main {{ max-width: 1280px; margin: 18px auto; padding: 0 20px; }}
    .panel {{ display: none; }}
    .panel.active {{ display: block; }}
    .sch-grid {{ display: grid; grid-template-columns: 1fr 290px; gap: 16px; align-items: start; }}
    .card {{ background: #fff; border-radius: 10px; padding: 16px; box-shadow: 0 1px 4px rgba(15,23,42,0.08); }}
    .toolbar {{ display: flex; gap: 8px; margin-bottom: 10px; align-items: center; flex-wrap: wrap; }}
    .toolbar button, .toolbar select {{ padding: 4px 10px; border: 1px solid #cbd5e1; background: #f8fafc; border-radius: 5px; cursor: pointer; font-size: 12px; }}
    .svg-wrap {{ overflow: auto; border: 1px solid #e2e8f0; border-radius: 8px; padding: 8px; background: #f8fafc; }}
    .svg-wrap svg {{ transition: transform 0.15s ease; transform-origin: top left; }}
    .device, .instance {{ cursor: pointer; }}
    .device.selected, .instance.selected {{ filter: drop-shadow(0 0 4px #2563eb); }}
    pre {{ background: #0f172a; color: #e2e8f0; padding: 14px; border-radius: 8px; overflow-x: auto; font-size: 12px; }}
    .meta-row {{ font-size: 13px; margin: 6px 0; color: #334155; }}
    .plot-box {{ border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px; background: #f8fafc; margin-top: 10px; }}
  </style>
</head>
<body>
  <header>
    <div><strong>CktIR Workbench v2</strong> &middot; {escape(val["root"])}</div>
    <span class="badge" id="hdr-badge">ERC {status_badge} | score {ren["metrics"]["layout_score"]}</span>
  </header>
  <nav class="tabs">
    <button class="tab-btn active" onclick="showTab('schematic', this)">Schematic</button>
    <button class="tab-btn" onclick="showTab('netlist', this)">SPICE Netlist</button>
    <button class="tab-btn" onclick="showTab('index', this)">Topological Index</button>
    <button class="tab-btn" onclick="showTab('sim', this)">Sim &amp; @spec</button>
    <button class="tab-btn" onclick="showTab('mc', this)">Monte Carlo</button>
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
            <label style="font-size:12px;">Solver:
              <select id="solver-sel" onchange="refreshMetrics()">
                <option value="grid">grid</option>
                <option value="sa">sa</option>
                <option value="milp">milp</option>
              </select>
            </label>
            <span style="font-size:12px;color:#64748b;margin-left:auto;">Click any device or block to inspect</span>
          </div>
          <div class="svg-wrap" id="svg-container">{ren["svg"]}</div>
        </div>
        <aside class="card" id="inspector">
          <h4 style="margin-top:0;">Inspector</h4>
          <div class="meta-row"><strong>Module:</strong> {escape(ren["module"])}</div>
          <div class="meta-row"><strong>Devices:</strong> {ren["metrics"]["device_count"]}</div>
          <div class="meta-row"><strong>Motifs:</strong> {escape(", ".join(ren["motifs"]) or "general")}</div>
          <div class="meta-row" id="metrics-live"><strong>Score:</strong> {ren["metrics"]["layout_score"]}</div>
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
    <section id="tab-sim" class="panel card">
      <div class="toolbar">
        <h3 style="margin:0;">Simulation &amp; @spec Dashboard</h3>
        <button onclick="runSim('dry-run')">Dry-Run</button>
        <button onclick="runSim('full')">Run Full Sim</button>
      </div>
      <div id="sim-chart" class="plot-box">Click "Run Full Sim" to execute ngspice and render @spec verdicts.</div>
      <pre id="sim-json" style="margin-top:10px;">(No simulation run yet)</pre>
    </section>
    <section id="tab-mc" class="panel card">
      <div class="toolbar">
        <h3 style="margin:0;">Monte Carlo Yield Histogram</h3>
        <button onclick="runMc(5)">Run 5-Sample MC</button>
      </div>
      <div id="mc-chart" class="plot-box">Click "Run 5-Sample MC" to render the Monte Carlo yield distribution.</div>
      <pre id="mc-json" style="margin-top:10px;">(No Monte Carlo run yet)</pre>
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
    async function refreshMetrics() {{
      const s = document.getElementById('solver-sel').value;
      const r = await fetch(`/api/metrics?solver=${{encodeURIComponent(s)}}`);
      const d = await r.json();
      document.getElementById('hdr-badge').textContent =
        `ERC {status_badge} | score ${{d.metrics.layout_score}} (${{d.solver}})`;
      document.getElementById('metrics-live').innerHTML =
        `<strong>Score:</strong> ${{d.metrics.layout_score}} | <strong>Gates:</strong> ${{d.hard_gates_passed}}`;
    }}
    async function runSim(mode) {{
      const r = await fetch(`/api/sim?mode=${{encodeURIComponent(mode)}}`);
      const d = await r.json();
      document.getElementById('sim-json').textContent = JSON.stringify(d, null, 2);
      const ok = d.ok === true;
      document.getElementById('sim-chart').innerHTML =
        `<svg width="460" height="72" viewBox="0 0 460 72">` +
        `<rect x="4" y="8" width="452" height="56" rx="8" fill="${{ok ? '#dcfce7' : '#fee2e2'}}" stroke="${{ok ? '#16a34a' : '#dc2626'}}"/>` +
        `<text x="20" y="34" font-size="14" font-weight="700" fill="#0f172a">Sim (${{mode}}): ${{ok ? 'PASS' : 'FAIL'}} | ${{(d.verdicts && d.verdicts.all_passed) ? '@spec PASS' : 'raw ready'}}</text>` +
        `<text x="20" y="54" font-size="12" fill="#475569">netlist: ${{d.netlist_path || 'n/a'}}</text></svg>`;
    }}
    async function runMc(n) {{
      const r = await fetch(`/api/mc?n_runs=${{n}}`);
      const d = await r.json();
      document.getElementById('mc-json').textContent = JSON.stringify(d, null, 2);
      const pct = d.yield_pct !== undefined ? d.yield_pct : 0;
      document.getElementById('mc-chart').innerHTML =
        `<svg width="460" height="90" viewBox="0 0 460 90">` +
        `<rect x="16" y="20" width="420" height="24" rx="4" fill="#e2e8f0"/>` +
        `<rect x="16" y="20" width="${{Math.max(4, 4.2 * pct)}}" height="24" rx="4" fill="#2563eb"/>` +
        `<text x="16" y="68" font-size="13" font-weight="600" fill="#0f172a">Yield: ${{pct}}% (${{d.n_runs || 0}} runs)</text></svg>`;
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


def _make_handler(target: Path, kernel: WorkbenchKernel) -> type[BaseHTTPRequestHandler]:
    class _Handler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: object) -> None:  # noqa: A002
            return

        def _send_json(self, data: object, status: int = 200) -> None:
            payload = json.dumps(data, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            if parsed.path == "/api/design":
                return self._send_json(kernel.validate(target))
            if parsed.path == "/api/netlist":
                return self._send_json(kernel.netlist(target))
            if parsed.path == "/api/index":
                return self._send_json(kernel.index(target))
            if parsed.path == "/api/metrics":
                from .parser import load_design
                from .schematic import compile_schematic

                solver_name = qs.get("solver", ["grid"])[0]
                compiler_name = qs.get("compiler", ["default"])[0]
                d_obj = load_design(target)
                cs = compile_schematic(d_obj.root, solver=solver_name, compiler=compiler_name)
                return self._send_json(
                    {
                        "module": d_obj.root.name,
                        "solver": solver_name,
                        "compiler": compiler_name,
                        "hard_gates_passed": cs.metrics.hard_gates_passed,
                        "metrics": cs.metrics.to_dict(),
                    }
                )
            if parsed.path == "/api/sim":
                mode = qs.get("mode", ["full"])[0]
                try:
                    return self._send_json(kernel.sim(target, mode=mode))
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, status=500)
            if parsed.path == "/api/mc":
                n_runs = int(qs.get("n_runs", ["5"])[0])
                seed = int(qs.get("seed", ["42"])[0])
                try:
                    return self._send_json(
                        kernel.monte_carlo(
                            target,
                            [{"target": "*", "param": "w", "sigma_pct": 5.0}],
                            n_runs=n_runs,
                            seed=seed,
                        )
                    )
                except Exception as exc:
                    return self._send_json({"ok": False, "error": str(exc)}, status=500)
            if parsed.path == "/api/svg":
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

    return _Handler


def serve_web_viewer(file_path: str | Path, *, host: str = "127.0.0.1", port: int = 8765) -> None:
    """Start a local HTTP server serving the interactive CktIR Workbench v2 Viewer."""
    target = Path(file_path).resolve()
    kernel = WorkbenchKernel()
    server = HTTPServer((host, port), _make_handler(target, kernel))
    print(f"CktIR Web Workbench v2 listening at http://{host}:{port}/ ({target.name})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
