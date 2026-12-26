import itertools
import unittest
from douk_manager.queue_monitor import PostScope, QueueMonitorState, STAGES


class QueueMonitorStateTests(unittest.TestCase):
    def test_modes_timing_and_disabled_are_distinct(self):
        for screenshot, index, cleanup, timing in itertools.product(("none", "batch", "queue"), ("none", "batch", "queue"), (False, True), ("batch", "queue")):
            with self.subTest(screenshot=screenshot, index=index, cleanup=cleanup, timing=timing):
                state = QueueMonitorState()
                state.configure(screenshot, index, cleanup)
                state.start("life")
                scope = PostScope("life", timing, "run", "task", 1)
                self.assertTrue(state.begin(scope))
                expected = (screenshot, index, index if cleanup else "none")
                for stage, mode in zip(STAGES, expected):
                    self.assertEqual(state.states[stage], "disabled" if mode == "none" else "waiting" if mode == timing else "other")
                    if mode == timing:
                        state.progress(scope, f"queue_post:{stage}:completed")
                state.settle(scope, "SUCCEEDED")
                for stage, mode in zip(STAGES, expected):
                    self.assertEqual(state.states[stage], "disabled" if mode == "none" else "completed" if mode == timing else "other")

    def test_stale_duplicate_terminal_and_other_stage_events_are_ignored(self):
        state = QueueMonitorState();state.configure("queue", "none", True);state.start("new")
        key = PostScope("new", "queue", "run", "task", 2)
        self.assertFalse(state.begin(PostScope("old", "queue", "run", "task", 1)))
        self.assertTrue(state.begin(key))
        self.assertFalse(state.progress(PostScope("new", "queue", "run", "task", 1), "queue_post:screenshots:running"))
        self.assertFalse(state.progress(key, "queue_post:index:running"))
        self.assertTrue(state.progress(key, "queue_post:screenshots:running"))
        self.assertFalse(state.progress(key, "queue_post:screenshots:running"))
        self.assertTrue(state.progress(key, "queue_post:screenshots:completed"))
        self.assertFalse(state.progress(key, "queue_post:screenshots:running"))
        self.assertTrue(state.settle(key, "SUCCEEDED"))
        self.assertFalse(state.settle(key, "FAILED"))
        self.assertFalse(state.progress(key, "queue_post:screenshots:running"))

    def test_failure_and_cancel_do_not_complete_unexecuted_stages(self):
        for outcome, expected in (("FAILED", "failed"), ("CANCELLED", "cancelled")):
            state = QueueMonitorState();state.configure("queue", "queue", True);state.start("life")
            key = PostScope("life", "queue", "run", "task", 1);state.begin(key)
            state.progress(key, "queue_post:screenshots:completed")
            state.progress(key, "queue_post:index:running")
            state.settle(key, outcome)
            self.assertEqual(state.states, dict(screenshots="completed", index=expected, cleanup="not_run"))

    def test_new_batch_does_not_reuse_previous_batch_stage_status(self):
        state = QueueMonitorState();state.configure("batch", "queue", True);state.start("life")
        first = PostScope("life", "batch", "run1", "task1", 1)
        second = PostScope("life", "batch", "run2", "task2", 2)
        state.begin(first);state.settle(first, "SUCCEEDED");state.begin(second)
        self.assertEqual(state.states['screenshots'], 'waiting')
        self.assertFalse(state.progress(first, "queue_post:screenshots:completed"))

    def test_all_disabled_stays_disabled_after_success(self):
        state = QueueMonitorState();state.configure("none", "none", True);state.start("life")
        key = PostScope("life", "queue", "", "task", 1)
        state.begin(key);state.settle(key, "SUCCEEDED")
        self.assertTrue(state.disabled)
        self.assertEqual(set(state.states.values()), {"disabled"})

    def test_success_without_stage_evidence_does_not_claim_completion(self):
        state = QueueMonitorState()
        state.configure("queue", "queue", True)
        state.start("life")
        scope = PostScope("life", "queue", "", "task", 1)
        state.begin(scope)
        state.progress(scope, "queue_post:screenshots:empty")
        state.progress(scope, "queue_post:index:running")
        state.settle(scope, "SUCCEEDED")
        self.assertEqual(state.states, dict(screenshots="empty", index="review", cleanup="review"))

    def test_next_template_does_not_display_or_accept_previous_batch_completion(self):
        state=QueueMonitorState();state.configure('batch','queue',True);state.start('life')
        key=PostScope('life','batch','run1','task1',1)
        state.begin(key);state.settle(key,'SUCCEEDED')
        state.next_run()
        self.assertEqual(state.states,dict(screenshots='waiting',index='waiting',cleanup='waiting'))
        self.assertNotIn('screenshots',state.completed)
        self.assertIsNone(state.scope)
        self.assertFalse(state.progress(key,'queue_post:screenshots:completed'))
