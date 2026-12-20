#pragma once
#include <vector>
#include <workshop/core/Engine.h>
#include "Canvas.h"
#include "Sprite.h"

namespace workshop {

class Renderer {
public:
    explicit Renderer(Engine* engine) : m_engine(engine) {}
    void frame();
    Canvas& canvas() { return m_canvas; }
private:
    Engine* m_engine;
    Canvas m_canvas;
    std::vector<Sprite> m_sprites;
};

}  // namespace workshop
