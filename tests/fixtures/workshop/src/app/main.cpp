#include <workshop/core/Engine.h>
#include "../render/Renderer.h"

int main() {
    workshop::Engine engine;
    workshop::Renderer renderer(&engine);
    renderer.frame();
    return 0;
}
