// Author: Emmanuel COLUSSI
// Copyright (c) 2026 Emmanuel COLUSSI
// SPDX-License-Identifier: MIT

int accumulate_values(const int *values, int count)
{
    int result = 0;
    for (int index = 0; index < count; ++index)
    {
        int current = values[index];
        if (current > 12)
            result += current * 3;
        else
            result -= current + 7;
        result ^= index * 11;
    }
    return result;
}
