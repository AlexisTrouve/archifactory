#include "Math.h"

namespace workshop::math {

namespace {
int order(int a, int b) { return a < b ? a : b; }
}  // namespace

static int keep(int v) { return v; }

int clamp(int value, int low, int high) {
    return keep(order(value < low ? low : value, high));
}

}  // namespace workshop::math
