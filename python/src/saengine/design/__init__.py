"""Member design checks of the analysed model (Part 8): reinforced-concrete beams, columns and
slabs (Wood-Armer flexure, one-way shear, punching of flat slabs) by strength design (default pack BNBC 2020
Part 6 Chapter 6 / ACI 318-19); and the design mode: the steel each element requires and the
bars proposed per object type (:mod:`saengine.design.required`,
:mod:`saengine.fem.proposal`)."""

from saengine.design.check import design, design_report

__all__ = ["design", "design_report"]
