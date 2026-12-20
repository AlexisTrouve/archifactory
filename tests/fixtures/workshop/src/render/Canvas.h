#pragma once

namespace workshop {

struct Canvas {
    struct Pixel {
        unsigned char r, g, b;
    };
    Pixel at(int x, int y) const;
    int width = 0;
};

}  // namespace workshop
