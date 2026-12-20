"""Static web viewer of an archifactory model (phase 1: the rendering engine).

The browser side lives in index.html + js/*.js (no framework, no network at run time); the Python side
(bundle.py, __main__.py) reads the code at `source.commit`, embeds it, and builds / serves the page.
"""
