# harbor — mini GroveEngine project (synthetic, public)

Test fixture of the GroveEngine adapter (`tests/test_groveengine_scan.py`). It is NOT built: it only has to
parse. `grove-map.json` is what grove_map (grove-map/3) would say about it — attribution by FILE, no packets,
no free functions, no calls — and each source file reproduces one gap the source scan must fill:

| Case | Where |
|---|---|
| packet `cargo.lots` (outbox in a shared desk, inbox in a module) | `src/CraneDesk.h:9`, `src/modules/Store/StoreModule.cpp:5` |
| direct call between blocks (`Dock* m_direct`) | `src/TugLink.h:8` |
| view read outside any module file | `src/CraneDesk.h:8` |
| topic subscribed outside any module file | `src/TugLink.h:10` |
| class linked only by association (`uses`) | `harbor::Rope` (`src/Dock.cpp:5`) |
| nested class | `harbor::Dock::Pier` |
| free function called by one block | `harbor::tides::planTides` (`src/Tides.cpp:3`) |
| free function in a module file | `harbor::dock_util::clampBerth` |
| payload struct composed by a TEST module only | `harbor::CargoLot` (must stay with StoreModule) |
| const read of a view payload (NOT a direct call) | `src/CraneDesk.h:13` |
