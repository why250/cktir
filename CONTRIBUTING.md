# Contributing to CktIR

Thank you for helping build an open, AI-native circuit IR and schematic toolchain!

## Clean-Room & IP Policy

To keep CktIR safe for everyone under the Apache-2.0 license:

1. **No Proprietary Code**: Do not submit code copied from commercial or closed-source internal tools.
2. **No NDA PDK Assets**: Never commit confidential foundry PDK model cards, encrypted netlists, or proprietary callback scripts. Use open-source models (e.g., generic SPICE levels, SkyWater `sky130`, IHP `sg13g2`, GF180MCU) in examples and tests.
3. **Keep Core EDA-Neutral**: EDA-specific netlist dialects, schematic adapters, or vendor integrations belong in pluggable backends rather than `cktir.parser` or `cktir.model`.

## Development Setup

```bash
pip install -e ".[dev]"
python -m unittest discover -s tests -v
```

## Pull Request Checklist

- Include unit tests for any grammar, parser, backend, or renderer change.
- Keep functions small, typed, and zero-dependency in `src/cktir/` core where possible.
- Update `docs/spec-v0.1.md` if syntax behavior changes.
