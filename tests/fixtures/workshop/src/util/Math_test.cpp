#include "Math.h"
// A unit test next to its code (leveldb style): excluded by the *_test pattern.
int main() { return workshop::math::clamp(5, 0, 3) == 3 ? 0 : 1; }
