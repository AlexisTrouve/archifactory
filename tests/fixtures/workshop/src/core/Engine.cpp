#include "workshop/core/Engine.h"
#include "Clock.h"

namespace workshop {

void Engine::tick() {
    Clock clock;
    clock.advance(0.016);
    ++m_frame;
}

// ThreadImpl exists once per platform directory: which one runs is a build choice the static map cannot make.
void Engine::spawnWorker() {
    platform::ThreadImpl worker;
    worker.start();
}

}  // namespace workshop
