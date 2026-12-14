# Copyright (c) 2015 The University of Manchester
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     https://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
from __future__ import annotations

import math
from collections.abc import Iterable
from operator import index
from typing import TYPE_CHECKING

import numpy
from numpy import floating, integer, uint8, uint16, uint32
from numpy.typing import NDArray
from pyNN.standardmodels.synapses import StaticSynapse

from spinn_utilities.overrides import overrides

from spinn_front_end_common.interface.ds import DataSpecificationBase, DataType
from spinn_front_end_common.utilities.constants import (
    BYTES_PER_SHORT,
    BYTES_PER_WORD,
)

from spynnaker.pyNN.data.spynnaker_data_view import SpynnakerDataView
from spynnaker.pyNN.exceptions import (
    InvalidParameterType,
    SynapticConfigurationException,
)
from spynnaker.pyNN.models.neural_projections.connectors. \
    abstract_connector import AbstractConnector
from spynnaker.pyNN.models.neuron.plasticity.stdp.weight_dependence.\
    abstract_has_a_plus_a_minus import AbstractHasAPlusAMinus
from spynnaker.pyNN.models.neuron.synapse_dynamics.types import (
    NUMPY_CONNECTORS_DTYPE,
)
from spynnaker.pyNN.spynnaker_types import Weights, WeightScales
from spynnaker.pyNN.spynnaker_types import WeightsDelysIn as _In_Types
from spynnaker.pyNN.utilities.utility_calls import get_n_bits

from .abstract_generate_on_machine import (
    AbstractGenerateOnMachine,
    MatrixGeneratorID,
)
from .abstract_plastic_synapse_dynamics import AbstractPlasticSynapseDynamics
from .abstract_synapse_dynamics_structural import (
    AbstractSynapseDynamicsStructural,
)
from .synapse_dynamics_neuromodulation import SynapseDynamicsNeuromodulation
from .synapse_dynamics_weight_changable import SynapseDynamicsWeightChangable
from .synapse_dynamics_weight_changer import SynapseDynamicsWeightChanger
from .synaptic_weight_format import (
    S1615_SCALE, WEIGHT_FORMAT_S1615, WEIGHT_FORMAT_SHIFT, WEIGHT_MASK,
    encode_s1615_weights, encode_weights, storage_scales,
    validate_weight_fractional_bits, validate_weight_range,
)

if TYPE_CHECKING:
    from spynnaker.pyNN.models.neural_projections import (
        ProjectionApplicationEdge,
        SynapseInformation,
    )
    from spynnaker.pyNN.models.neuron.plasticity.stdp.timing_dependence.\
        abstract_timing_dependence import AbstractTimingDependence
    from spynnaker.pyNN.models.neuron.plasticity.stdp.weight_dependence.\
        abstract_weight_dependence import AbstractWeightDependence
    from spynnaker.pyNN.models.neuron.synapse_dynamics.types import (
        ConnectionsArray,
    )
    from spynnaker.pyNN.models.neuron.synapse_io import MaxRowInfo

    from .abstract_synapse_dynamics import AbstractSynapseDynamics

# How large are the time-stamps stored with each event
TIME_STAMP_BYTES = BYTES_PER_WORD

# The targets of neuromodulation
NEUROMODULATION_TARGETS = {
    "reward": 0,
    "punishment": 1
}


