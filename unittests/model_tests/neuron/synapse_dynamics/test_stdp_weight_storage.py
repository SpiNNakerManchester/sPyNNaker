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


import unittest

from spynnaker.pyNN import (
    AdditiveWeightDependence, SpikePairRule, STDPMechanism)
from spynnaker.pyNN.config_setup import unittest_setup


class TestSTDPWeightStorage(unittest.TestCase):

    def setUp(self) -> None:
        unittest_setup()
        self.weights = AdditiveWeightDependence(w_min=0.0, w_max=1.0)
        self.weights.set_a_plus_a_minus(0.01, 0.02)
        self.timing = SpikePairRule(A_plus=0.03, A_minus=0.04)

    def test_rejected_settings_preserve_learning_rates(self) -> None:
        cases = (
            ({"weight_storage_bits": 64}, ValueError),
            ({"weight_fractional_bits": 16}, ValueError),
            ({"weight_storage_bits": 32, "weight_fractional_bits": 1},
             ValueError),
            ({"dendritic_delay_fraction": 0.5}, NotImplementedError),
        )
        for settings, error in cases:
            with self.subTest(settings=settings):
                with self.assertRaises(error):
                    STDPMechanism(self.timing, self.weights, **settings)
                self.assertEqual(self.weights.A_plus, 0.01)
                self.assertEqual(self.weights.A_minus, 0.02)

    def test_valid_settings_apply_the_timing_rule(self) -> None:
        cases = (({}, 16), ({"weight_storage_bits": 32}, 32))
        for settings, storage_bits in cases:
            with self.subTest(storage_bits=storage_bits):
                mechanism = STDPMechanism(self.timing, self.weights, **settings)
                self.assertEqual(mechanism.weight_storage_bits, storage_bits)
                self.assertEqual(self.weights.A_plus, 0.03)
                self.assertEqual(self.weights.A_minus, 0.04)


if __name__ == "__main__":
    unittest.main()
