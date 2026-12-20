#pragma once
#include "../../CraneDesk.h"
#include "../../TugLink.h"
namespace harbor {
class CraneModule {
public:
    void process();
private:
    CraneDesk m_desk;
    TugLink m_tug;
};
}
