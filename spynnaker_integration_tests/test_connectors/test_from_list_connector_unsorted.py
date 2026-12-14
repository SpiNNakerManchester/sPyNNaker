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

import pyNN.spiNNaker as sim

from spinnaker_testbase import BaseTestCase

# 5 sources -> 24 targets, 20 targets per core.  Source 3 has 7 targets on
# the first core (2 5 8 10 12 15 19).  In this order the maximum row length
# used to be estimated as 6, so the synapse 3 -> 19 was dropped.
# Every target appears in exactly one row.
_ORDER = [(3, 12), (0, 1), (4, 16), (2, 0), (1, 21), (0, 4), (1, 6), (1, 3),
          (3, 8), (3, 10), (2, 13), (0, 9), (2, 7), (4, 18), (3, 23), (3, 5),
          (2, 22), (3, 15), (3, 2), (4, 14), (3, 19), (1, 11), (0, 20)]
_N_PRE = 5
_N_POST = 24
_ATOMS_PER_CORE = 20
_WEIGHT = 20.0


class TestFromListConnectorUnsorted(BaseTestCase):

    def do_run(self) -> None:
        sim.setup(timestep=1.0)
        pre = sim.Population(
            _N_PRE, sim.SpikeSourceArray(spike_times=[[10.0]] * _N_PRE),
            label="pre")
        cases = {"unsorted": _ORDER, "sorted": sorted(_ORDER)}
        projs = {}
        posts = {}
        for name, pairs in cases.items():
            post = sim.Population(
                _N_POST, sim.IF_curr_delta(
                    tau_m=20.0, v_rest=-65.0, v_reset=-65.0, v_thresh=-50.0,
                    cm=1.0, tau_refrac=0.1),
                label=f"post_{name}")
            post.set_max_atoms_per_core(_ATOMS_PER_CORE)
            post.record("spikes")
            projs[name] = sim.Projection(
                pre, post, sim.FromListConnector(
                    [(s, t, _WEIGHT, 2.0) for s, t in pairs],
                    column_names=["weight", "delay"]),
                receptor_type="excitatory")
            posts[name] = post

        sim.run(40)

        conns = {name: proj.get(["weight", "delay"], "list")
                 for name, proj in projs.items()}
        spikes = {name: post.get_data("spikes").segments[0].spiketrains
                  for name, post in posts.items()}
        sim.end()

        expected = sorted(_ORDER)
        for name in cases:
            # Every synapse is in the synaptic matrix on the machine
            got = sorted((int(c[0]), int(c[1])) for c in conns[name])
            self.assertEqual(expected, got, name)
            for c in conns[name]:
                self.assertAlmostEqual(_WEIGHT, c[2], places=1)
                self.assertEqual(2.0, c[3])

            # ... and every target received its spike and fired
            fired = sorted(
                i for i, st in enumerate(spikes[name]) if len(st))
            self.assertEqual(
                sorted(t for _, t in _ORDER), fired, name)

    def test_from_list_connector_unsorted(self) -> None:
        self.runsafe(self.do_run)
