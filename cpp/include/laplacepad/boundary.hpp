#pragma once
#include "laplacepad/grid.hpp"
#include "laplacepad/types.hpp"

namespace laplacepad {

// skew_x / skew_y 只平移边载与源项；参考场 exact_at 不平移。
void load_field(Grid& g, FieldKind kind, double skew_x = 0.0,
                double skew_y = 0.0);
double exact_at(FieldKind kind, double x, double y);

}  // namespace laplacepad
