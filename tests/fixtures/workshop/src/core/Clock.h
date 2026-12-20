#pragma once

namespace workshop {

struct Clock {
    double seconds = 0.0;
    void advance(double dt) { seconds += dt; }
};

}  // namespace workshop
