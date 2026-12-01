from __future__ import annotations
import io
import json
import os
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from openpyxl import Workbook, load_workbook
from PIL import Image
from douk_manager.collector_receipts import ReceiptState, ReceiptStream
from douk_manager.vendor import collector_server as server
from douk_manager.ui.pages.collector_presentation import project_receipt

SESSION='c'*32


def payload():
    return dict(url='https://www.douyin.com/user/SYNTHETIC_RECEIPT_1',nickname='合成回执账号',
                douyin_id='synthetic_receipt',nickname_blank=False,
                client_version=server.VERSION,page_visible=True)


def handler(route,body,*,authorized=True):
    obj=server.Handler.__new__(server.Handler)
    data=json.dumps(body).encode()
    obj.path=route;obj.headers={'Content-Length':str(len(data)), 'X-DouK-Token':server.ACCESS_TOKEN if authorized else 'SYNTHETIC_WRONG'}
    obj.rfile=io.BytesIO(data);obj.wfile=io.BytesIO()
    obj.send_response=Mock();obj.send_header=Mock();obj.end_headers=Mock();obj._cors_headers=Mock()
    obj.do_POST()
    return obj,json.loads(obj.wfile.getvalue())


def receipt(text):
    stream,state=ReceiptStream(SESSION),ReceiptState(SESSION)
    for event in stream.feed(text.encode()):state.accept(event)
    state.problem=stream.problem or state.problem
    return state.snapshot()


