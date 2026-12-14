# Copyright (c) 2026 The University of Manchester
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

"""
Delayed one-to-one connections (through the delay extension) from a pre
population that spans more than one core must reach their own targets, at
the right time, both when the synaptic matrix is built on the host
(FromListConnector) and when it is generated on the machine
(OneToOneConnector).

Pre neuron i spikes once, at T0 + STEP * i, and every connection fires its
target on its own, so post neuron j must spike exactly once, at
T0 + STEP * j + DELAY.
"""
import pyNN.spiNNaker as sim

from spinnaker_testbase import BaseTestCase

from spynnaker.pyNN.models.populations import Population

NEURONS_PER_CORE = 20
DELAY = 699.0
T0 = 10.0
STEP = 2.0
WEIGHT = 20.0
DELTA_PARAMS = {"v_rest": -65.0, "v_reset": -65.0, "v_thresh": -50.0,
                "tau_refrac": 0.1}


class TestDelayExtensionMultiCore(BaseTestCase):

    def check_delayed_one_to_one(self, n_neurons: int) -> None:
        sim.setup(timestep=1.0)
        sim.set_number_of_neurons_per_core(
            sim.SpikeSourceArray, NEURONS_PER_CORE)
        sim.set_number_of_neurons_per_core(
            sim.IF_curr_delta, NEURONS_PER_CORE)

        pre = sim.Population(n_neurons, sim.SpikeSourceArray(
            spike_times=[[T0 + STEP * i] for i in range(n_neurons)]))
        posts: dict[str, Population] = {}
        for name in ("from_list", "one_to_one"):
            posts[name] = sim.Population(
                n_neurons, sim.IF_curr_delta(**DELTA_PARAMS), label=name)
            posts[name].initialize(v=DELTA_PARAMS["v_rest"])
            posts[name].record("spikes")

        # Matrix built on the host
        sim.Projection(pre, posts["from_list"], sim.FromListConnector(
            [(i, i, WEIGHT, DELAY) for i in range(n_neurons)],
            column_names=["weight", "delay"]))
        # Matrix generated on the machine
        sim.Projection(pre, posts["one_to_one"], sim.OneToOneConnector(),
                       sim.StaticSynapse(weight=WEIGHT, delay=DELAY))

        sim.run(T0 + STEP * n_neurons + DELAY + 30.0)
        spikes = {
            name: [[float(t) for t in train.magnitude]
                   for train in pop.get_data(
                       "spikes").segments[0].spiketrains]
            for name, pop in posts.items()}
        sim.end()

        expected = [[T0 + STEP * j + DELAY] for j in range(n_neurons)]
        for name, trains in spikes.items():
            self.assertEqual(expected, trains, name)

    def partial_last_core(self) -> None:
        # Cores of 20 and 13 neurons
        self.check_delayed_one_to_one(33)

    def full_cores(self) -> None:
        # Two cores of 20 neurons
        self.check_delayed_one_to_one(40)

    def test_partial_last_core(self) -> None:
        self.runsafe(self.partial_last_core)

    def test_full_cores(self) -> None:
        self.runsafe(self.full_cores)
