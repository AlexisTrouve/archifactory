#pragma once
namespace harbor::cargo_topics {
inline constexpr const char* kLotsPacket = "cargo.lots";
}
namespace harbor {
struct CargoLot {
    int crates = 0;
};
}
