#include "DockModule.h"
#include "../../Tides.h"
namespace harbor {
namespace dock_util {
int clampBerth(int b) { return b < 0 ? 0 : b; }
}
void DockModule::process() {
    int t = tides::planTides(dock_util::clampBerth(2));
    io->publish(dock_topics::kArrived, t);
    views->provide<BerthBoard>(dock_topics::kBerthsView, &m_board);
}
}
