# SPDX-License-Identifier: AGPL-3.0-or-later
"""generation-core 2.4: the worked example in docs/providers.md is real code that runs."""
import asyncio
import pathlib
import re

from studio.generation.providers.contract import Provider

DOC = pathlib.Path(__file__).resolve().parents[3] / "docs" / "providers.md"


def _python_blocks() -> list[str]:
    return re.findall(r"```python\n(.*?)```", DOC.read_text(), flags=re.S)


def test_doc_example_imports_and_runs():
    blocks = _python_blocks()
    assert len(blocks) == 1, "docs/providers.md should hold exactly one python example"
    ns: dict = {}
    exec(compile(blocks[0], str(DOC), "exec"), ns)
    provider = ns["SolidColourProvider"]()
    assert isinstance(provider, Provider)  # satisfies the contract the registry checks
    quote, result = asyncio.run(ns["demo"]())
    assert quote.cost_usd == 0
    assert result.state == "succeeded" and result.outputs[0].data[:4] == b"\x89PNG"


def test_doc_example_loads_through_the_registry(monkeypatch):
    import sys
    import types

    from studio.generation.providers import registry
    ns: dict = {}
    exec(compile(_python_blocks()[0], str(DOC), "exec"), ns)
    mod = types.ModuleType("solid_studio")
    mod.SolidColourProvider = ns["SolidColourProvider"]
    monkeypatch.setitem(sys.modules, "solid_studio", mod)
    monkeypatch.setitem(registry.BUILTINS, "solid", "solid_studio:SolidColourProvider")
    registry.reset()
    try:
        assert registry.find_model("solid:png")[1].label == "Solid PNG"
    finally:
        registry.reset()
