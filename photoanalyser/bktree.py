"""BK-tree over 64-bit hashes (Hamming metric) for radius queries without O(n^2) scans."""
from __future__ import annotations

from typing import Generic, TypeVar

T = TypeVar("T")


class BKTree(Generic[T]):
    def __init__(self) -> None:
        # node: [hash, [items], {distance: child_node}]
        self._root: list | None = None
        self.size = 0

    def add(self, h: int, item: T) -> None:
        self.size += 1
        if self._root is None:
            self._root = [h, [item], {}]
            return
        node = self._root
        while True:
            d = (h ^ node[0]).bit_count()
            if d == 0:
                node[1].append(item)
                return
            child = node[2].get(d)
            if child is None:
                node[2][d] = [h, [item], {}]
                return
            node = child

    def query(self, h: int, radius: int) -> list[tuple[int, T]]:
        """All (distance, item) with distance <= radius."""
        out: list[tuple[int, T]] = []
        if self._root is None:
            return out
        stack = [self._root]
        while stack:
            node = stack.pop()
            d = (h ^ node[0]).bit_count()
            if d <= radius:
                out.extend((d, it) for it in node[1])
            for dist, child in node[2].items():
                if d - radius <= dist <= d + radius:
                    stack.append(child)
        return out
