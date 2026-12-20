#include <workshop/core/Engine.h>
// Unit tests live outside the map (tests/ is excluded).
int main() { workshop::Engine e; e.tick(); return e.frame() == 1 ? 0 : 1; }
