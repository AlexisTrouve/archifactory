#pragma once
#include "Dock.h"
namespace harbor {
class TugLink {
public:
    void attach(Dock& dock) { m_direct = &dock; }
    void pull() {
        if (m_direct && m_direct->berthFree(1)) m_direct->moor();
    }
    void listen() { io->subscribe(dock_topics::kArrived); }
private:
    Dock* m_direct = nullptr;
};
}