class CollectorReceiptServerTests(unittest.TestCase):
    def fixture(self,stack,root):
        settings=root/'settings_master.json';book=root/'录制名单.xlsx'
        settings.write_text(json.dumps({'accounts_urls':[],'cookie':'','run_command':''}),encoding='utf-8')
        wb=Workbook();wb.active.title='Sheet1';wb.active['B1']='合成账号';wb.active['D1']='合成URL'
        wb.active.merge_cells('B2:C2');wb.active.merge_cells('D2:J2');wb.active['A2']='1.A1'
        wb.save(book);wb.close()
        values=dict(BASE_DIR=root,SETTINGS_PATH=settings,EXCEL_PATH=book,TRANSACTION_PATH=root/'transaction.json',
                    BACKUP_STATE_PATH=root/'backup-state.json',GLOBAL_LOCK_PATH=root/'.synthetic.lock',
                    SETTINGS_SIMPLE_BACKUP_PATH=root/'settings_master.json.bak',EXCEL_SIMPLE_BACKUP_PATH=root/'录制名单.xlsx.bak',
                    SETTINGS_BACKUP_DIR=root/'settings_backups',EXCEL_BACKUP_DIR=root/'excel_backups',
                    CATEGORY_PATHS={name:root/f'{name}.txt' for name in server.CATEGORY_NAMES},
                    CATEGORY_BACKUP_DIR=root/'category_backups',SCREENSHOT_DIR=root/'inbox')
        for name,value in values.items():stack.enter_context(patch.object(server,name,value))
        stack.enter_context(patch.dict(os.environ,DOUK_MANAGER_SESSION_CHANNEL='1',DOUK_COLLECTOR_RECEIPT_SESSION=SESSION))
        stack.enter_context(patch.object(server,'_RECEIPT_OBSERVER',None))
        return settings,book

    def test_real_dual_file_add_yields_verified_receipt_and_original_http(self):
        with tempfile.TemporaryDirectory() as directory,ExitStack() as stack:
            settings,book=self.fixture(stack,Path(directory));out=io.StringIO()
            real=server.add_record
            with patch.object(server,'add_record',wraps=real) as action,redirect_stdout(out):
                request,body=handler('/add',payload())
            action.assert_called_once_with(payload())
            self.assertEqual(request.send_response.call_args.args,(200,))
            self.assertTrue(body['ok']);self.assertEqual(body['code'],'ADDED')
            self.assertNotIn('receipt',body);self.assertNotIn('session',body)
            self.assertEqual(len(json.loads(settings.read_text(encoding='utf-8'))['accounts_urls']),1)
            wb=load_workbook(book);self.assertEqual(wb['Sheet1']['D2'].value,payload()['url']);self.assertIsNone(wb['Sheet1']['D2'].hyperlink);wb.close()
            value=receipt(out.getvalue());self.assertFalse(value['problem'])
            self.assertEqual(value['latest']['result']['write'],'verified')
            self.assertEqual(value['latest']['result']['excel_row'],2)

    def test_observation_failure_does_not_change_http_or_business_result(self):
        with tempfile.TemporaryDirectory() as directory,ExitStack() as stack:
            settings,book=self.fixture(stack,Path(directory))
            with patch.object(server,'_receipt_write_line',side_effect=OSError('synthetic log failure')),redirect_stdout(io.StringIO()):
                request,body=handler('/add',payload())
            self.assertEqual(body['code'],'ADDED');self.assertTrue(body['ok'])
            self.assertEqual(request.send_response.call_args.args,(200,))
            self.assertEqual(len(json.loads(settings.read_text(encoding='utf-8'))['accounts_urls']),1)

    def test_real_commit_failure_reports_explicit_restore_without_success(self):
        with tempfile.TemporaryDirectory() as directory,ExitStack() as stack:
            settings,book=self.fixture(stack,Path(directory));before=(settings.read_bytes(),book.read_bytes())
            replace=os.replace;failed=False
            def fail_once(source,target):
                nonlocal failed
                if Path(target)==settings and not failed:
                    failed=True;raise PermissionError('synthetic commit denied')
                return replace(source,target)
            out=io.StringIO()
            with patch.object(server.os,'replace',side_effect=fail_once),redirect_stdout(out):
                request,body=handler('/add',payload())
            self.assertTrue(failed);self.assertFalse(body['ok']);self.assertEqual(body['stage'],'write')
            self.assertEqual(request.send_response.call_args.args,(200,))
            self.assertIs(body['details']['restore']['settings_restored'],True)
            self.assertIs(body['details']['restore']['excel_restored'],True)
            self.assertEqual((settings.read_bytes(),book.read_bytes()),before)
            view=project_receipt(receipt(out.getvalue()))
            self.assertIn('写入失败',view['title']);self.assertIn('已确认恢复',view['title'])
            self.assertNotEqual(view['tone'],'success')

    def test_original_precheck_error_and_json_response_are_preserved(self):
        with tempfile.TemporaryDirectory() as directory,ExitStack() as stack:
            self.fixture(stack,Path(directory));out=io.StringIO()
            error=server.CollectorError('EXCEL_LOCKED','合成文件占用',details={'path':'SYNTHETIC_ONLY'})
            with patch.object(server,'add_record',side_effect=error) as action,redirect_stdout(out):
                request,body=handler('/add',payload())
            action.assert_called_once();self.assertEqual(body,error.response())
            self.assertEqual(request.send_response.call_args.args,(200,))
            self.assertEqual(receipt(out.getvalue())['latest']['result']['write'],'not_started')

    def test_invalid_or_background_requests_do_not_enter_observation(self):
        with tempfile.TemporaryDirectory() as directory,ExitStack() as stack:
            self.fixture(stack,Path(directory));out=io.StringIO()
            with patch.object(server,'add_record') as action,redirect_stdout(out):
                for body,auth in ((payload(),False),({**payload(),'client_version':'OLD'},True),({**payload(),'page_visible':False},True)):
                    request,result=handler('/add',body,authorized=auth)
                    self.assertFalse(result['ok']);self.assertEqual(request.send_response.call_args.args,(409,))
            action.assert_not_called();self.assertIsNone(receipt(out.getvalue())['latest'])

    def test_real_screenshot_save_uses_synthetic_pixels_and_remains_in_inbox(self):
        with tempfile.TemporaryDirectory() as directory,ExitStack() as stack:
            root=Path(directory);self.fixture(stack,root);out=io.StringIO()
            with redirect_stdout(out):
                _,body=handler('/add',payload())
                image=Image.new('RGB',(800,600),'white')
                stack.enter_context(patch.object(server,'foreground_chrome_capture_box',return_value=((0,0,800,600),{'dpi':96,'tab_strip_crop_px':42})))
                grab=stack.enter_context(patch.object(server.ImageGrab,'grab',return_value=image))
                stack.enter_context(patch.object(server,'remove_chrome_bookmarks_bar',return_value=(image,{'bookmarks_bar_remove_px':0,'address_bar_keep_px':48})))
                shot={**payload(),'number_text':'A1','expected_url':payload()['url'],'current_url':payload()['url']}
                _,body=handler('/account-screenshot',shot)
            self.assertEqual(body['code'],'SCREENSHOT_SAVED');grab.assert_called_once()
            self.assertTrue((root/'inbox/A1.jpg').is_file())
            view=project_receipt(receipt(out.getvalue()))
            self.assertEqual(view['tiles'][2]['title'],'已保存到收件箱')
            self.assertNotIn('已归档',view['tiles'][2]['title'])
