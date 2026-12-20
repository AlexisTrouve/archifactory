#include "CraneModule.h"
namespace harbor {
void CraneModule::process() {
    m_desk.post();
    m_tug.pull();
    io->subscribe(dock_topics::kArrived);
}
}
