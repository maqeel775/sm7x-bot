import unittest
from unittest.mock import patch
from app.bot.exit_research import MINUTE,replay
from tests.test_limit_entry import flat

class RoomTests(unittest.TestCase):
    @patch('app.bot.exit_research.SYMBOLS',('T',))
    def test_only_room_gate_changes_and_exit_plan_stays_same(self):
        data={'T':dict(rows=flat(10),rates={},risk_reward={MINUTE:(1,.1,99,100.1)})}
        args=(data,0,10*MINUTE,'cross_risk_reward_v1',0)
        self.assertEqual(replay(*args,stop_min_percent=1.2)['trades'],0)
        off=replay(*args,stop_min_percent=1.2,target_room=False)
        data['T']['risk_reward'][MINUTE]=(1,.1,99,110)
        on=replay(*args,stop_min_percent=1.2)
        self.assertEqual(off['trades'],1)
        self.assertEqual(off,on)
