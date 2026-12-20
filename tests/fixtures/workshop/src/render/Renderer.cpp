#include "Renderer.h"
#include "../util/Math.h"

namespace workshop {

Canvas::Pixel Canvas::at(int x, int y) const { return Pixel{0, 0, 0}; }

void Sprite::draw() {}

void Renderer::frame() {
    m_engine->tick();
    int w = math::clamp(m_canvas.width, 0, 4096);
    for (auto& s : m_sprites) {
        s.draw();
    }
    (void)w;
}

}  // namespace workshop
