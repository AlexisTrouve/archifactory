"""GroveEngine adapter: grove-map.json + a source scan of the same commit -> archifactory extracted layer.

convert.py builds the layer, project.py runs a whole project (CLI: python -m adapters.groveengine ROOT -o MODEL).
"""
from .convert import convert
from .project import build_document, extract_project

__all__ = ["convert", "extract_project", "build_document"]
