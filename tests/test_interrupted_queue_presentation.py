import unittest
from types import SimpleNamespace as NS
from douk_manager.ui.pages.interrupted_queue_presentation import SnapshotSelection, resume_reason, position_text


class ResumeLocalEditingPresentationTests(unittest.TestCase):
    def test_calendar_explanation_distinguishes_missing_day_from_format(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import date_input_error
        impossible = date_input_error("2026/02/30")
        self.assertIn("2026/02/30", impossible); self.assertIn("不存在", impossible)
        self.assertIn("月份和天数", impossible)
        self.assertIn("YYYY/MM/DD", date_input_error("2026-11-01"))
        self.assertEqual(date_input_error("2024/02/29"), "")
        self.assertIn("不存在", date_input_error("2026/02/29"))

    def test_editing_projection_invalidates_old_completion_without_claiming_new_checks(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import preview_checks
        previous = NS(state="SAVED", plan=NS(review_reason=None, templates=(NS(numbers=(1,)),), pending=()))
        result = preview_checks(previous, phase="editing", message="完成编辑后自动核对")
        self.assertIn("自动核对", result.title)
        self.assertEqual(result.chips, (("旧确认已失效", "muted"),))
        self.assertNotIn("已对照", repr(result))
        self.assertIn("不能确认续跑", dict(result.rows)["当前状态"])


class InterruptedQueuePresentationTests(unittest.TestCase):
    def test_date_projection_uses_planned_template_identity_not_ordinal_or_display_text(self):
        from douk_manager.core.queue_resume_plan import build_resume_plan
        from douk_manager.ui.pages.interrupted_queue_presentation import resume_date_rows, resume_date_text
        from test_interrupted_queue import make_master, within
        from test_resume_dates import dated_snapshot, custom_dates
        snapshot = dated_snapshot(count=4)
        tid = snapshot.templates[1].template_id
        plan = build_resume_plan(snapshot, within(snapshot, 3), make_master(snapshot), date_rules={tid: custom_dates()})
        rows = resume_date_rows(NS(snapshot=snapshot, plan=plan))
        for entry in rows:
            expected = '2026/10/01' if entry['template_id'] == tid else snapshot.templates[entry['ordinal'] - 1].configuration()['accounts_urls'][entry['a_number'] - 1]['earliest']
            self.assertIn(expected, resume_date_text(entry['final']))
            self.assertEqual(entry['changed'], entry['template_id'] == tid)

    def test_post_history_uses_user_facing_states_without_changing_uncertainty(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import post_text
        self.assertEqual(post_text('queue','index','UNCERTAIN'),'整队完成后 / 索引刷新 / 结果待核对')
        self.assertEqual(post_text('batch','screenshots','COMPLETED'),'每批完成后 / 截图归档 / 已完成')

    def test_initial_selection_is_empty_and_reorder_preserves_full_identity(self):
        state = SnapshotSelection()
        self.assertIsNone(state.selected_id)
        request = state.select("full-id-2")
        state.reconcile(["full-id-3", "full-id-2", "full-id-1"])
        self.assertTrue(state.matches(request, "full-id-2"))

    def test_filter_or_delete_clears_selection_without_selecting_neighbour(self):
        state = SnapshotSelection()
        request = state.select("id-2")
        state.reconcile(["id-1", "id-3"])
        self.assertIsNone(state.selected_id)
        self.assertFalse(state.matches(request, "id-2"))

    def test_stale_same_identity_request_is_rejected(self):
        state = SnapshotSelection()
        old = state.select("id")
        new = state.select("id")
        self.assertFalse(state.matches(old, "id"))
        self.assertTrue(state.matches(new, "id"))

    def test_unknown_template_never_invents_A_or_work_type(self):
        view = NS(plan=NS(position=NS(kind="unknown_template",current_template_id=None)), snapshot=NS(templates=()),evidence={})
        self.assertIn("待核对", position_text(view))
        self.assertIn("未知", position_text(view))
        self.assertNotIn("A138", position_text(view))

    def test_history_and_zero_scope_have_distinct_non_runnable_explanations(self):
        view = NS(state="HISTORICAL",plan=NS(review_reason=None,templates=()))
        self.assertIn("历史",resume_reason(view))
        view.state="SAVED"
        self.assertIn("空任务",resume_reason(view))

    def test_known_template_with_missing_account_is_explicitly_conservative(self):
        view=NS(plan=NS(position=NS(kind="within_template",current_template_id="template",last_confirmed_a_number=None)),
            snapshot=NS(templates=(NS(template_id="template",ordinal=2),)),evidence={})
        self.assertIn("本模板首项",position_text(view))
        self.assertNotIn("A138",position_text(view))

    def test_display_times_use_fixed_beijing_clock_and_keep_invalid_unknown(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import snapshot_time_text
        for source, expected in (
            ("2026-11-19T04:30:00Z", "2026年11月19日 12:30:00"),
            ("2026-11-18T23:30:00-05:00", "2026年11月19日 12:30:00"),
            ("2026-11-19T12:30:00", "2026年11月19日 12:30:00"),
            ("2026-12-31T20:00:00Z", "2027年1月1日 04:00:00"),
            (None, "时间待核对"), ("", "时间待核对"),
            ("not-a-time", "时间待核对"), ("2026-02-30T12:00:00", "时间待核对")):
            with self.subTest(source=source):
                self.assertEqual(snapshot_time_text(source), expected)

    def test_headline_and_counts_come_from_plan_without_inventing_unknown_start(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import resume_headline, resume_metrics
        view = NS(state="SAVED", plan=NS(review_reason=None, pending=(1, 2),
            templates=(NS(numbers=(129, 131), ordinal=2), NS(numbers=(181,), ordinal=3))))
        self.assertEqual(resume_headline(view), "从 A129 继续 · 模板 2")
        self.assertEqual(resume_metrics(view), (3, 2, 2))
        view.plan.review_reason = "UNKNOWN_POSITION"
        self.assertEqual(resume_metrics(view), (None, None, None))
        self.assertNotIn("A129", resume_headline(view))
        view.plan.review_reason = None; view.plan.templates = ()
        self.assertEqual(resume_metrics(view), (0, 2, 0))
        self.assertIn("没有可运行", resume_headline(view))
        view.state = "HISTORICAL"
        self.assertIn("历史", resume_headline(view))

    def test_check_projection_distinguishes_returned_facts_and_parameter_source(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import preview_checks
        view = NS(state="SAVED", plan=NS(review_reason=None, conservative_reason=None,
            templates=(NS(numbers=(129, 130)),), pending=()))
        result = preview_checks(view, phase="complete", parameter_mode="current")
        self.assertEqual(result.title, "预览核对完成")
        self.assertIn(("账号范围已对照", "info"), result.chips)
        rows = dict(result.rows)
        self.assertIn("2项可运行", rows["当前主档账号"])
        self.assertIn("不是重新检测当前引擎", rows["中断证据"])
        self.assertIn("当前两项批量运行参数", rows["参数来源"])
        self.assertIn("不代表全部下载参数", rows["参数来源"])
        self.assertIn("仍会复查版本", rows["确认后的步骤"])

    def test_waiting_and_failure_never_keep_old_preview_success_chips(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import preview_checks
        old = NS(state="SAVED", plan=NS(review_reason=None, templates=(NS(numbers=(1,)),), pending=()))
        for phase in ("checking", "listing", "error", "preparing", "reviewing"):
            with self.subTest(phase=phase):
                result = preview_checks(old, phase=phase, message="本次核对失败")
                self.assertNotIn(("快照资料可读", "info"), result.chips)
                self.assertNotIn(("账号范围已对照", "info"), result.chips)
        error = preview_checks(old, phase="error", message="原错误保留")
        self.assertEqual(error.title, "原错误保留")
        self.assertEqual(error.tone, "danger")

    def test_unknown_and_conservative_checks_do_not_invent_precise_positions(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import preview_checks
        view = NS(state="SAVED", plan=NS(review_reason="STOP_NOT_CONFIRMED", conservative_reason=None,
            templates=(), pending=()))
        unknown = preview_checks(view, phase="complete")
        self.assertIn("停止状态尚未确认", dict(unknown.rows)["中断证据"])
        self.assertIn("范围尚未确定", dict(unknown.rows)["当前主档账号"])
        self.assertNotIn(("账号范围已对照", "info"), unknown.chips)
        view.plan.review_reason=None; view.plan.conservative_reason="CURRENT_TEMPLATE_FROM_FIRST_ACCOUNT"
        view.plan.templates=(NS(numbers=(101, 102)),)
        conservative = preview_checks(view, phase="complete")
        self.assertIn(("从已确认模板首项恢复", "warning"), conservative.chips)
        self.assertIn("账号位置不可靠", dict(conservative.rows)["中断证据"])
        self.assertNotIn("A138", str(conservative))

    def test_pending_empty_history_and_runtime_restrictions_remain_distinct(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import preview_checks
        view=NS(state="SAVED", plan=NS(review_reason=None, templates=(NS(numbers=(1,)),), pending=(1,2)))
        pending=preview_checks(view,phase="complete")
        self.assertIn(("2项账号待处理","warning"),pending.chips)
        view.plan.templates=()
        self.assertIn("空任务",preview_checks(view,phase="complete").title)
        view.state="HISTORICAL"
        history=preview_checks(view,phase="complete")
        self.assertIn("只供复核",history.title)
        self.assertIn(("不能再次接续此记录","muted"),history.chips)
        restricted=preview_checks(view,phase="complete",runtime_reason="当前下载尚未结束")
        self.assertEqual(restricted.title,"当前下载尚未结束")
        self.assertEqual(dict(restricted.rows)["当前操作限制"],"当前下载尚未结束")


def make_result_treatment_view(kind="mixed", *, sid=2):
    """Coherent owned evidence + the real planner; no IO or business execution."""
    from dataclasses import replace
    from douk_manager.core.interrupted_queue import QueueTemplate
    from douk_manager.core.interrupted_evidence import final_evidence, evidence_position
    from douk_manager.core.queue_resume_plan import build_resume_plan
    from douk_manager.core.queue_interruption_service import SavedQueuePreview
    from test_interrupted_queue import make_snapshot, make_master
    source = make_snapshot(count=240, sid=sid)
    master = make_master(source)
    templates = []
    for template, numbers in zip(source.templates, (range(1, 101), range(101, 181), range(181, 241))):
        document = template.configuration()
        for number, account in enumerate(document["accounts_urls"], 1): account["enable"] = number in numbers
        templates.append(QueueTemplate.capture(template.template_id, template.ordinal, "同名合成模板.json",
            document, tuple(numbers), dict(batch_accounts=50, rest_seconds=150, shutdown_after=False)))
    snapshot = replace(source, templates=tuple(templates))
    records = {"mixed": ((132, "private"), (135, "pre_start_error"), (138, "no_eligible_works")),
               "master": ((132, "private"), (135, "pre_start_error"), (138, "no_eligible_works")),
               "private": ((138, "private"),), "prestart": ((138, "pre_start_error"),),
               "noWorks": ((138, "no_eligible_works"),)}[kind]
    summary = NS(reliable=True, planned_count=80, located=NS(reliable=True, segments=()),
        started_outcomes=tuple(NS(task_index=number - 100, a_number=number, status=status)
                              for number, status in records if status != "pre_start_error"),
        pre_start_errors=tuple(number for number, status in records if status == "pre_start_error"))
    evidence = final_evidence(snapshot, current_template_id=templates[1].template_id,
        completed_template_ids=(templates[0].template_id,), summary=summary, engine_stopped=True)
    if kind == "master":
        master["accounts_urls"][131]["enable"] = False
        master["accounts_urls"][134]["url"] = "synthetic-changed-identity"
    plan = build_resume_plan(snapshot, evidence_position(snapshot, evidence), master)
    return SavedQueuePreview(snapshot, plan, 7, "SAVED", evidence, (), ())


class ResultTreatmentPresentationTests(unittest.TestCase):
    def test_mixed_summary_joins_exact_plan_identity_without_mutating_plan_or_evidence(self):
        import copy
        from douk_manager.ui.pages.interrupted_queue_presentation import resume_result_treatments, resume_metrics
        view = make_result_treatment_view()
        before = view.plan.to_dict(), copy.deepcopy(view.evidence)
        result = resume_result_treatments(view)
        self.assertTrue(result.known)
        self.assertEqual([(r.ordinal, r.a_number, r.outcome, r.treatment) for r in result.rows],
            [(2, 132, "私密", "已纳入续跑"), (2, 135, "进入处理前异常", "已纳入续跑"), (2, 138, "无符合条件作品", "已纳入续跑")])
        self.assertEqual(result.counts, (("私密", 1), ("进入处理前异常", 1), ("无符合条件作品", 1)))
        self.assertEqual(resume_metrics(view), (112, 0, 2))
        self.assertEqual((view.plan.to_dict(), view.evidence), before)

    def test_each_single_outcome_keeps_the_same_planned_range(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import resume_result_treatments, resume_metrics
        for key, label in (("private", "私密"), ("prestart", "进入处理前异常"), ("noWorks", "无符合条件作品")):
            with self.subTest(key=key):
                view = make_result_treatment_view(key)
                result = resume_result_treatments(view)
                self.assertEqual([(r.a_number, r.outcome, r.pending) for r in result.rows], [(138, label, False)])
                self.assertEqual(resume_metrics(view), (112, 0, 2))
                self.assertNotIn("识别失败", str(result)); self.assertNotIn("从未发布", str(result))

    def test_master_pending_reasons_override_display_treatment_not_planner_membership(self):
        from douk_manager.ui.pages.interrupted_queue_presentation import resume_result_treatments, resume_metrics
        view = make_result_treatment_view("master")
        result = resume_result_treatments(view)
        self.assertEqual([(r.a_number, r.pending) for r in result.rows], [(132, True), (135, True), (138, False)])
        self.assertEqual([r.reason for r in result.rows[:2]], ["主档已永久停用", "账号身份已变化"])
        self.assertEqual(resume_metrics(view), (110, 2, 2))
        self.assertNotIn(132, view.plan.templates[0].numbers)
        self.assertNotIn(135, view.plan.templates[0].numbers)

    def test_template_identity_and_membership_filter_prevent_same_A_cross_template_join(self):
        from dataclasses import replace
        from douk_manager.ui.pages.interrupted_queue_presentation import resume_result_treatments
        view = make_result_treatment_view()
        remaining = replace(view.plan.templates[0], numbers=(138,))
        other = replace(remaining, template_id=view.snapshot.templates[2].template_id, ordinal=2, numbers=(132, 135))
        view = replace(view, plan=replace(view.plan, templates=(remaining, other)))
        result = resume_result_treatments(view)
        self.assertEqual([(r.template_id, r.a_number) for r in result.rows], [(remaining.template_id, 138)])

    def test_unreliable_wrong_owner_stale_position_and_malformed_facts_never_guess_or_echo(self):
        import copy
        from dataclasses import replace
        from douk_manager.ui.pages.interrupted_queue_presentation import resume_result_treatments
        view = make_result_treatment_view()
        changes = ({"gaps": ["SOURCE_UNAVAILABLE"]}, {"snapshot_id": "SYNTHETIC_PRIVATE_DIAGNOSTIC"},
                   {"facts": []}, {"facts": [{"task_index": True, "a_number": 138, "status": "private"}]},
                   {"facts": [{"task_index": 38, "a_number": 138, "status": "SYNTHETIC_PRIVATE_DIAGNOSTIC"}]},
                   {"position": dict(view.evidence["position"], last_confirmed_a_number=137)})
        for change in changes:
            with self.subTest(change=list(change)):
                evidence = copy.deepcopy(view.evidence); evidence.update(change)
                result = resume_result_treatments(replace(view, evidence=evidence))
                self.assertFalse(result.known); self.assertEqual(result.rows, ()); self.assertEqual(result.counts, ())
                self.assertNotIn("SYNTHETIC_PRIVATE_DIAGNOSTIC", str(result))

    def test_duplicate_facts_count_once_and_conflicting_results_remain_unconfirmed(self):
        import copy
        from dataclasses import replace
        from douk_manager.ui.pages.interrupted_queue_presentation import resume_result_treatments
        view = make_result_treatment_view("private")
        evidence = copy.deepcopy(view.evidence); evidence["facts"] *= 2
        self.assertEqual(len(resume_result_treatments(replace(view, evidence=evidence)).rows), 1)
        evidence["facts"].append(dict(evidence["facts"][0], status="no_eligible_works"))
        result = resume_result_treatments(replace(view, evidence=evidence))
        self.assertFalse(result.known); self.assertEqual(result.rows, ())
        self.assertIn("不同结果", result.note)

    def test_unknown_range_and_historical_record_cannot_claim_current_execution(self):
        from dataclasses import replace
        from douk_manager.ui.pages.interrupted_queue_presentation import resume_result_treatments
        view = make_result_treatment_view("master")
        result = resume_result_treatments(replace(view, plan=replace(view.plan, review_reason="STOP_NOT_CONFIRMED")))
        self.assertFalse(result.known); self.assertEqual(result.rows, ())
        result = resume_result_treatments(replace(view, state="HISTORICAL"))
        self.assertTrue(result.historical)
        self.assertEqual([r.treatment for r in result.rows], ["原待处理", "原待处理", "原范围内"])
        self.assertNotIn("已纳入续跑", str(result)); self.assertIn("仅供复核", result.note)

    def test_task_index_is_not_original_A_identity_and_non_special_results_are_not_invented(self):
        import copy
        from dataclasses import replace
        from douk_manager.ui.pages.interrupted_queue_presentation import resume_result_treatments
        view = make_result_treatment_view("private")
        evidence = copy.deepcopy(view.evidence); evidence["facts"][0]["task_index"] = 1
        result = resume_result_treatments(replace(view, evidence=evidence))
        self.assertEqual(result.rows[0].a_number, 138)
        evidence["facts"][0]["status"] = "downloaded"
        result = resume_result_treatments(replace(view, evidence=evidence))
        self.assertTrue(result.known); self.assertEqual(result.rows, ())
        self.assertIn("未记录上述三类", result.note)
