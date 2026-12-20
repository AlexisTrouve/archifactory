"""Generic C++ adapter: any C++ tree -> archifactory extracted layer, blocks = directories.

project.py runs a whole project (CLI: python -m adapters.cpp ROOT -o MODEL); blocks.py says which block a file
belongs to; classmodel.py builds the class model from the scan; convert.py builds the layer (call / include stations).
"""
from .project import extract

__all__ = ["extract"]
