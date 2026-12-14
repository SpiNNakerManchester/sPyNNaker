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

from collections.abc import Iterable
from typing import TYPE_CHECKING

import numpy
from numpy import floating, integer, uint8, uint32
from numpy.typing import NDArray
from pyNN.standardmodels.synapses import StaticSynapse

from spinn_utilities.overrides import overrides

from spinn_front_end_common.interface.ds import DataSpecificationBase
from spinn_front_end_common.utilities.constants import BYTES_PER_WORD

from spynnaker.pyNN.exceptions import SynapticConfigurationException
from spynnaker.pyNN.models.neuron.synapse_dynamics.types import (
    NUMPY_CONNECTORS_DTYPE,
)
from spynnaker.pyNN.spynnaker_types import WeightScales
from spynnaker.pyNN.spynnaker_types import WeightsDelysIn as _InTypes
from spynnaker.pyNN.utilities.utility_calls import get_n_bits

from .abstract_generate_on_machine import (
    AbstractGenerateOnMachine,
    MatrixGeneratorID,
)
from .abstract_static_synapse_dynamics import AbstractStaticSynapseDynamics
from .synapse_dynamics_neuromodulation import SynapseDynamicsNeuromodulation
from .synaptic_weight_format import (
    WEIGHT_FORMAT_SHIFT, WEIGHT_MASK, encode_weights, storage_scales,
    validate_weight_fractional_bits, validate_weight_range,
)

if TYPE_CHECKING:
    from spynnaker.pyNN.models.neural_projections import (
        ProjectionApplicationEdge,
        SynapseInformation,
    )
    from spynnaker.pyNN.models.neuron.synapse_dynamics.types import (
        ConnectionsArray,
    )
    from spynnaker.pyNN.models.neuron.synapse_io import MaxRowInfo

    from .abstract_synapse_dynamics import AbstractSynapseDynamics


