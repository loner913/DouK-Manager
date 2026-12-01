from __future__ import annotations
import io
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from douk_manager.collector_receipts import ReceiptPublisher
from douk_manager.config import AppConfig
from douk_manager.controller import ManagerController
from douk_manager.integrations import collector as integration
from douk_manager.integrations.collector import CollectorService, CollectorServiceError
from douk_manager.startup import StartupState
from douk_manager.ui.pages.collector_presentation import project_receipt
from tests.helpers import make_test_paths


class Process:
    def __init__(self):self.stdin=io.BytesIO();self.code=None
    def poll(self):return self.code
    def terminate(self):self.code=0
    def wait(self,timeout=None):return self.code or 0
    def kill(self):self.code=-9


class FixedClock:
    @staticmethod
    def now():return datetime(2026,10,25,12,0,0)


def add_response():
    return dict(ok=True,code='ADDED',data=dict(number=1,url='https://example.test/user/one',
        json_index=0,json_position='accounts_urls[0]',excel_row=2))


class CollectorReceiptIntegrationTests(unittest.TestCase):
    def service(self,root):
        paths=make_test_paths(root)
        paths.collector_excel.write_bytes(b'synthetic workbook placeholder')
        return CollectorService(AppConfig(engine_exe=str(paths.engine_exe),video_root=str(paths.video_root),index_root=str(paths.index_root)),paths)

    def start(self,service):
        process=Process();service.health=Mock(side_effect=[False,True])
        with patch.object(integration.subprocess,'Popen',return_value=process) as popen:
            service.start()
        return process,popen.call_args.kwargs

    def append_receipt(self,service):
        session,path=service.receipt_binding()
        with path.open('a',encoding='utf-8') as out:
            publisher=ReceiptPublisher(session,out.write)
            request=publisher.begin('/add',{});publisher.complete(request,add_response())

    def test_same_second_restart_uses_new_id_and_old_log_offset(self):
        with tempfile.TemporaryDirectory() as directory,patch.object(integration,'datetime',FixedClock):
            service=self.service(Path(directory))
            try:
                process,kwargs=self.start(service)
                first,path=service.receipt_binding()
                self.assertNotEqual(first,service._manager_session_nonce)
                self.assertEqual(kwargs['env']['DOUK_COLLECTOR_RECEIPT_SESSION'],first)
                self.assertIs(kwargs['stdout'],service._log_handle)
                self.append_receipt(service)
                self.assertEqual(service.receipt_snapshot(read=True)['latest']['number'],1)
                service.stop()
                self.assertEqual(service.receipt_snapshot()['latest']['number'],1)
                previous_size=path.stat().st_size
                self.start(service)
                second,second_path=service.receipt_binding()
                self.assertNotEqual(first,second);self.assertEqual(path,second_path)
                self.assertEqual(service._receipt_log.offset,previous_size)
                self.assertIsNone(service.receipt_snapshot(read=True)['latest'])
                self.assertEqual(service.receipt_start_state,'running')
                self.assertTrue(service.receipt_health_checked_at)
            finally:service.stop()

    def test_new_service_instance_never_scans_existing_history(self):
        with tempfile.TemporaryDirectory() as directory:
            service=self.service(Path(directory))
            (service.paths.collector_logs/'Collector_old.log').write_text('old data',encoding='utf-8')
            self.assertIsNone(service.receipt_binding())
            self.assertIsNone(service.receipt_snapshot(read=True)['latest'])

    def test_launch_failure_has_no_verified_receipt(self):
        with tempfile.TemporaryDirectory() as directory:
            service=self.service(Path(directory));service.health=Mock(return_value=False)
            with patch.object(integration.subprocess,'Popen',side_effect=OSError('synthetic process error')):
                with self.assertRaises(CollectorServiceError):service.start()
            self.assertEqual(service.receipt_start_state,'failed')
            self.assertIsNone(service.receipt_snapshot(read=True)['latest'])
            self.assertIsNone(service.process)

    def test_missing_log_invalidates_old_green_result(self):
        with tempfile.TemporaryDirectory() as directory:
            service=self.service(Path(directory))
            try:
                self.start(service);self.append_receipt(service)
                self.assertEqual(project_receipt(service.receipt_snapshot(read=True))['tone'],'success')
                service.stop()
                service.receipt_binding()[1].unlink()
                view=project_receipt(service.receipt_snapshot(read=True))
                self.assertEqual(view['tone'],'danger')
                self.assertTrue(all(item['tone']=='neutral' for item in view['tiles']))
            finally:service.stop()

    def test_partial_worker_record_is_not_premature_success(self):
        with tempfile.TemporaryDirectory() as directory:
            service=self.service(Path(directory))
            try:
                self.start(service);session,path=service.receipt_binding();lines=[]
                publisher=ReceiptPublisher(session,lines.append)
                request=publisher.begin('/add',{});publisher.complete(request,add_response())
                raw=''.join(lines).encode()
                with path.open('ab') as out:out.write(raw[:40])
                self.assertIsNone(service.receipt_snapshot(read=True)['latest'])
                with path.open('ab') as out:out.write(raw[40:])
                self.assertEqual(service.receipt_snapshot(read=True)['latest']['result']['write'],'verified')
            finally:service.stop()

    def test_explicit_check_reports_response_without_claiming_ownership(self):
        controller=ManagerController.__new__(ManagerController)
        controller.startup_state=StartupState.DEGRADED_READ_ONLY
        controller.collector=SimpleNamespace(health=Mock(return_value=True),running=False)
        result=controller.check_collector_service()
        self.assertTrue(result['responding']);self.assertFalse(result['owned'])
        self.assertTrue(result['checked_at'])
        controller.collector.health.assert_called_once_with()
        controller.startup_state=StartupState.CLOSING
        with self.assertRaises(Exception):controller.check_collector_service()
