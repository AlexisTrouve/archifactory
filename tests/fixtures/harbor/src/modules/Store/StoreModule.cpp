#include "StoreModule.h"
#include "../../CargoTopics.h"
namespace harbor {
void StoreModule::process() {
    auto in = packets->inbox<CargoLot>(cargo_topics::kLotsPacket, grove::PacketSide::SameStep);
}
}
