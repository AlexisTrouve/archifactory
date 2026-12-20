#pragma once
namespace harbor::dock_topics {
inline constexpr const char* kArrived = "dock:arrived";
inline constexpr const char* kBerthsView = "dock.berths";
}
namespace harbor {
struct BerthBoard {
    int count() const { return n; }
    int n = 0;
};
}
