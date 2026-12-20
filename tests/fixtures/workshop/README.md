# workshop — mini C++ project (synthetic, public)

Test fixture of the generic C++ adapter (`tests/test_cpp_adapter.py`). It is NOT built: it only has to parse.
No GroveEngine, no grove-map: blocks are DIRECTORIES.

| Case | Where |
|---|---|
| public headers mirrored into their implementation block | `include/workshop/core` -> block `src/core` |
| call into another block through a pointer field | `src/render/Renderer.cpp:11` (`m_engine->tick()`) |
| call of a free function of another block | `src/render/Renderer.cpp:12` (`math::clamp`) |
| call from a free function (`main`) | `src/app/main.cpp:7` |
| include of another block's header | `src/render/Renderer.h:3`, `src/render/Sprite.h:2` |
| inheritance across blocks, interface (pure virtual) | `workshop::Sprite : Drawable` |
| composition / aggregation / association | `Renderer::m_canvas` / `m_sprites` / `m_engine` |
| nested class | `workshop::Canvas::Pixel` |
| internal helpers (anonymous namespace, `static`) are not units, and a call to one never lands on a public namesake | `src/util/Math.cpp`, `src/core/Keep.cpp` |
| the same class in two platform directories (first path kept; calls to it local or skipped) | `src/platform/{unix,win32}/Thread.cpp`, `src/core/Engine.cpp` |
| tests excluded (`tests/`, `*_test.cpp`) | `tests/test_engine.cpp`, `src/util/Math_test.cpp` |
