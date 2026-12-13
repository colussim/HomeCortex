// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

struct point { double x, y, z; };
double squared_distance(struct point first, struct point second)
{
    double horizontal = first.x - second.x;
    double vertical = first.y - second.y;
    double depth = first.z - second.z;
    double plane = horizontal * horizontal + vertical * vertical;
    return plane + depth * depth;
}
