#pragma once
#include "../../Dock.h"
#include "../../DockTopics.h"
namespace harbor {
class DockModule {
public:
    void process();
private:
    Dock m_dock;
    BerthBoard m_board;
};
}