class SynapseDynamicsSTDP(
        AbstractPlasticSynapseDynamics,
        AbstractGenerateOnMachine):
    """
    The dynamics of a synapse that changes over time using a
    Spike Timing Dependent Plasticity (STDP) rule.
    """

    __slots__ = (
        # Whether to use back-propagation delay or not
        "__backprop_delay",
        # Fraction of delay that is dendritic (instead of axonal or synaptic)
        "__dendritic_delay_fraction",
        # The neuromodulation instance if enabled
        "__neuromodulation",
        # padding to add to a synaptic row for synaptic rewiring
        "__pad_to_length",
        # timing dependence to use for the STDP rule
        "__timing_dependence",
        # weight dependence to use for the STDP rule
        "__weight_dependence",
        "__weight_fractional_bits",
        "__weight_storage_bits",
    )

    def __init__(
            self, timing_dependence: AbstractTimingDependence,
            weight_dependence: AbstractWeightDependence,
            voltage_dependence: None = None,
            dendritic_delay_fraction: float = 1.0,
            weight: _In_Types = StaticSynapse.default_parameters['weight'],
            delay: _In_Types = None, pad_to_length: int | None = None,
            backprop_delay: bool = True, weight_fractional_bits: int = 0,
            weight_storage_bits: int = 16):
        """
        :param timing_dependence:
        :param weight_dependence:
        :param voltage_dependence: not supported
        :param dendritic_delay_fraction: must be 1.0!
        :param weight:
        :param delay: Use ``None`` to get the simulator default minimum delay.
        :param pad_to_length:
        :param backprop_delay:
        :param weight_fractional_bits:
            Extra fractional bits in the stored 16-bit weight relative to the
            ring buffer (0 to 15). Must be the same for all STDP onto a
            population. Limited by the range of weights and by the precision
            of S1615 plasticity arithmetic. Requires nonnegative weight
            limits and is unsupported with structural plasticity.
        :param weight_storage_bits:
            Use 16 for compact weights (the default) or 32 to store the
            full S1615 weight used by STDP. The ring buffer stays 16-bit.
            The 32-bit format supports pair-based additive STDP with
            nonnegative weight limits and sets the precision automatically.
        """
        if timing_dependence is None or weight_dependence is None:
            raise NotImplementedError(
                "Both timing_dependence and weight_dependence must be "
                "specified")
        if voltage_dependence is not None:
            raise NotImplementedError(
                "Voltage dependence has not been implemented")
        if float(dendritic_delay_fraction) != 1.0:
            raise NotImplementedError("All delays must be dendritic!")

        fractional_bits = validate_weight_fractional_bits(
            weight_fractional_bits)
        storage_bits = index(weight_storage_bits)
        if storage_bits not in (16, 32):
            raise ValueError("weight_storage_bits must be 16 or 32")
        if storage_bits == 32 and fractional_bits:
            raise ValueError(
                "weight_fractional_bits only applies to 16-bit storage")

        if storage_bits == 32 and (
                timing_dependence.vertex_executable_suffix != "pair" or
                weight_dependence.vertex_executable_suffix != "additive"):
            raise SynapticConfigurationException(
                "32-bit weights require pair-based additive STDP")

        super().__init__(delay=delay, weight=weight)
        self.__timing_dependence = timing_dependence
        self.__weight_dependence = weight_dependence
        self.__dendritic_delay_fraction = 1.0
        self.__pad_to_length = pad_to_length
        self.__backprop_delay = backprop_delay
        self.__weight_fractional_bits = fractional_bits
        self.__weight_storage_bits = storage_bits
        self.__neuromodulation: SynapseDynamicsNeuromodulation | None = None

        # Some weight rules use the timing rule's learning rates.
        if isinstance(weight_dependence, AbstractHasAPlusAMinus):
            weight_dependence.set_a_plus_a_minus(
                timing_dependence.A_plus, timing_dependence.A_minus)

    def _merge_neuromodulation(
            self, neuromodulation: SynapseDynamicsNeuromodulation) -> None:
        if self.has_extra_weight_precision:
            raise SynapticConfigurationException(
                "Extra STDP weight precision is not supported with "
                "neuromodulation")
        if self.__neuromodulation is None:
            self.__neuromodulation = neuromodulation
        elif not self.__neuromodulation.is_neuromodulation_same_as(
                neuromodulation):
            raise SynapticConfigurationException(
                "Neuromodulation must match exactly when using multiple"
                " edges to the same Population")

    @overrides(AbstractPlasticSynapseDynamics.merge)
    def merge(self, synapse_dynamics: AbstractSynapseDynamics
              ) -> AbstractSynapseDynamics:
        # If dynamics is Neuromodulation, merge with other neuromodulation,
        # and then return ourselves, as neuromodulation can't be used by
        # itself
        if isinstance(synapse_dynamics, SynapseDynamicsNeuromodulation):
            self._merge_neuromodulation(synapse_dynamics)
            return self

        if isinstance(synapse_dynamics, (SynapseDynamicsWeightChangable,
                                         SynapseDynamicsWeightChanger)):
            raise SynapticConfigurationException(
                "Weight Changer and STDP are not currently compatible")

        # If dynamics is STDP, test if same as
        if isinstance(synapse_dynamics, SynapseDynamicsSTDP):
            if not self.is_same_as(synapse_dynamics):
                raise SynapticConfigurationException(
                    "Synapse dynamics must match exactly when using multiple"
                    " edges to the same population")

            if self.__neuromodulation is not None:
                # pylint: disable=protected-access
                synapse_dynamics._merge_neuromodulation(self.__neuromodulation)

            # If STDP part matches, return the other, as it might also be
            # structural
            return synapse_dynamics

        # If dynamics is structural but not STDP (as here), merge
        # NOTE: Import here as otherwise we get a circular dependency
        # pylint: disable=import-outside-toplevel
        from .synapse_dynamics_structural_stdp import (
            SynapseDynamicsStructuralSTDP,
        )
        if isinstance(synapse_dynamics, AbstractSynapseDynamicsStructural):
            if self.has_extra_weight_precision:
                raise SynapticConfigurationException(
                    "Extra STDP weight precision is not supported with"
                    " structural plasticity")
            return SynapseDynamicsStructuralSTDP(
                synapse_dynamics.partner_selection, synapse_dynamics.formation,
                synapse_dynamics.elimination,
                self.timing_dependence, self.weight_dependence,
                # voltage dependence is not supported
                None, self.dendritic_delay_fraction,
                synapse_dynamics.f_rew, synapse_dynamics.initial_weight,
                synapse_dynamics.initial_delay, synapse_dynamics.s_max,
                seed=synapse_dynamics.seed,
                backprop_delay=self.backprop_delay)

        # Otherwise, it is static or neuromodulation, so return ourselves
        return self

    @overrides(AbstractPlasticSynapseDynamics.get_value)
    def get_value(self, key: str) -> float:
        for obj in [self.__timing_dependence, self.__weight_dependence, self]:
            if hasattr(obj, key):
                return getattr(obj, key)
        raise InvalidParameterType(
            f"Type {type(self)} does not have parameter {key}")

    @overrides(AbstractPlasticSynapseDynamics.set_value)
    def set_value(self, key: str, value: float) -> None:
        for obj in [self.__timing_dependence, self.__weight_dependence, self]:
            if hasattr(obj, key):
                setattr(obj, key, value)
                SpynnakerDataView.set_requires_mapping()
                return
        raise InvalidParameterType(
            f"Type {type(self)} does not have parameter {key}")

    @property
    def weight_dependence(self) -> AbstractWeightDependence:
        """
        The Weight Dependence component of the synapse dynamics.
        """
        return self.__weight_dependence

    @property
    def timing_dependence(self) -> AbstractTimingDependence:
        """
        timing dependence to use for the STDP rule
        """
        return self.__timing_dependence

    @property
    def dendritic_delay_fraction(self) -> float:
        """
        Settable.
        """
        return self.__dendritic_delay_fraction

    @dendritic_delay_fraction.setter
    def dendritic_delay_fraction(self, new_value: float) -> None:
        self.__dendritic_delay_fraction = new_value

    @property
    def backprop_delay(self) -> bool:
        """
        Settable.
        """
        return self.__backprop_delay

    @backprop_delay.setter
    def backprop_delay(self, backprop_delay: bool) -> None:
        self.__backprop_delay = bool(backprop_delay)

    @property
    def weight_fractional_bits(self) -> int:
        """The additional precision in the stored weight."""
        return self.__weight_fractional_bits

    @property
    def weight_storage_bits(self) -> int:
        """The number of bits used to store each weight in the synaptic row."""
        return self.__weight_storage_bits

    @property
    def has_extra_weight_precision(self) -> bool:
        """Whether the synaptic weight format differs from the ring buffer."""
        return self.__weight_storage_bits == 32 or bool(
            self.__weight_fractional_bits)

    @property
    def __weight_format(self) -> int:
        return (WEIGHT_FORMAT_S1615 if self.__weight_storage_bits == 32
                else self.__weight_fractional_bits)

    @property
    def neuromodulation(self) -> SynapseDynamicsNeuromodulation | None:
        """
        Synapses that target a neuromodulation receptor.
        """
        return self.__neuromodulation

    @overrides(AbstractPlasticSynapseDynamics.is_same_as)
    def is_same_as(self, synapse_dynamics: AbstractSynapseDynamics) -> bool:
        if not isinstance(synapse_dynamics, SynapseDynamicsSTDP):
            return False
        return (
            self.__timing_dependence.is_same_as(
                synapse_dynamics.timing_dependence) and
            self.__weight_dependence.is_same_as(
                synapse_dynamics.weight_dependence) and
            (self.__weight_storage_bits ==
             synapse_dynamics.weight_storage_bits) and
            (self.__weight_fractional_bits ==
             synapse_dynamics.weight_fractional_bits) and
            (self.__dendritic_delay_fraction ==
             synapse_dynamics.dendritic_delay_fraction))

    def get_vertex_executable_suffix(self) -> str:
        """
        :returns:
           An executable suffix based on timing, weights and neuromodulation
        """
        # Get the suffix values for timing and weight dependence
        timing_suffix = self.__timing_dependence.vertex_executable_suffix
        weight_suffix = self.__weight_dependence.vertex_executable_suffix

        if self.__neuromodulation:
            name = (
                "_stdp_" +
                self.__neuromodulation.get_vertex_executable_suffix())
        else:
            name = "_stdp_mad_"
        name += timing_suffix + "_" + weight_suffix
        if self.__weight_storage_bits == 32:
            name += "_s1615_weights"
        return name

    def get_parameters_sdram_usage_in_bytes(
            self, n_neurons: int, n_synapse_types: int) -> int:
        """
        :param n_neurons:
        :param n_synapse_types:
        :returns: SDRAM size in bytes of parameter data
        """
        # 32-bits for back-prop delay
        size = BYTES_PER_WORD
        size += self.__timing_dependence.get_parameters_sdram_usage_in_bytes()
        size += self.__weight_dependence.get_parameters_sdram_usage_in_bytes(
            n_synapse_types, self.__timing_dependence.n_weight_terms)
        if self.__neuromodulation:
            size += self.__neuromodulation.get_parameters_sdram_usage_in_bytes(
                n_neurons, n_synapse_types)
        return size

    @overrides(AbstractPlasticSynapseDynamics.write_parameters)
    def write_parameters(
            self, spec: DataSpecificationBase, region: int,
            global_weight_scale: float,
            synapse_weight_scales: NDArray[floating]) -> None:
        spec.comment("Writing Plastic Parameters")

        # Switch focus to the region:
        spec.switch_write_focus(region)

        weight_format = self.__weight_format << WEIGHT_FORMAT_SHIFT
        spec.write_value(weight_format | int(self.__backprop_delay))

        # Write timing dependence parameters to region
        self.__timing_dependence.write_parameters(
            spec, global_weight_scale, synapse_weight_scales)

        # Write weight dependence information to region
        self.__weight_dependence.write_parameters(
            spec, global_weight_scale, synapse_weight_scales,
            self.__timing_dependence.n_weight_terms)

        if self.__neuromodulation:
            self.__neuromodulation.write_parameters(
                spec, region, global_weight_scale, synapse_weight_scales)

    @property
    def _n_header_bytes(self) -> int:
        # The header contains a single timestamp and pre-trace
        n_bytes = (
            TIME_STAMP_BYTES + self.__timing_dependence.pre_trace_n_bytes)

        # The actual number of bytes is in a word-aligned struct, so work out
        # the number of bytes as a number of words
        return math.ceil(float(n_bytes) / BYTES_PER_WORD) * BYTES_PER_WORD

    def __plastic_weight_layout(self) -> tuple[int, int]:
        """Get the connection stride and weight offset, in halfwords."""
        structure = self.__timing_dependence.synaptic_structure
        stride = structure.get_n_half_words_per_connection()
        offset = structure.get_weight_half_word()
        weight_halfwords = self.__weight_storage_bits // 16
        if weight_halfwords == 2:
            # Widen the weight and account for C struct alignment. The
            # timing rules place either no state or one halfword after it.
            stride = (stride + 2) & ~1
        if self.__neuromodulation:
            # Rewarded synapses store the actual weight before eligibility.
            return stride + weight_halfwords, 0
        return stride, offset

    def __get_n_connections(
            self, n_connections: int, check_length_padded: bool = True) -> int:
        if self.__pad_to_length is not None and check_length_padded:
            n_connections = max(n_connections, self.__pad_to_length)
        if n_connections == 0:
            return 0
        # 2 == two half words per word
        fp_size_words = (
            n_connections // 2 if n_connections % 2 == 0
            else (n_connections + 1) // 2)
        stride, _ = self.__plastic_weight_layout()
        pp_size_bytes = (self._n_header_bytes +
                         stride * BYTES_PER_SHORT * n_connections)
        pp_size_words = math.ceil(float(pp_size_bytes) / BYTES_PER_WORD)

        return fp_size_words + pp_size_words

    @overrides(AbstractPlasticSynapseDynamics.
               get_n_words_for_plastic_connections)
    def get_n_words_for_plastic_connections(self, n_connections: int) -> int:
        """
        :param n_connections:
        """
        return self.__get_n_connections(n_connections)

    @overrides(AbstractPlasticSynapseDynamics.get_plastic_synaptic_data)
    def get_plastic_synaptic_data(
            self, connections: ConnectionsArray,
            connection_row_indices: NDArray[integer], n_rows: int,
            n_synapse_types: int,
            max_n_synapses: int, max_atoms_per_core: int,
            ring_buffer_weight_scales: WeightScales,
            global_weight_scale: float = 1.0) -> tuple[
                list[NDArray[uint32]], list[NDArray[uint32]],
                NDArray[uint32], NDArray[uint32]]:
        n_synapse_type_bits = get_n_bits(n_synapse_types)
        n_neuron_id_bits = get_n_bits(max_atoms_per_core)
        neuron_id_mask = (1 << n_neuron_id_bits) - 1

        # Get the fixed data
        fixed_plastic = (
            (connections["delay"].astype(uint16) <<
             (n_neuron_id_bits + n_synapse_type_bits)) |
            (connections["synapse_type"].astype(uint16)
             << n_neuron_id_bits) |
            (connections["target"].astype(uint16) & neuron_id_mask))
        fixed_plastic_rows = self.convert_per_connection_data_to_rows(
            connection_row_indices, n_rows,
            fixed_plastic.view(dtype=uint8).reshape((-1, 2)),
            max_n_synapses)
        fp_size = self.get_n_items(fixed_plastic_rows, BYTES_PER_SHORT)
        if self.__pad_to_length is not None:
            # Pad the data
            fixed_plastic_rows = self._pad_row(
                fixed_plastic_rows, BYTES_PER_SHORT)
        fp_data = self.get_words(fixed_plastic_rows)

        # Get the plastic data by inserting the weight into the half-word
        # specified by the synapse structure
        n_half_words, half_word = self.__plastic_weight_layout()
        plastic_plastic = numpy.zeros(
            (len(connections), n_half_words), dtype=uint16)
        if self.__weight_storage_bits == 32:
            weights32 = encode_s1615_weights(
                connections["weight"], global_weight_scale)
            plastic_plastic[:, half_word] = weights32 & WEIGHT_MASK
            plastic_plastic[:, half_word + 1] = weights32 >> 16
        else:
            plastic_plastic[:, half_word] = encode_weights(
                connections["weight"], connections["synapse_type"],
                ring_buffer_weight_scales, self.__weight_fractional_bits)

        # Convert the plastic data into groups of bytes per connection and
        # then into rows
        plastic_plastic_bytes = plastic_plastic.view(dtype=uint8).reshape(
            (-1, n_half_words * BYTES_PER_SHORT))
        plastic_plastic_row_data = self.convert_per_connection_data_to_rows(
            connection_row_indices, n_rows, plastic_plastic_bytes,
            max_n_synapses)

        # pp_size = fp_size in words => fp_size * no_bytes / 4 (bytes)
        if self.__pad_to_length is not None:
            # Pad the data
            plastic_plastic_row_data = self._pad_row(
                plastic_plastic_row_data, n_half_words * BYTES_PER_SHORT)
        plastic_headers = numpy.zeros(
            (n_rows, self._n_header_bytes), dtype=uint8)
        plastic_plastic_rows = [
            numpy.concatenate((
                plastic_headers[i], plastic_plastic_row_data[i]))
            for i in range(n_rows)]
        pp_size = self.get_n_items(plastic_plastic_rows, BYTES_PER_WORD)
        pp_data = self.get_words(plastic_plastic_rows)

        return fp_data, pp_data, fp_size, pp_size

    def _pad_row(self, rows: list[NDArray],
                 no_bytes_per_connection: int) -> list[NDArray]:
        pad_len = self.__pad_to_length or 1
        # Row elements are (individual) bytes
        return [
            numpy.concatenate((
                row, numpy.zeros(
                    numpy.clip(
                        no_bytes_per_connection * pad_len - row.size,
                        0, None)).astype(dtype=uint8))
                ).view(dtype=uint8)
            for row in rows]

    @overrides(
        AbstractPlasticSynapseDynamics.get_n_plastic_plastic_words_per_row)
    def get_n_plastic_plastic_words_per_row(
            self, pp_size: NDArray[uint32]) -> NDArray[integer]:
        # pp_size is in words, so return
        return pp_size

    @overrides(
        AbstractPlasticSynapseDynamics.get_n_fixed_plastic_words_per_row)
    def get_n_fixed_plastic_words_per_row(
            self, fp_size: NDArray[uint32]) -> NDArray[integer]:
        # fp_size is in half-words
        return numpy.ceil(fp_size / 2.0).astype(dtype=uint32)

    @overrides(AbstractPlasticSynapseDynamics.get_n_synapses_in_rows)
    def get_n_synapses_in_rows(self, pp_size: NDArray[uint32],
                               fp_size: NDArray[uint32]) -> NDArray[integer]:
        # Each fixed-plastic synapse is a half-word and fp_size is in half
        # words so just return it
        return fp_size

    @overrides(AbstractPlasticSynapseDynamics.read_plastic_synaptic_data)
    def read_plastic_synaptic_data(
            self, n_synapse_types: int, pp_size: NDArray[uint32],
            pp_data: list[NDArray[uint32]], fp_size: NDArray[uint32],
            fp_data: list[NDArray[uint32]], max_atoms_per_core: int,
            ring_buffer_weight_scales: WeightScales,
            global_weight_scale: float = 1.0) -> ConnectionsArray:
        n_rows = len(fp_size)

        n_synapse_type_bits = get_n_bits(n_synapse_types)
        n_neuron_id_bits = get_n_bits(max_atoms_per_core)
        neuron_id_mask = (1 << n_neuron_id_bits) - 1

        data_fixed = numpy.concatenate([
            fp_data[i].view(dtype=uint16)[0:fp_size[i]]
            for i in range(n_rows)])
        pp_without_headers = [
            row.view(dtype=uint8)[self._n_header_bytes:] for row in pp_data]
        n_half_words, half_word = self.__plastic_weight_layout()
        n_weight_half_words = self.__weight_storage_bits // 16
        weight_slice = slice(half_word, half_word + n_weight_half_words)
        weight_words = numpy.concatenate([
            pp[:size * n_half_words * BYTES_PER_SHORT].view(uint16).reshape(
                (-1, n_half_words))[:, weight_slice]
            for pp, size in zip(pp_without_headers, fp_size)])

        connections = numpy.zeros(
            data_fixed.size, dtype=NUMPY_CONNECTORS_DTYPE)
        connections["source"] = numpy.concatenate(
            [numpy.repeat(i, fp_size[i]) for i in range(len(fp_size))])
        connections["target"] = data_fixed & neuron_id_mask
        connections["delay"] = data_fixed >> (
            n_neuron_id_bits + n_synapse_type_bits)
        synapse_type = (data_fixed >> n_neuron_id_bits) & (
            (1 << n_synapse_type_bits) - 1)
        if self.__weight_storage_bits == 32:
            raw = (weight_words[:, 0].astype(uint32) |
                   (weight_words[:, 1].astype(uint32) << 16))
            connections["weight"] = raw.view(numpy.int32) / (
                S1615_SCALE * global_weight_scale)
        else:
            connections["weight"] = weight_words[:, 0] / storage_scales(
                ring_buffer_weight_scales, synapse_type,
                self.__weight_fractional_bits)
        return connections

    @overrides(AbstractPlasticSynapseDynamics.get_weight_mean)
    def get_weight_mean(self, connector: AbstractConnector,
                        synapse_info: SynapseInformation) -> float:
        # Because the weights could all be changed to the maximum, the mean
        # has to be given as the maximum for scaling
        return self.get_weight_maximum(connector, synapse_info)

    @overrides(AbstractPlasticSynapseDynamics.get_weight_variance)
    def get_weight_variance(
           self, connector: AbstractConnector, weights: Weights,
            synapse_info: SynapseInformation) -> float:
        # Because the weights could all be changed to the maximum, the variance
        # has to be given as no variance
        return 0.0

    @overrides(AbstractPlasticSynapseDynamics.get_weight_maximum)
    def get_weight_maximum(self, connector: AbstractConnector,
                           synapse_info: SynapseInformation) -> float:
        w_max = super().get_weight_maximum(connector, synapse_info)
        # The maximum weight is the largest that it could be set to from
        # the weight dependence
        return max(w_max, self.__weight_dependence.weight_maximum)

    @overrides(AbstractPlasticSynapseDynamics.validate_weight_storage)
    def validate_weight_storage(
            self, synapse_info: SynapseInformation, ring_buffer_scale: float,
            global_weight_scale: float) -> None:
        fractional_bits = self.__weight_fractional_bits
        if not self.has_extra_weight_precision:
            return
        if getattr(self.__weight_dependence, "w_min", 0.0) < 0:
            raise SynapticConfigurationException(
                "Extra STDP weight precision requires nonnegative weight "
                "limits")
        if self.__weight_storage_bits == 32:
            initial = abs(super().get_weight_maximum(
                synapse_info.connector, synapse_info))
            maximum = max(initial, self.__weight_dependence.weight_maximum)
            if (not 0 <= initial <= float(DataType.S1615.max) or
                    not 0 <= maximum * global_weight_scale <=
                    float(DataType.S1615.max)):
                raise SynapticConfigurationException(
                    "The initial weight or STDP weight limit exceeds "
                    "the available S1615 range for this neuron model")
            return
        if math.ldexp(ring_buffer_scale, fractional_bits - 15) > (
                global_weight_scale):
            raise SynapticConfigurationException(
                f"weight_fractional_bits={fractional_bits} is finer than "
                "S1615 STDP arithmetic for this receptor. Choose fewer bits "
                "or increase max_expected_summed_weight on the receiving "
                "population.")

        maximum = self.get_weight_maximum(synapse_info.connector, synapse_info)
        validate_weight_range(maximum, ring_buffer_scale, fractional_bits)

    @overrides(AbstractPlasticSynapseDynamics.get_parameter_names)
    def get_parameter_names(self) -> Iterable[str]:
        yield 'weight'
        yield 'delay'
        yield from self.__timing_dependence.get_parameter_names()
        yield from self.__weight_dependence.get_parameter_names()

    @overrides(AbstractPlasticSynapseDynamics.get_max_synapses)
    def get_max_synapses(self, n_words: int) -> int:
        # Subtract the header size that will always exist
        n_header_words = self._n_header_bytes // BYTES_PER_WORD
        n_words_space = n_words - n_header_words

        # Get plastic plastic size per connection
        stride, _ = self.__plastic_weight_layout()
        bytes_per_pp = stride * BYTES_PER_SHORT

        # The fixed plastic size per connection is 2 bytes
        bytes_per_fp = BYTES_PER_SHORT

        # Maximum possible connections, ignoring word alignment
        n_connections = (n_words_space * BYTES_PER_WORD) // (
            bytes_per_pp + bytes_per_fp)

        check_length_padded = False

        # Reduce until correct
        while (self.__get_n_connections(n_connections, check_length_padded) >
               n_words):
            n_connections -= 1

        return n_connections

    @property
    @overrides(AbstractGenerateOnMachine.gen_matrix_id)
    def gen_matrix_id(self) -> int:
        return MatrixGeneratorID.STDP_MATRIX.value

    @overrides(AbstractGenerateOnMachine.gen_matrix_params)
    def gen_matrix_params(
            self, synaptic_matrix_offset: int, delayed_matrix_offset: int,
            app_edge: ProjectionApplicationEdge,
            synapse_info: SynapseInformation, max_row_info: MaxRowInfo,
            max_pre_atoms_per_core: int, max_post_atoms_per_core: int
            ) -> NDArray[uint32]:
        vertex = app_edge.post_vertex
        n_synapse_type_bits = get_n_bits(
            vertex.neuron_impl.get_n_synapse_types())
        n_synapse_index_bits = get_n_bits(max_post_atoms_per_core)
        max_delay = app_edge.post_vertex.splitter.max_support_delay()
        max_delay_bits = get_n_bits(max_delay)
        n_half_words, half_word = self.__plastic_weight_layout()
        write_row_number_to_header = 0
        row_offset = 0
        params = [
            synaptic_matrix_offset, delayed_matrix_offset,
            max_row_info.undelayed_max_n_synapses,
            max_row_info.delayed_max_n_synapses,
            max_row_info.undelayed_max_words, max_row_info.delayed_max_words,
            synapse_info.synapse_type, n_synapse_type_bits,
            n_synapse_index_bits, app_edge.n_delay_stages + 1,
            max_delay, max_delay_bits, app_edge.pre_vertex.n_atoms,
            max_pre_atoms_per_core, self._n_header_bytes // BYTES_PER_SHORT,
            n_half_words,
            half_word | (self.__weight_format << WEIGHT_FORMAT_SHIFT),
            write_row_number_to_header, row_offset]
        if self.__weight_storage_bits == 32:
            scale = DataType.U3232.encode_as_int(vertex.weight_scale)
            params.extend((scale & 0xFFFFFFFF, scale >> 32))
        return numpy.array(params, dtype=uint32)

    @property
    @overrides(AbstractGenerateOnMachine.gen_matrix_params_size_in_bytes)
    def gen_matrix_params_size_in_bytes(self) -> int:
        n_words = 21 if self.__weight_storage_bits == 32 else 19
        return n_words * BYTES_PER_WORD

    @property
    @overrides(AbstractPlasticSynapseDynamics.changes_during_run)
    def changes_during_run(self) -> bool:
        return True

    @property
    @overrides(AbstractPlasticSynapseDynamics.is_combined_core_capable)
    def is_combined_core_capable(self) -> bool:
        return self.__neuromodulation is None

    @property
    @overrides(AbstractPlasticSynapseDynamics.is_split_core_capable)
    def is_split_core_capable(self) -> bool:
        return True

    @property
    @overrides(AbstractPlasticSynapseDynamics.pad_to_length)
    def pad_to_length(self) -> int | None:
        return self.__pad_to_length

    @property
    @overrides(AbstractPlasticSynapseDynamics.synapses_per_second)
    def synapses_per_second(self) -> int:
        # From Synapse-Centric Mapping of Cortical Models to the SpiNNaker
        # Neuromorphic Architecture
        return 1400000
