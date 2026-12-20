#pragma once
#include "workshop/core/Drawable.h"

namespace workshop {

// The public engine API lives under include/, its implementation under src/core (one block).
class Engine {
public:
    void tick();
    void spawnWorker();
    int frame() const { return m_frame; }
private:
    int m_frame = 0;
};

}  // namespace workshop
