"""Adding nodes, springs and elements to a derived analysis model."""

from __future__ import annotations

from typing import Any


class _Editor:
    """Adds nodes, materials, sections, elements and rigid links to a derived project."""

    def __init__(self, project: dict[str, Any]) -> None:
        self.project = project
        self.nodes = {n["id"]: n for n in project["nodes"]}
        self.next_node = max(self.nodes, default=0) + 1
        self.next_material = max((m["id"] for m in project["materials"]), default=0) + 1
        self.next_section = max((s["id"] for s in project["sections"]), default=0) + 1
        self.next_element = max((e["id"] for e in project["elements"]), default=0) + 1
        self.by_position = {
            tuple(round(c * 1000) for c in n["coords"]): n["id"] for n in project["nodes"]
        }

    def node(self, xyz_m: Any, fixed: bool = False) -> int:
        node_id = self.next_node
        self.next_node += 1
        node = {
            "id": node_id,
            "name": "",
            "coords": [round(float(v), 6) for v in xyz_m],
            "mass": [0.0] * 6,
            "restraint": [fixed] * 6,
        }
        self.project["nodes"].append(node)
        self.nodes[node_id] = node
        return node_id

    def release(self, node_id: int) -> None:
        node = self.nodes[node_id]
        node["restraint"] = [False] * 6

    def spring(self, name: str, i: int, j: int, k: list[float], dofs: list[int]) -> int:
        ids = []
        for value in k:
            ids.append(self.next_material)
            self.project["materials"].append(
                {"id": self.next_material, "name": name, "type": "Elastic", "E": float(value)}
            )
            self.next_material += 1
        element_id = self.next_element
        self.next_element += 1
        self.project["elements"].append(
            {
                "id": element_id,
                "name": name,
                "type": "ZeroLength",
                "nodes": [i, j],
                "material_ids": ids,
                "dofs": dofs,
            }
        )
        return element_id

    def link(self, retained: int, constrained: int) -> None:
        self.project.setdefault("mp_constraints", []).append(
            {"type": "RigidLinkBeam", "retained_node": retained, "constrained_node": constrained}
        )

    def shell(self, name: str, nodes: list[int], section: int) -> int:
        element_id = self.next_element
        self.next_element += 1
        self.project["elements"].append(
            {
                "id": element_id,
                "name": name,
                "type": "Shell",
                "formulation": "ASDShellQ4" if len(nodes) == 4 else "ASDShellT3",
                "nodes": nodes,
                "section_id": section,
            }
        )
        return element_id

    def plate_section(self, name: str, e: float, nu: float, h: float) -> int:
        section_id = self.next_section
        self.next_section += 1
        self.project["sections"].append(
            {
                "id": section_id,
                "name": name,
                "type": "ElasticMembranePlateSection",
                "E": e,
                "nu": nu,
                "h": h,
                "rho": 0.0,
            }
        )
        return section_id
