#include "Dock.h"
namespace harbor {
bool Dock::berthFree(int b) { return b < m_free; }
void Dock::moor() {
    Rope r;
    r.tie();
}
}
