from __future__ import annotations
import copy
import json
import tempfile
import unittest
from pathlib import Path

from douk_manager.collector_receipts import (
    MAX_BUFFER, MAX_READ, PREFIX, ReceiptLog, ReceiptPublisher, ReceiptState, ReceiptStream, validate_event,
)
from douk_manager.ui.pages.collector_presentation import project_receipt, project_service

SESSION = "a" * 32


def added(number=1):
    return dict(ok=True, code="ADDED", data=dict(number=number, url=f"https://example.test/user/{number}",
        json_index=number-1, json_position=f"accounts_urls[{number-1}]", excel_row=number+1,
        backup_settings="synthetic-json.bak", backup_excel="synthetic-excel.bak"))


def decode(lines, session=SESSION):
    stream, state = ReceiptStream(session), ReceiptState(session)
    for line in lines:
        for event in stream.feed(line.encode()):
            state.accept(event, "2026-10-25T04:00:00+00:00")
    state.problem = stream.problem or state.problem
    return state.snapshot()


class CollectorReceiptTests(unittest.TestCase):
    def test_write_and_screenshot_are_independent_and_private(self):
        lines=[];publisher=ReceiptPublisher(SESSION,lines.append)
        request=publisher.begin("/add", {"url":"PRIVATE_URL", "token":"DO_NOT_LOG"})
        publisher.complete(request,added())
        view=project_receipt(decode(lines))
        self.assertEqual([tile['tone'] for tile in view['tiles']],['success','success','neutral'])
        shot=publisher.begin('/account-screenshot',dict(number_text='A1',expected_url='https://example.test/user/1'))
        publisher.complete(shot,dict(ok=True,code='SCREENSHOT_SAVED',data=dict(number=1)))
        view=project_receipt(decode(lines))
        self.assertEqual(view['tiles'][2]['title'],'已保存到收件箱')
        self.assertNotIn('已归档',view['tiles'][2]['title'])
        self.assertNotIn('example.test',''.join(lines));self.assertNotIn('DO_NOT_LOG',''.join(lines))
        self.assertEqual(view['position'],'accounts_urls[0] · A1')

    def test_unrelated_routes_do_not_create_formal_receipts(self):
        lines=[];publisher=ReceiptPublisher(SESSION,lines.append)
        for route in ('/preview','/health','/classify','/watchlist/observe','/account-screenshot-check'):
            self.assertIsNone(publisher.begin(route,{}))
        self.assertEqual(lines,[])

    def test_late_screenshot_cannot_replace_a_newer_account(self):
        lines=[];publisher=ReceiptPublisher(SESSION,lines.append)
        first=publisher.begin('/add',{});publisher.complete(first,added(1))
        old_shot=publisher.begin('/account-screenshot',dict(number_text='A1',expected_url='https://example.test/user/1'))
        second=publisher.begin('/add',{});publisher.complete(second,added(2))
        publisher.complete(old_shot,dict(ok=True,code='SCREENSHOT_SAVED',data=dict(number=1)))
        value=decode(lines)
        self.assertEqual(value['latest']['number'],2)
        self.assertEqual(value['latest']['result']['screenshot'],'pending')

    def test_unknown_or_mismatched_screenshot_never_marks_latest_saved(self):
        lines=[];publisher=ReceiptPublisher(SESSION,lines.append)
        request=publisher.begin('/add',{});publisher.complete(request,added())
        shot=publisher.begin('/account-screenshot',dict(number_text='A99',expected_url='https://example.test/user/99'))
        publisher.complete(shot,dict(ok=True,code='SCREENSHOT_SAVED',data=dict(number=99)))
        self.assertEqual(decode(lines)['latest']['result']['screenshot'],'pending')

    def test_screenshot_failure_keeps_both_verified_files(self):
        lines=[];publisher=ReceiptPublisher(SESSION,lines.append)
        request=publisher.begin('/add',{});publisher.complete(request,added())
        shot=publisher.begin('/account-screenshot',dict(number_text='A1',expected_url='https://example.test/user/1'))
        publisher.complete(shot,dict(ok=False,code='SCREENSHOT_SAVE_DENIED',stage='screenshot'))
        view=project_receipt(decode(lines))
        self.assertEqual([tile['tone'] for tile in view['tiles']],['success','success','warning'])
        self.assertEqual(view['tone'],'success')

    def test_restoration_requires_both_explicit_true_flags(self):
        for restore, expected in (({},'danger'),({'settings_restored':True},'danger'),
                                 ({'settings_restored':True,'excel_restored':True},'warning'),
                                 ({'settings_restored':'yes','excel_restored':1},'danger')):
            with self.subTest(restore=restore):
                lines=[];publisher=ReceiptPublisher(SESSION,lines.append)
                request=publisher.begin('/add',{})
                publisher.complete(request,dict(ok=False,code='WRITE_FAILED',stage='write',details=dict(restore=restore)))
                view=project_receipt(decode(lines))
                self.assertEqual(view['tone'],expected)
                self.assertTrue(view['title'].startswith('写入失败'))

    def test_precheck_and_http_200_are_not_success_evidence(self):
        lines=[];publisher=ReceiptPublisher(SESSION,lines.append)
        request=publisher.begin('/add',{})
        publisher.complete(request,dict(ok=False,code='EXCEL_LOCKED',stage='precheck'))
        view=project_receipt(decode(lines))
        self.assertEqual(view['title'],'写入已被阻止')
        self.assertEqual(view['tiles'][0]['title'],'本次未写入')

    def test_partial_lines_foreign_session_and_duplicate_events(self):
        lines=[];publisher=ReceiptPublisher(SESSION,lines.append)
        request=publisher.begin('/add',{});publisher.complete(request,added())
        stream=ReceiptStream(SESSION);events=[]
        raw=('普通日志\n'+''.join(lines)).encode()
        for b in raw:events.extend(stream.feed(bytes([b])))
        self.assertEqual(len(events),2);self.assertEqual(stream.problem,'')
        self.assertEqual(ReceiptStream('b'*32).feed(''.join(lines).encode()),[])
        state=ReceiptState(SESSION)
        for event in events+events:state.accept(event)
        self.assertEqual(state.snapshot()['latest']['result']['write'],'verified')
        self.assertEqual(state.problem,'')

    def test_missing_start_and_sequence_gap_cannot_be_green(self):
        lines=[];publisher=ReceiptPublisher(SESSION,lines.append)
        request=publisher.begin('/add',{});publisher.complete(request,added())
        state=ReceiptState(SESSION)
        state.accept(json.loads(lines[1][len(PREFIX):]))
        self.assertTrue(state.problem)
        self.assertEqual(project_receipt(state.snapshot())['tone'],'danger')

    def test_bad_protocol_and_buffer_are_bounded(self):
        lines=[];publisher=ReceiptPublisher(SESSION,lines.append)
        request=publisher.begin('/add',{});publisher.complete(request,added())
        event=json.loads(lines[-1][len(PREFIX):]);event['seq']=True
        with self.assertRaises(ValueError):validate_event(event)
        event=json.loads(lines[-1][len(PREFIX):]);event['result']['json_position']='WRONG[999]'
        with self.assertRaises(ValueError):validate_event(event)
        stream=ReceiptStream(SESSION)
        stream.feed((PREFIX+'{broken}\n').encode());self.assertTrue(stream.problem)
        for _ in range(4):stream.feed(b'x'*MAX_READ)
        self.assertLessEqual(len(stream.buffer),MAX_BUFFER)
        with self.assertRaises(ValueError):stream.feed(b'x'*(MAX_READ+1))

    def test_log_reads_one_chunk_and_detects_truncation(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=root/'collector.log'
            path.write_bytes(b'x'*MAX_READ+b'\n')
            reader=ReceiptLog(path,SESSION,root=root)
            reader.read();self.assertEqual(reader.offset,MAX_READ)
            path.write_bytes(b'')
            self.assertTrue(reader.read()['problem'])
            with self.assertRaises(ValueError):ReceiptLog(root.parent/'outside.log',SESSION,root=root)

    def test_cached_status_does_not_fabricate_check_time_or_ownership(self):
        service=project_service(dict(owned=False,start_state='stopped',checked_at=''),'READY')
        self.assertNotIn('最近检查',service['health']);self.assertFalse(service['stop'])
        service=project_service(dict(owned=False),'READY',check=dict(responding=True,checked_at='2026-10-25T04:00:00+00:00'))
        self.assertFalse(service['start']);self.assertFalse(service['stop']);self.assertFalse(service['migrate'])
        self.assertIn('当前无受管进程',service['title'])

    def test_pending_and_empty_are_not_a_failed_previous_collection(self):
        self.assertTrue(project_receipt(dict(latest=None,problem=''))['empty'])
        lines=[];publisher=ReceiptPublisher(SESSION,lines.append);publisher.begin('/add',{})
        view=project_receipt(decode(lines));self.assertEqual(view['tone'],'neutral')
        self.assertTrue(all(tile['title']=='等待结果' for tile in view['tiles']))
