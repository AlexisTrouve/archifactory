# archifactory

**Software architecture drawn as a factory map, anchored on real C++ code.**

Modules are **blocks** on a grid. Their inputs and outputs are **stations** on the block edges. Messages,
shared state and calls between blocks run as **trains** on orthogonal tracks, and a track gets thicker with
traffic. A responsibility ("draw a sprite and show the frame") is a **production chain** that you can light
up from block to block. Every step of a chain points at a `file:line` and a symbol, and archifactory
re-checks that anchor on every extraction.

You read the map like a factory game with semantic zoom. The mouse wheel goes from **districts** to
**blocks**, then to the **UML of one block**, its **members**, and finally the **code**. The map never
reflows, and the screen never shows more than about 15 readable things at once.

![SFML: the districts](docs/captures/demo-0-quartiers.png)

| Blocks and their stations | UML of a block |
|---|---|
| ![blocks](docs/captures/demo-1-blocs.png) | ![uml](docs/captures/demo-2-uml.png) |
| **Members** | **Code, read at the extracted commit** |
| ![members](docs/captures/demo-3-membres.png) | ![code](docs/captures/demo-4-code.png) |

![A production chain lit across blocks](docs/captures/demo-chaine.png)

*These captures show [SFML](https://github.com/SFML/SFML) 2.6.2, extracted by the generic C++ adapter
(see [the demo](#the-public-demo-sfml)). The green tracks are `#include`s of another block's headers and the
red ones are direct calls. The chain on the right was written by hand.*

## Why

Class diagrams of a real project are either unreadable (thousands of boxes) or out of date (drawn by hand).
archifactory keeps three things apart:

- what the **code** says, extracted again from source at a known commit;
- what **people** decide about the map (districts, layout, decisions about the target architecture), kept
  across extractions;
- what the software **does** (chains), anchored on code so that you see when a refactor breaks a chain.

An agent can do part of the map work through an MCP server, such as proposing chains or districts. Its work
stays *proposed* until a human accepts it on the map.

## Quick start

```sh
git clone <this repository> && cd archifactory
python -m pip install -e ".[cpp]"          # core + the C++ scanner (tree-sitter)

# 1. extract any C++ project (a git work tree is read at HEAD)
python -m adapters.cpp path/to/project -o project.archifactory.json

# 2. build one self-contained page (opens from file://, embeds the code it shows)
python -m archifactory.viewer build project.archifactory.json --source-root path/to/project -o project.html

# or serve it to EDIT the map (journaled), then open http://127.0.0.1:8765/
python -m archifactory.viewer serve project.archifactory.json --source-root path/to/project
```

The page has no network dependency at run time. It is plain JavaScript drawing on a canvas, with no
framework and no CDN.

## The model

A model is one JSON document with three layers (`archifactory/schema/archifactory.schema.json`, JSON Schema
draft 2020-12):

- **extracted**: blocks, classes, members and free functions, typed stations with a direction, flows between
  stations, and UML relations. Every element carries its `file:line`, and the layer carries the source commit.
  Only an adapter writes this layer, and every extraction replaces it.
- **designed**: districts (groups of blocks, proposed or validated), layout (grid positions, station sides)
  and decisions. A human or an agent writes this layer, and it survives re-extraction.
- **chains**: ordered steps. Each step is anchored on an extracted element by a **stable id** and on a code
  location plus a symbol. Anchors are re-checked (`ok` / `broken`) on every extraction.

Ids are built from qualified names (`member:sf::Sprite::draw`, `port:Module/in/topic:x`), never from
positions, so they survive re-extraction. The visual language is specified in [`docs/langage.md`](docs/langage.md)
(in French).

```sh
python -m archifactory.validate model.archifactory.json          # schema + the rules a schema cannot say
python -m archifactory.reextract model.json new-extraction.json  # swap the extracted layer, keep the rest
```

## Adapters

An adapter turns a code base into the extracted layer. Both adapters share one C++ scanner, built on
tree-sitter (`adapters/common/`). The scanner does not use a compiler, a build or a compilation database.
Running an adapter again on an existing model keeps its `designed` layer, its chains and its journal,
re-checks the anchors, and proposes districts for the blocks that no district holds yet.

### Generic C++ (`adapters/cpp`)

```sh
python -m adapters.cpp ROOT -o model.json [--depth N] [--exclude GLOB]... [--no-includes] [--jobs N]
```

- **A block is a directory.** A header under `include/...` joins the directory that mirrors it under
  `src/`, `source/` or `lib/`, so `include/SFML/Graphics/Sprite.hpp` belongs to `src/SFML/Graphics`.
  `--depth N` merges directories into coarser blocks. CMake targets are not used: their sources are mostly
  computed (variables, globs, per-platform `if`s), and a directory is always readable and stable.
- **Classes, members and free functions**, with UML relations: a value or a `unique_ptr` means *own*,
  `shared_ptr` or a container means *aggregate*, a pointer or a reference means *association*, a base class
  means *inheritance*, and a parameter or return type means *uses*.
- **Stations are dependencies between blocks.** The adapter makes two kinds of train:
  - a **call** train (red) when a function of one block calls a function or method defined in another block;
  - an **include** train (green) when a file of one block includes a header of another block.
- **Districts are proposed** from the parent directories.
- Tests, `third_party/`, `extlibs/`, `vendor/`, build directories and similar are left out by default.

### GroveEngine (`adapters/groveengine`)

For projects built on GroveEngine. This adapter merges `grove-map.json` from GroveEngine's `grove_map` tool
(modules, topics, views, class model) with the shared scan of the sources at the grove-map's commit. The scan
adds packets (`outbox` / `inbox`), direct calls between modules (red trains, which break GroveEngine's rules),
free functions, and the code of shared files.

```sh
python -m adapters.groveengine path/to/checkout [--grove-map grove-map.json] [--modules A,B] -o model.json
```

## Viewer and editing

```sh
python -m archifactory.viewer build  MODEL --source-root CHECKOUT -o page.html   # read-only, self-contained
python -m archifactory.viewer serve  MODEL --source-root CHECKOUT                # edit on 127.0.0.1:8765
python -m archifactory.viewer capture MODEL --out docs/captures --prefix name    # one PNG per zoom level
```

- The mouse wheel zooms through the levels. A chain picked in the side list stays lit at every level.
  Dragging a block re-routes its tracks.
- Everything you do on the map goes into an append-only journal (`MODEL.journal.jsonl`). Each line is one
  operation, with its time and author. The `designed` layer and the chains are a replay of that journal, so
  even Ctrl+Z / Ctrl+Y are journal lines.
- You can edit:
  - blocks: move them, or place a class inside its block;
  - districts: create, rename, delete, validate, or put blocks in and out of them;
  - decisions about the target architecture: rename a responsibility, move a class, cut a train;
  - chains: build them by clicking map elements, reorder their steps, and validate them.
- Decisions never change the code or the extracted layer: they are violet marks on the map.

## Chains with an agent (MCP)

A script cannot trace a responsibility such as "deliver fresh bread", but it can say what the code links to
a starting point. So a chain is made in three steps:

1. `archifactory/chains_explore.py` **proposes** candidates: a bounded, ranked walk of the extracted graph.
2. An **agent chooses** among them. Through an MCP server, it orders, names and anchors the steps.
3. A **human validates** or corrects them in the viewer's « Propositions » panel.

```sh
python -m pip install -e ".[mcp]"
python -m archifactory.mcp model.archifactory.json --source-root path/to/checkout     # stdio MCP server
```

```json
{"mcpServers": {"archifactory": {"command": "python",
  "args": ["-m", "archifactory.mcp", "model.archifactory.json", "--source-root", "path/to/checkout"]}}}
```

The tools are:

- **bounded reads**, paginated, never the whole model: `overview`, `search`, `read_block`, `read_element`,
  `read_district`, `read_chain`, `read_code`;
- **candidates**: `chain_candidates`;
- **proposals**: `create_chain`, `add_chain_step`, `move_chain_step`, `remove_chain_step`, `propose_decision`,
  `propose_district`.

Proposals are journaled with `author: agent`. No tool validates: only a human can.

## The public demo: SFML

[`examples/demo/fetch_and_build.py`](examples/demo/fetch_and_build.py) fetches SFML 2.6.2 (pinned commit,
zlib licence) into the git-ignored `examples/demo/work/`. It then extracts the project, applies the
hand-written chain [`sfml-chain.json`](examples/demo/sfml-chain.json) and builds the page. The `--capture`
option also takes the screenshots above.

SFML was chosen because it is widely known, permissively licensed and mid-sized. Its layering is documented:
System ← Window ← Graphics, with Audio and Network on top of System. That lets a reader check the map at a
glance.

```sh
python -m pip install -e ".[cpp,e2e]" && python -m playwright install chromium
ARCHIFACTORY_BROWSER=chromium python examples/demo/fetch_and_build.py --capture
```

| | SFML 2.6.2 |
|---|---|
| C++ files scanned | 374 (no tests, examples or vendored code) |
| Blocks / districts proposed | 21 / 6 |
| Classes / free functions / members | 183 / 48 / 1,558 |
| Calls resolved / between blocks | 1,376 / 231 |
| Includes between blocks | 525 |
| Extraction time | ~1.5 s |

The extracted model is committed (`examples/demo/sfml.archifactory.json`). Running the script again
reproduces it byte for byte.

## Limitations

- **No compiler, no preprocessor.** The scanner reads the syntax tree. Calls through `auto` variables,
  templates, virtual dispatch or macros are resolved only when the written name is unambiguous. Calls it
  cannot resolve are counted in the extraction report, never guessed.
- A class defined once per platform (for example `Win32/`, `Unix/`, `Android/`) produces several definitions.
  A call to such a class is skipped unless the calling block defines it itself.
- Enums and type aliases are not units.
- Blocks are directories, never build targets.
- The viewer's interface and the language reference (`docs/langage.md`) are in **French**. The code, the
  comments and this README are in English.
- The captures and the end-to-end tests drive a headless browser through Playwright. Microsoft Edge is the
  default; set `ARCHIFACTORY_BROWSER=chromium` (or `chrome`) to use another browser.

## Development

```sh
python -m pip install -e ".[dev]" && python -m playwright install chromium
ARCHIFACTORY_BROWSER=chromium python -m pytest
```

The end-to-end tests (`tests/e2e/`) click and turn the mouse wheel in a real browser. They are skipped, with
the reason given, when Playwright or the browser is missing. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

MIT, see [LICENSE](LICENSE).
