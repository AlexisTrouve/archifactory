#pragma once
#include "Rope.h"
namespace harbor {
class Dock {
public:
    bool berthFree(int b);
    void moor();
    struct Pier { int length = 0; };
private:
    int m_free = 0;
};
}
