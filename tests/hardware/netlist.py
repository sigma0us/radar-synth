"""Read a KiCad schematic's connections from the netlist that kicad-cli exports."""

from __future__ import annotations

import re
import subprocess
import tempfile
from pathlib import Path

Node = list  # an s-expression: a list of strings and nested lists


def parse(text: str) -> Node:
    """Parse one s-expression."""
    stack: list[Node] = [[]]
    for quoted, paren, atom in re.findall(r'"((?:[^"\\]|\\.)*)"|([()])|([^\s()"]+)', text):
        if paren == "(":
            stack.append([])
        elif paren == ")":
            done = stack.pop()
            stack[-1].append(done)
        else:
            stack[-1].append(atom or quoted)
    return stack[0][0]


def children(node: Node, name: str) -> list[Node]:
    return [c for c in node if isinstance(c, list) and c and c[0] == name]


def first(node: Node, name: str) -> str:
    found = children(node, name)
    return found[0][1] if found and len(found[0]) > 1 else ""


class Netlist:
    def __init__(self, root: Node) -> None:
        self._parts = {first(c, "ref"): c for c in children(children(root, "components")[0], "comp")}
        self._pins: dict[str, set[tuple[str, str]]] = {}
        self._nets: dict[tuple[str, str], str] = {}
        for net in children(children(root, "nets")[0], "net"):
            ends = {(first(n, "ref"), first(n, "pin")) for n in children(net, "node")}
            self._pins[first(net, "name")] = ends
            self._nets.update(dict.fromkeys(ends, first(net, "name")))

    def refs(self) -> set[str]:
        return set(self._parts)

    def net(self, ref: str, pin: str) -> str:
        return self._nets[ref, pin]

    def pins(self, net: str) -> set[tuple[str, str]]:
        return self._pins[net]

    def value(self, ref: str) -> str:
        return first(self._parts[ref], "value")

    def fitted(self, ref: str) -> bool:
        return not any(first(p, "name") == "dnp" for p in children(self._parts[ref], "property"))


def load(sch: Path) -> Netlist:
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "board.net"
        subprocess.run(
            ["kicad-cli", "sch", "export", "netlist", "-o", str(out), str(sch)], check=True, capture_output=True
        )
        return Netlist(parse(out.read_text()))
