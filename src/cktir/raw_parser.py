"""Clean-room parser for SPICE3 / ngspice .raw waveform files (ASCII and Binary)."""
from __future__ import annotations

import struct
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class RawVariable:
    """Single variable column in a SPICE .raw plot."""

    index: int
    name: str
    unit: str


@dataclass
class RawPlot:
    """Single simulation plot (e.g., op, dc, ac, tran) parsed from a .raw file."""

    title: str
    date: str
    plotname: str
    flags: tuple[str, ...]
    variables: list[RawVariable]
    data: dict[str, list[float] | list[complex]] = field(default_factory=dict)

    @property
    def is_complex(self) -> bool:
        return "complex" in self.flags

    @property
    def num_points(self) -> int:
        if not self.variables:
            return 0
        first = self.variables[0].name
        return len(self.data.get(first, []))


@dataclass
class RawFile:
    """Collection of one or more plots contained in a SPICE .raw file."""

    plots: list[RawPlot] = field(default_factory=list)

    def find_plot(self, keyword: str) -> RawPlot | None:
        key = keyword.lower()
        for plot in self.plots:
            if key in plot.plotname.lower():
                return plot
        return None


def _parse_scalar(token: str, is_complex: bool) -> float | complex:
    if is_complex:
        re_s, _, im_s = token.partition(",")
        return complex(float(re_s), float(im_s or "0"))
    return float(token)


def parse_raw_bytes(payload: bytes) -> RawFile:
    """Parse one or more SPICE3/ngspice plots from raw bytes (ASCII or Binary)."""
    plots: list[RawPlot] = []
    pos = 0
    total = len(payload)

    while pos < total:
        # Skip leading whitespace between plots
        while pos < total and payload[pos : pos + 1] in (b" ", b"\t", b"\r", b"\n"):
            pos += 1
        if pos >= total:
            break

        title = ""
        date = ""
        plotname = ""
        flags: tuple[str, ...] = ()
        num_vars = 0
        num_points = 0
        variables: list[RawVariable] = []
        mode: str | None = None  # "binary" | "values"

        while pos < total:
            nl = payload.find(b"\n", pos)
            if nl == -1:
                line_bytes = payload[pos:]
                pos = total
            else:
                line_bytes = payload[pos:nl]
                pos = nl + 1

            line = line_bytes.decode("latin-1").strip()
            if not line:
                continue

            low = line.lower()
            if low.startswith("title:"):
                title = line.split(":", 1)[1].strip()
            elif low.startswith("date:"):
                date = line.split(":", 1)[1].strip()
            elif low.startswith("plotname:"):
                plotname = line.split(":", 1)[1].strip()
            elif low.startswith("flags:"):
                flags = tuple(tok.lower() for tok in line.split(":", 1)[1].strip().split())
            elif low.startswith("no. variables:"):
                num_vars = int(line.split(":", 1)[1].strip())
            elif low.startswith("no. points:"):
                num_points = int(line.split(":", 1)[1].strip())
            elif low.startswith("variables:"):
                for _ in range(num_vars):
                    vnl = payload.find(b"\n", pos)
                    if vnl == -1:
                        vline_bytes = payload[pos:]
                        pos = total
                    else:
                        vline_bytes = payload[pos:vnl]
                        pos = vnl + 1
                    parts = vline_bytes.decode("latin-1").strip().split()
                    if len(parts) >= 3:
                        variables.append(RawVariable(index=int(parts[0]), name=parts[1], unit=parts[2]))
            elif low.startswith("binary:"):
                mode = "binary"
                break
            elif low.startswith("values:"):
                mode = "values"
                break

        if mode is None:
            break

        is_complex = "complex" in flags
        data: dict[str, list[float] | list[complex]] = {v.name: [] for v in variables}

        if mode == "binary":
            elem_fmt = "<2d" if is_complex else "<d"
            elem_size = struct.calcsize(elem_fmt)
            expected_bytes = num_points * num_vars * elem_size
            chunk = payload[pos : pos + expected_bytes]
            if len(chunk) < expected_bytes:
                raise ValueError(
                    f"Truncated binary .raw plot '{plotname}': expected {expected_bytes} bytes, got {len(chunk)}."
                )
            pos += expected_bytes
            offset = 0
            for _ in range(num_points):
                for var in variables:
                    if is_complex:
                        re_v, im_v = struct.unpack_from("<2d", chunk, offset)
                        data[var.name].append(complex(re_v, im_v))  # type: ignore[arg-type]
                    else:
                        (val,) = struct.unpack_from("<d", chunk, offset)
                        data[var.name].append(val)  # type: ignore[arg-type]
                    offset += elem_size
        else:
            # ASCII Values section
            for _ in range(num_points):
                for v_idx, var in enumerate(variables):
                    while pos < total:
                        vnl = payload.find(b"\n", pos)
                        if vnl == -1:
                            line_str = payload[pos:].decode("latin-1").strip()
                            pos = total
                        else:
                            line_str = payload[pos:vnl].decode("latin-1").strip()
                            pos = vnl + 1
                        if line_str:
                            break
                    else:
                        raise ValueError(f"Truncated ASCII .raw plot '{plotname}'.")

                    if v_idx == 0:
                        parts = line_str.split()
                        val_tok = parts[1] if len(parts) >= 2 else parts[0]
                    else:
                        val_tok = line_str.split()[0]
                    data[var.name].append(_parse_scalar(val_tok, is_complex))  # type: ignore[arg-type]

        plots.append(
            RawPlot(
                title=title,
                date=date,
                plotname=plotname,
                flags=flags,
                variables=variables,
                data=data,
            )
        )

    return RawFile(plots=plots)


def parse_raw_file(path: str | Path) -> RawFile:
    """Read and parse a SPICE3/ngspice .raw file from disk."""
    return parse_raw_bytes(Path(path).read_bytes())


def extract_dc_op(raw_file: RawFile) -> tuple[dict[str, float], dict[str, float]]:
    """Extract operating-point node voltages and branch currents from a RawFile.

    Returns (nodes, currents) sorted dictionaries.
    """
    op_plot = raw_file.find_plot("operating point") or raw_file.find_plot("op")
    if op_plot is None and raw_file.plots and raw_file.plots[0].num_points == 1:
        op_plot = raw_file.plots[0]
    if op_plot is None or op_plot.num_points == 0:
        return {}, {}

    nodes: dict[str, float] = {}
    currents: dict[str, float] = {}
    for var in op_plot.variables:
        vals = op_plot.data.get(var.name)
        if not vals:
            continue
        raw_val = vals[0]
        val = float(raw_val.real if isinstance(raw_val, complex) else raw_val)
        vname = var.name
        if var.unit.lower() == "current" or vname.lower().startswith("i(") or vname.endswith("#branch"):
            currents[vname] = val
        else:
            clean_name = vname[2:-1] if vname.lower().startswith("v(") and vname.endswith(")") else vname
            nodes[clean_name] = val
    return dict(sorted(nodes.items())), dict(sorted(currents.items()))
