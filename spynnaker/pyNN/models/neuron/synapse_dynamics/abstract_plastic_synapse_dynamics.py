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

from numpy import integer, uint32
from numpy.typing import NDArray

from spinn_utilities.abstract_base import AbstractBase, abstractmethod

from spynnaker.pyNN.models.neuron.synapse_dynamics.types import (
    ConnectionsArray,
)
from spynnaker.pyNN.spynnaker_types import WeightScales

from .abstract_sdram_synapse_dynamics import AbstractSDRAMSynapseDynamics


class AbstractPlasticSynapseDynamics(
        AbstractSDRAMSynapseDynamics, metaclass=AbstractBase):
    """
    Synapses which change over time.
    """

    __slots__ = ()

    @abstractmethod
    def get_n_words_for_plastic_connections(self, n_connections: int) -> int:
        """
        :param n_connections:
        :returns:
           The number of 32-bit words for `n_connections` in a single row.
        """
        raise NotImplementedError

    @abstractmethod
    def get_plastic_synaptic_data(
            self, connections: ConnectionsArray,
            connection_row_indices: NDArray[integer], n_rows: int,
            n_synapse_types: int,
            max_n_synapses: int, max_atoms_per_core: int,
            ring_buffer_weight_scales: WeightScales,
            global_weight_scale: float = 1.0
            ) -> (tuple[NDArray[uint32], NDArray[uint32],
                        NDArray[uint32], NDArray[uint32]] |
                  tuple[list[NDArray[uint32]], list[NDArray[uint32]],
                        NDArray[uint32], NDArray[uint32]]):
        """
        Get the fixed-plastic data, and plastic-plastic data for each row, and
        lengths for the fixed_plastic and plastic-plastic parts of each row.

        Data is returned as an array made up of an array of 32-bit words for
        each row, for each of the fixed-plastic and plastic-plastic data
        regions.  The row into which connection should go is given by
        `connection_row_indices`, and the total number of rows is given by
        `n_rows`.

        Lengths are returned as an array made up of an integer for each row,
        for each of the fixed-plastic and plastic-plastic regions.

        :param connections: The connections to get data for
        :param connection_row_indices:
            The row into which each connection should go
        :param n_rows: The total number of rows
        :param n_synapse_types: The number of synapse types
        :param max_n_synapses: The maximum number of synapses to generate
        :param max_atoms_per_core: The maximum number of atoms on a core
        :param global_weight_scale: The weight scale used by the neuron model
        :param ring_buffer_weight_scales:
            The ring buffer scaling of the weights for each synapse type.  This
            does not have to be used in the storage of synapses, but could
            instead be used when converting stored weights to ring buffer
            weights.
        :return: (fp_data (2D), pp_data (2D), fp_size (1D), pp_size (1D))
        """
        raise NotImplementedError

    @abstractmethod
    def get_n_plastic_plastic_words_per_row(
            self, pp_size: NDArray[uint32]) -> NDArray[integer]:
        """
        :returns: The number of plastic words to be read from each row.
        """
        raise NotImplementedError

    @abstractmethod
    def get_n_fixed_plastic_words_per_row(
            self, fp_size: NDArray[uint32]) -> NDArray[integer]:
        """
        :returns: The number of fixed plastic words to be read from each row.
        """
        raise NotImplementedError

    @abstractmethod
    def get_n_synapses_in_rows(
            self, pp_size: NDArray[uint32],
            fp_size: NDArray[uint32]) -> NDArray[integer]:
        """
        Get the number of synapses in each of the rows with plastic sizes
        `pp_size` and `fp_size`.

        :param pp_size:
        :param fp_size:
        :returns: The number of synapses in each of the rows
        """
        raise NotImplementedError

    @abstractmethod
    def read_plastic_synaptic_data(
            self, n_synapse_types: int,
            pp_size: NDArray[uint32], pp_data: list[NDArray[uint32]],
            fp_size: NDArray[uint32], fp_data: list[NDArray[uint32]],
            max_atoms_per_core: int,
            ring_buffer_weight_scales: WeightScales,
            global_weight_scale: float = 1.0) -> ConnectionsArray:
        """
        Read the connections indicated in the connection indices from the
        data in `pp_data` and `fp_data`.

        :param n_synapse_types:
        :param pp_size: 1D
        :param pp_data: 2D
        :param fp_size: 1D
        :param fp_data: 2D
        :param max_atoms_per_core:
        :param ring_buffer_weight_scales:
        :param global_weight_scale: The weight scale used by the neuron model
        :return:
            array with columns ``source``, ``target``, ``weight``, ``delay``
        """
        raise NotImplementedError