class SynapseDynamicsStatic(
        AbstractStaticSynapseDynamics,
        AbstractGenerateOnMachine):
    """
    The dynamics of a synapse that does not change over time.
    """

    __slots__ = [
        # padding to add to a synaptic row for synaptic rewiring
        "__pad_to_length", "__weight_fractional_bits"]

    def __init__(
            self, weight: _InTypes = StaticSynapse.default_parameters[
                'weight'],
            delay: _InTypes = None,
            pad_to_length: int | None = None,
            weight_fractional_bits: int = 0):

        """
        :param weight:
        :param delay: Use ``None`` to get the simulator default minimum delay.
        :param pad_to_length:
        :param weight_fractional_bits:
            Extra fractional bits in the stored 16-bit weight relative to the
            ring buffer (0 to 15). Each extra bit halves the largest
            storable weight.
        """
        super(AbstractStaticSynapseDynamics, self).__init__(
            delay=delay, weight=weight)
        self.__pad_to_length = pad_to_length
        self.__weight_fractional_bits = validate_weight_fractional_bits(
            weight_fractional_bits)

    @overrides(AbstractStaticSynapseDynamics.merge)
    def merge(self, synapse_dynamics: AbstractSynapseDynamics
              ) -> AbstractSynapseDynamics:
        # Neuromodulation shouldn't be used without STDP
        if isinstance(synapse_dynamics, SynapseDynamicsNeuromodulation):
            raise SynapticConfigurationException(
                "Neuromodulation can only be added when an STDP projection"
                " has already been added")

        # We can always override a static synapse dynamics with a more
        # complex model
        return synapse_dynamics

    @overrides(AbstractStaticSynapseDynamics.is_same_as)
    def is_same_as(self, synapse_dynamics: AbstractSynapseDynamics) -> bool:
        return isinstance(synapse_dynamics, SynapseDynamicsStatic)

    @overrides(AbstractStaticSynapseDynamics.get_vertex_executable_suffix)
    def get_vertex_executable_suffix(self) -> str:
        return ""

    @overrides(AbstractStaticSynapseDynamics.
               get_parameters_sdram_usage_in_bytes)
    def get_parameters_sdram_usage_in_bytes(
            self, n_neurons: int, n_synapse_types: int) -> int:
        return 0

    @overrides(AbstractStaticSynapseDynamics.write_parameters)
    def write_parameters(
            self, spec: DataSpecificationBase, region: int,
            global_weight_scale: float,
            synapse_weight_scales: NDArray[floating]) -> None:
        # Nothing to do here
        pass

    @overrides(AbstractStaticSynapseDynamics.validate_weight_storage)
    def validate_weight_storage(
            self, synapse_info: SynapseInformation, ring_buffer_scale: float,
            global_weight_scale: float) -> None:
        if self.__weight_fractional_bits:
            validate_weight_range(self.get_weight_maximum(
                synapse_info.connector, synapse_info), ring_buffer_scale,
                self.__weight_fractional_bits)

    @overrides(
        AbstractStaticSynapseDynamics.get_n_words_for_static_connections)
    def get_n_words_for_static_connections(self, n_connections: int) -> int:
        if (self.__pad_to_length is not None and
                n_connections < self.__pad_to_length):
            n_connections = self.__pad_to_length
        return n_connections

    @overrides(AbstractStaticSynapseDynamics.get_static_synaptic_data)
    def get_static_synaptic_data(
            self, connections: ConnectionsArray,
            connection_row_indices: NDArray[integer], n_rows: int,
            n_synapse_types: int,
            max_n_synapses: int, max_atoms_per_core: int,
            ring_buffer_weight_scales: WeightScales) -> tuple[
                list[NDArray], NDArray]:
        n_neuron_id_bits = get_n_bits(max_atoms_per_core)
        neuron_id_mask = (1 << n_neuron_id_bits) - 1
        n_synapse_type_bits = get_n_bits(n_synapse_types)

        weights = encode_weights(
            connections["weight"], connections["synapse_type"],
            ring_buffer_weight_scales, self.__weight_fractional_bits)

        fixed_fixed = (
            (weights.astype(uint32) << WEIGHT_FORMAT_SHIFT) |
            (connections["delay"].astype(uint32) <<
             (n_neuron_id_bits + n_synapse_type_bits)) |
            (connections["synapse_type"].astype(uint32) << n_neuron_id_bits) |
            (connections["target"] & neuron_id_mask))
        fixed_fixed_rows = self.convert_per_connection_data_to_rows(
            connection_row_indices, n_rows,
            fixed_fixed.view(uint8).reshape((-1, BYTES_PER_WORD)),
            max_n_synapses)
        ff_size = self.get_n_items(fixed_fixed_rows, BYTES_PER_WORD)
        ff_size |= self.__weight_fractional_bits << WEIGHT_FORMAT_SHIFT
        if self.__pad_to_length is not None:
            # Pad the data
            fixed_fixed_rows = self._pad_row(fixed_fixed_rows, BYTES_PER_WORD)
        ff_data = [fixed_row.view(uint32) for fixed_row in fixed_fixed_rows]

        return ff_data, ff_size

    def _pad_row(self, rows: list[NDArray],
                 no_bytes_per_connection: int) -> list[NDArray]:
        assert self.__pad_to_length is not None
        return [
            numpy.concatenate([
                row, numpy.zeros(numpy.clip(
                    no_bytes_per_connection * self.__pad_to_length -
                    row.size, 0, None)).astype(dtype=uint8)]).view(uint8)
            for row in rows]  # Row elements are (individual) bytes

    @overrides(AbstractStaticSynapseDynamics.get_n_static_words_per_row)
    def get_n_static_words_per_row(self, ff_size: NDArray) -> NDArray:
        return ff_size & WEIGHT_MASK

    @overrides(AbstractStaticSynapseDynamics.get_n_synapses_in_rows)
    def get_n_synapses_in_rows(self, ff_size: NDArray) -> NDArray:
        return self.get_n_static_words_per_row(ff_size)

    @overrides(AbstractStaticSynapseDynamics.read_static_synaptic_data)
    def read_static_synaptic_data(
            self, n_synapse_types: int, ff_size: NDArray[integer],
            ff_data: list[NDArray[uint32]], max_atoms_per_core: int,
            ring_buffer_weight_scales: WeightScales) -> ConnectionsArray:
        n_synapse_type_bits = get_n_bits(n_synapse_types)
        n_neuron_id_bits = get_n_bits(max_atoms_per_core)
        neuron_id_mask = (1 << n_neuron_id_bits) - 1

        data = numpy.concatenate(ff_data)
        sizes = self.get_n_static_words_per_row(ff_size).ravel()
        fractional_bits = numpy.repeat(
            (ff_size >> WEIGHT_FORMAT_SHIFT).ravel(), sizes)
        connections = numpy.zeros(data.size, dtype=NUMPY_CONNECTORS_DTYPE)
        connections["source"] = numpy.repeat(numpy.arange(len(sizes)), sizes)
        connections["target"] = data & neuron_id_mask
        connections["weight"] = data >> WEIGHT_FORMAT_SHIFT
        connections["delay"] = (data & WEIGHT_MASK) >> (
            n_neuron_id_bits + n_synapse_type_bits)
        synapse_type = (data >> n_neuron_id_bits) & (
            (1 << n_synapse_type_bits) - 1)
        connections["weight"] /= storage_scales(
            ring_buffer_weight_scales, synapse_type, fractional_bits)
        return connections

    @overrides(AbstractStaticSynapseDynamics.get_parameter_names)
    def get_parameter_names(self) -> Iterable[str]:
        return ('weight', 'delay')

    @overrides(AbstractStaticSynapseDynamics.get_max_synapses)
    def get_max_synapses(self, n_words: int) -> int:
        return n_words

    @property
    @overrides(AbstractGenerateOnMachine.gen_matrix_id)
    def gen_matrix_id(self) -> int:
        return MatrixGeneratorID.STATIC_MATRIX.value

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
        max_delay = vertex.splitter.max_support_delay()
        max_delay_bits = get_n_bits(max_delay)
        return numpy.array([
            synaptic_matrix_offset, delayed_matrix_offset,
            max_row_info.undelayed_max_words, max_row_info.delayed_max_words,
            synapse_info.synapse_type, n_synapse_type_bits,
            n_synapse_index_bits, app_edge.n_delay_stages + 1,
            max_delay,
            max_delay_bits |
            (self.__weight_fractional_bits << WEIGHT_FORMAT_SHIFT),
            app_edge.pre_vertex.n_atoms,
            max_pre_atoms_per_core],
            dtype=uint32)

    @property
    @overrides(AbstractGenerateOnMachine.
               gen_matrix_params_size_in_bytes)
    def gen_matrix_params_size_in_bytes(self) -> int:
        return 12 * BYTES_PER_WORD

    @property
    @overrides(AbstractStaticSynapseDynamics.changes_during_run)
    def changes_during_run(self) -> bool:
        return False

    @property
    @overrides(AbstractStaticSynapseDynamics.pad_to_length)
    def pad_to_length(self) -> int | None:
        return self.__pad_to_length

    @property
    def weight_fractional_bits(self) -> int:
        """The additional precision in the stored weight."""
        return self.__weight_fractional_bits

    @property
    @overrides(AbstractStaticSynapseDynamics.is_combined_core_capable)
    def is_combined_core_capable(self) -> bool:
        return True

    @property
    @overrides(AbstractStaticSynapseDynamics.is_split_core_capable)
    def is_split_core_capable(self) -> bool:
        return True

    @property
    @overrides(AbstractStaticSynapseDynamics.synapses_per_second)
    def synapses_per_second(self) -> int:
        # From Synapse-Centric Mapping of Cortical Models to the SpiNNaker
        # Neuromorphic Architecture
        return 13000000
