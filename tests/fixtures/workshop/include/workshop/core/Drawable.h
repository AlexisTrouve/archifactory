#pragma once

namespace workshop {

class Drawable {
public:
    virtual ~Drawable() = default;
    virtual void draw() = 0;
};

}  // namespace workshop
