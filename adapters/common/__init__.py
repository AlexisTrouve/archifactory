"""What every C++ adapter shares: reading the sources, the tree-sitter scan, the code index, class ownership,
proposed districts and the write of a (re-)extracted document.

WHY : the GroveEngine adapter (adapters/groveengine) and the generic C++ adapter (adapters/cpp) read the SAME
      code the same way; only where a block comes from differs (grove-map modules vs. directories). One scanner,
      one ownership cascade, one district proposer: two copies would drift.
"""
