/*
 * Copyright (c) 2013 The University of Manchester
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     https://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

#ifndef SYNAPTIC_WEIGHT_FORMAT_H
#define SYNAPTIC_WEIGHT_FORMAT_H

#include <stdint.h>

// The upper halfword carries the format in row counts and generator fields.
#define WEIGHT_FORMAT_SHIFT 16
#define WEIGHT_PAYLOAD_MASK UINT32_C(0xffff)
#define WEIGHT_FORMAT_S1615 16

// The compact format cannot overflow a 16-bit ring value during rounding.
static inline uint16_t synaptic_weight16_for_ring(
        uint16_t weight, uint32_t fractional_bits) {
    uint32_t half = (UINT32_C(1) << fractional_bits) >> 1;
    return ((uint32_t) weight + half) >> fractional_bits;
}

// Convert a nonnegative stored weight to ring-buffer units.
static inline uint32_t synaptic_weight_for_ring(
        uint32_t weight, uint32_t fractional_bits) {
    if (fractional_bits == 0) {
        return weight;
    }
    uint32_t rounded = (weight >> fractional_bits) +
            ((weight >> (fractional_bits - 1)) & 1);
    return rounded > UINT16_MAX ? UINT16_MAX : rounded;
}

// Multiply the magnitude of an S1615 weight by an unsigned U3232 scale.
// Splitting the scale into limbs avoids an intermediate wider than 64 bits.
static inline uint32_t synaptic_weight_encode(
        int32_t weight, uint64_t scale, uint32_t shift, uint32_t maximum) {
    uint32_t magnitude = weight < 0 ? 0U - (uint32_t) weight : (uint32_t) weight;
    uint64_t low = (uint64_t) (uint32_t) scale * magnitude;
    uint64_t high = (scale >> 32) * magnitude + (low >> 32);
    uint64_t rounded;
    if (shift == 0) {
        rounded = high + (((uint32_t) low) >> 31);
    } else {
        rounded = (high + (UINT64_C(1) << (shift - 1))) >> shift;
    }
    return rounded > maximum ? maximum : (uint32_t) rounded;
}

#endif
