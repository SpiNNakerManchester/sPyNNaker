# Copyright (c) 2026 The University of Manchester
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

from operator import index

import numpy
from numpy import floating, integer, uint16, uint32, uint64
from numpy.typing import NDArray

from spinn_front_end_common.interface.ds import DataType

from spynnaker.pyNN.exceptions import SynapticConfigurationException
from spynnaker.pyNN.spynnaker_types import WeightScales

# Keep in sync with common/synaptic_weight_format.h.
WEIGHT_FORMAT_SHIFT = 16
WEIGHT_MASK = (1 << WEIGHT_FORMAT_SHIFT) - 1
WEIGHT_FORMAT_S1615 = 16
S1615_SCALE = 1 << 15
_MAX_FRACTIONAL_BITS = 15
_U3232_SCALE = 1 << 32


def validate_weight_fractional_bits(value: int) -> int:
    """
    Validate the number of stored fractional bits beyond the ring buffer.

    :param value: Additional fractional bits requested by the user.
    :returns: The validated number of bits.
    """
    bits = index(value)
    if not 0 <= bits <= _MAX_FRACTIONAL_BITS:
        raise ValueError(
            f"weight_fractional_bits must be between 0 and "
            f"{_MAX_FRACTIONAL_BITS}, got {bits}")
    return bits


def encode_weights(
        weights: NDArray[floating], synapse_types: NDArray[integer],
        ring_buffer_scales: WeightScales, fractional_bits: int
        ) -> NDArray[uint16]:
    """
    Encode weight magnitudes for the synaptic row.

    :param weights: The unscaled synaptic weights.
    :param synapse_types: The receptor type for each synapse.
    :param ring_buffer_scales: The ring buffer scale for each receptor.
    :param fractional_bits: Additional fractional bits used in the row.
    :returns: The stored unsigned 16-bit weights.
    """
    scales = numpy.asarray(ring_buffer_scales)[synapse_types]
    if fractional_bits == 0:
        return numpy.rint(numpy.abs(weights) * scales).astype(uint16)

    encoded_scales = numpy.array([
        (DataType.U3232.encode_as_int(float(scale))
         if scale < (1 << 32) else (1 << 64) - 1)
        for scale in ring_buffer_scales], dtype=uint64)
    return _scale_magnitudes(
        weights, encoded_scales[synapse_types], 15 - fractional_bits,
        WEIGHT_MASK).astype(uint16)


def encode_s1615_weights(
        weights: NDArray[floating], neuron_weight_scale: float
        ) -> NDArray[uint32]:
    """
    Encode initial weights in the same format as STDP arithmetic.

    :param weights: Unscaled initial weights.
    :param neuron_weight_scale: The weight scale used by the neuron model.
    :returns: Raw nonnegative S1615 bit patterns in 32-bit words.
    """
    scale = numpy.uint64(DataType.U3232.encode_as_int(neuron_weight_scale))
    return _scale_magnitudes(weights, scale, 0, (1 << 31) - 1).astype(uint32)


def _scale_magnitudes(
        weights: NDArray[floating], scale_units: uint64 | NDArray[uint64],
        shift: int, maximum: int) -> NDArray[uint64]:
    # Match the expander's S1615 inputs and half-up rounding.
    clipped_weights = numpy.clip(
        weights, float(DataType.S1615.min), float(DataType.S1615.max))
    scaled_weights = clipped_weights * S1615_SCALE
    weight_units = numpy.rint(scaled_weights)
    # DataType encodes scalar parameters via their decimal representation.
    # Only inputs at a rounding boundary can disagree with NumPy.
    ties = numpy.flatnonzero(numpy.abs(scaled_weights - weight_units) == 0.5)
    for i in ties:
        weight_units[i] = DataType.S1615.encode_as_int(
            float(clipped_weights[i]))
    magnitude = numpy.abs(weight_units).astype(uint64)

    # Split the product, which can be up to 95 bits, as in the C encoder.
    limb_mask = uint64(_U3232_SCALE - 1)
    limb_shift = uint64(32)
    low = (scale_units & limb_mask) * magnitude
    high = (scale_units >> limb_shift) * magnitude + (low >> limb_shift)
    if shift == 0:
        half = uint64(_U3232_SCALE >> 1)
        encoded = high + ((low & limb_mask) >= half)
    else:
        encoded = (high + uint64(1 << (shift - 1))) >> uint64(shift)
    return numpy.minimum(encoded, uint64(maximum))


def storage_scales(
        ring_buffer_scales: WeightScales, synapse_types: NDArray[integer],
        fractional_bits: int | NDArray[integer]) -> NDArray[floating]:
    """
    Return scales for decoding synaptic rows into their original units.

    :param ring_buffer_scales: The ring buffer scale for each receptor.
    :param synapse_types: The receptor type for each synapse.
    :param fractional_bits: Additional fractional bits in each weight.
    :returns: The scale to apply to each weight in the row.
    """
    return numpy.ldexp(
        numpy.asarray(ring_buffer_scales)[synapse_types], fractional_bits)


def validate_weight_range(
        max_weight: float, ring_buffer_scale: float,
        fractional_bits: int) -> None:
    """
    Check that the connector or learning rule's weight limit will fit.

    :param max_weight: The largest unscaled weight the row should store.
    :param ring_buffer_scale: The ring buffer scale for the receptor.
    :param fractional_bits: Additional fractional bits used in the row.
    """
    if fractional_bits == 0:
        return
    storage_scale = numpy.ldexp(ring_buffer_scale, fractional_bits)
    maximum = WEIGHT_MASK / storage_scale
    if not 0 <= max_weight <= maximum:
        raise SynapticConfigurationException(
            f"Weight {max_weight:g} exceeds {maximum:g} with "
            f"weight_fractional_bits={fractional_bits}. "
            "Choose fewer fractional bits or increase "
            "max_expected_summed_weight on the receiving population.")
