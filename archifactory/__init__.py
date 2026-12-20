"""archifactory — a software architecture drawn as a factory (blocks, stations, trains, production chains).

The model has three layers (see archifactory/schema/archifactory.schema.json and docs/langage.md):
extracted (regenerated from code), designed (human/agent), chains (responsibilities anchored on code).
"""
from pathlib import Path

FORMAT = "archifactory/0"
# Inside the package (not at the repository root) so an installed wheel carries it: package-data in pyproject.toml.
SCHEMA_PATH = Path(__file__).resolve().parent / "schema" / "archifactory.schema.json"
