import unittest
from unittest.mock import Mock
import importlib.util
from pathlib import Path
SPEC = importlib.util.spec_from_file_location("coordination_review_under_test", Path(__file__).resolve().parents[1] / "integrations/opendot/coordination.py")
module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(module)
Coordinator = module.Coordinator

class ReviewRoutingTests(unittest.TestCase):
    def run_output(self, kind, answer, *, parent="", depth=0, proposal=None):
        c=Coordinator.__new__(Coordinator)
        c.clock=lambda: 100
        c.deadline=140
        c.state={"outputs":{}, "jobs":{"task":{"who":"author","discussion_id":"d","status":"dispatched","native_job_id":"j","claim_id":"c"}}, "proposals":({"parent":proposal} if proposal else {}),"benchmark_tasks":[], "task_origins":{}}
        task={"kind":kind,"parent_task_id":parent,"depth":depth,"title":"title"}
        mission={"id":"m","tasks":{"task":task},"limits":{"max_hops":3}}
        c.save=Mock()
        c.read_call=Mock(return_value={"text":answer,"source":{"sha256":"evidence"}})
        c.mutate=Mock(side_effect=lambda key,who,op,args,**kw: {"id":"proposal-id"} if op=="knowledge.propose" else {})
        c.inspect=Mock(return_value=mission)
        c.create_task=Mock(return_value={"id":"child"})
        c.dispatch=Mock()
        row={"id":"out","instance":"author","discussion":"d","native_message_id":"msg","slack_ts":"ts","scope":{"expires_at":130},"reply_to":["other"]}
        c.process_output(mission,row)
        return c
    def ops(self,c): return [x.args[2] for x in c.mutate.call_args_list]
    def test_share_creates_one_independent_review_with_bound_source(self):
        c=self.run_output("task","Evidence [share:proposal] [task:extra]")
        self.assertEqual(self.ops(c),["task.submit","knowledge.propose","ack"])
        self.assertEqual(c.create_task.call_count,1)
        kw=c.create_task.call_args.kwargs
        self.assertEqual((kw["kind"],kw["parent"],kw["actor"]),("review","task","author"))
        self.assertEqual(c.state["task_origins"]["child"]["source"]["native_job_id"],"j")
        c.dispatch.assert_not_called()
    def test_explicit_review_approves_exact_parent_proposal(self):
        c=self.run_output("review","Reason [review:approve] [share:other] [task:extra]",parent="parent",proposal="p")
        self.assertEqual(self.ops(c),["task.submit","task.review","knowledge.review","ack"])
        self.assertEqual(c.mutate.call_args_list[2].args[3]["proposal_id"],"p")
        c.create_task.assert_not_called()
    def test_conflicting_verdicts_do_not_approve(self):
        c=self.run_output("review","[review:approve] [review:reject]",parent="parent",proposal="p")
        self.assertEqual(self.ops(c),["task.submit","ack"])
    def test_incidental_consultation_cannot_approve_proposal(self):
        c=self.run_output("consultation","[review:approve]",parent="parent",proposal="p",depth=2)
        self.assertEqual(self.ops(c),["task.submit","ack"])
    def test_qualification_cannot_publish_or_spawn(self):
        c=self.run_output("qualification","[share:proposal] [task:extra]")
        self.assertEqual(self.ops(c),["task.submit","ack"])
        c.create_task.assert_not_called()
    def test_hop_limit_preserves_unpublished_candidate(self):
        c=self.run_output("task","[share:proposal]",depth=3)
        self.assertEqual(c.state["waiting"]["task"],"review_hop_limit")
        c.create_task.assert_not_called()

if __name__=="__main__": unittest.main()
