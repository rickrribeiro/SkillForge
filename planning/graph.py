"""Small graph helpers for prerequisite checks (no third-party graph library needed)."""

from collections.abc import Hashable, Mapping, Sequence


def find_cycle(edges: Mapping[Hashable, Sequence[Hashable]]) -> list | None:
    """Return one cycle as a list of nodes (first == last), or None.

    ``edges[node]`` lists the nodes it depends on.
    """
    WHITE, GREY, BLACK = 0, 1, 2
    color = {node: WHITE for node in edges}
    stack: list = []

    def visit(node) -> list | None:
        color[node] = GREY
        stack.append(node)
        for dep in edges.get(node, ()):
            if color.get(dep, BLACK) == GREY:
                return stack[stack.index(dep):] + [dep]
            if color.get(dep) == WHITE and (cycle := visit(dep)):
                return cycle
        stack.pop()
        color[node] = BLACK
        return None

    for node in edges:
        if color[node] == WHITE and (cycle := visit(node)):
            return cycle
    return None
