#pragma once
#include "CargoTopics.h"
#include "DockTopics.h"
namespace harbor {
class CraneDesk {
public:
    void take(grove::ModuleViews& views, grove::ModulePackets* packets) {
        m_berths = views.handle<BerthBoard>(dock_topics::kBerthsView);
        m_out = packets->outbox<CargoLot>(cargo_topics::kLotsPacket);
    }
    void post() {
        const BerthBoard* b = m_berths.get().ptr;
        if (b && b->count() > 0) m_out.post(nullptr, 0);
    }
private:
    grove::ViewHandle<BerthBoard> m_berths;
    grove::PacketOutbox<CargoLot> m_out;
};
}
