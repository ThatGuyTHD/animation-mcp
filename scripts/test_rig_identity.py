"""Stable measured rig identity through repeated validation and session restore."""
import copy
import math
import unittest

from animation_mcp.library import Library, RigProfile
from animation_mcp.rigging import validate_rig
from animation_mcp.schemas import Beat, Plan
from animation_mcp.sessions import digest
from animation_mcp.server import Session


class RigIdentityTests(unittest.TestCase):
    def setUp(self):
        self.raw=copy.deepcopy(Library().rig('r15_native').raw)
        # This measured quaternion alternated floating-point bits under repeated qnorm.
        self.q=[-1.3001366072056531e-8,-.9920504587122936,.12584072221950762,1.5766911169833427e-8]
        self.raw['joints'][self.raw['root_joint']]['basis_quaternion']=self.q[:]

    def test_repeated_validation_preserves_near_unit_basis_bytes(self):
        first=validate_rig(self.raw);current=first
        for _ in range(100):
            current=validate_rig(current)
            self.assertEqual(digest(current),digest(first))
        self.assertEqual(current['joints'][current['root_joint']]['basis_quaternion'],self.q)

    def test_session_restore_preserves_source_hash_and_revision(self):
        session=Session(session_id='rig_identity_unit')
        rig=RigProfile.load(self.raw);session.lib._rigs[rig.name]=rig
        session.rig_name=rig.name;session.plan=Plan(rig=rig.name,beats=[Beat('a',t=0,dur=0),Beat('z',t=1,dur=0)])
        original=session.provenance();record=session.record()
        for _ in range(12):
            session.restore(record)
            self.assertEqual(session.provenance(),original)
            record=session.record()

    def test_scaled_finite_bases_normalize_without_overflow_and_stay_stable(self):
        for q in ([1e308,1e308,1e308,1e308], [0,0,0,7], [.25,-.5,.75,-1]):
            with self.subTest(q=q):
                raw=copy.deepcopy(self.raw);raw['joints'][raw['root_joint']]['basis_quaternion']=q
                first=validate_rig(raw);basis=first['joints'][raw['root_joint']]['basis_quaternion']
                self.assertAlmostEqual(math.hypot(*basis),1,places=12)
                self.assertEqual(digest(first),digest(validate_rig(first)))
                self.assertEqual(raw['joints'][raw['root_joint']]['basis_quaternion'],q)

    def test_malformed_bases_fail_before_mutating_source(self):
        for q in ([0,0,0,0],[True,0,0,1],[0,0,0,float('nan')],['1',0,0,1],None):
            with self.subTest(q=q):
                raw=copy.deepcopy(self.raw);raw['joints'][raw['root_joint']]['basis_quaternion']=q
                with self.assertRaisesRegex(ValueError,'invalid rest basis'):validate_rig(raw)


if __name__=='__main__':unittest.main()
