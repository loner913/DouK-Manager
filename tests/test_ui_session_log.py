from pathlib import Path
import unittest
from unittest.mock import patch
from douk_manager.ui.session_log import SessionLog
from test_search_index_readonly import temporary_root


class UiSessionLogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = temporary_root(); self.root = Path(self.tmp.name)

    def model(self, kind="queue", identity=None):
        return SessionLog(self.root/"Logs/Manager", self.root, kind, session_id=identity)

    def test_lazy_unique_channels_and_sessions_never_overwrite(self):
        a,b,c = self.model(identity="one"),self.model("collector","one"),self.model()
        self.assertFalse(a.path.parent.exists())
        a.record("甲");b.record("乙");c.record("丙")
        self.assertEqual(len({a.path,b.path,c.path}),3)
        collision=self.model(identity="one");before=a.path.read_bytes();collision.record("拒绝覆盖")
        self.assertTrue(collision.failed);self.assertEqual(a.path.read_bytes(),before)

    def test_limit_and_full_file_at_boundaries_and_multiline_event(self):
        for n in (0,1,4999,5000,5001,10000):
            m=self.model();text="\n".join(f"条目{i}" for i in range(n));s=m.record(text)
            self.assertEqual((s.total,s.kept,s.saved),(n,min(n,5000),n))
            if n:self.assertIn(text,m.path.read_text(encoding="utf-8"))
            else:self.assertFalse(m.path.exists())

    def test_replace_keeps_history_but_resets_current_fragment(self):
        m=self.model("collector");m.record("原片段1\n原片段2");s=m.record("迁移1\n迁移2\n迁移3",replace=True)
        self.assertEqual((s.total,s.current,s.saved,s.prior),(5,3,5,2))
        content=m.path.read_text(encoding="utf-8")
        self.assertIn("原片段1\n原片段2",content);self.assertIn("迁移1\n迁移2\n迁移3",content)
        s=m.record("",replace=True);self.assertEqual((s.total,s.current,s.saved),(5,0,5));self.assertEqual(m.openable_path(),m.path)

    def test_failed_first_write_retains_unbounded_display_and_does_not_retry(self):
        m=self.model()
        with patch.object(m,"_write",side_effect=OSError("合成磁盘故障")) as write:
            s=m.record("\n".join(str(i) for i in range(5001)))
            self.assertTrue(s.failed);self.assertEqual((s.kept,s.saved),(5001,0))
            s=m.record("后续消息");self.assertEqual(s.kept,5002);write.assert_called_once()

    def test_partial_write_flush_and_close_failures_never_claim_saved(self):
        original=Path.open
        for failure in ("short","flush","close"):
            m=self.model();m.record("已确认前缀");confirmed=m.saved
            class Fault:
                def __init__(self,handle):self.handle=handle
                def __enter__(self):return self
                def __getattr__(self,n):return getattr(self.handle,n)
                def write(self,data):
                    result=self.handle.write(data)
                    return result-1 if failure=="short" else result
                def flush(self):
                    if failure=="flush":raise OSError("合成flush失败")
                    self.handle.flush()
                def __exit__(self,*args):
                    self.handle.close()
                    if failure=="close":raise OSError("合成close失败")
            def opened(path,*args,**kwargs):
                handle=original(path,*args,**kwargs)
                return Fault(handle) if path==m.path and args and args[0]=="r+b" else handle
            with patch.object(Path,"open",opened):s=m.record("未确认尾部")
            self.assertTrue(s.failed,failure);self.assertEqual(s.saved,confirmed)
            self.assertEqual(m.openable_path(),m.path)

    def test_failure_after_head_eviction_counts_only_retained_blocks(self):
        m=self.model();m.record("\n".join(f"原文{i}" for i in range(6000)))
        with patch.object(m,"_write",side_effect=OSError("合成存档失败")):
            s=m.record("\n".join(f"新增{i}" for i in range(100)))
        self.assertEqual((s.total,s.current,s.kept,s.saved,s.first),(6100,6100,5100,6000,1001))
        s=m.record("后续消息");self.assertEqual(s.kept,5101)
        self.assertIn("原文0\n",m.path.read_text(encoding="utf-8"))
        s=m.record("替换反馈",replace=True);self.assertEqual(s.kept,1)

    def test_missing_replaced_or_truncated_file_is_not_recreated_or_appended(self):
        for action in ("missing","replace","truncate"):
            m=self.model();m.record("受保护原文")
            if action=="missing":m.path.unlink()
            elif action=="replace":m.path.unlink();m.path.write_text("别的文件",encoding="utf-8")
            else:m.path.write_text("",encoding="utf-8")
            before=m.path.read_bytes() if m.path.exists() else None
            m.record("不得补写");self.assertTrue(m.failed)
            self.assertEqual(m.path.read_bytes() if m.path.exists() else None,before)

    def test_escaping_directory_is_rejected_before_creation(self):
        m=SessionLog(self.root/"outside/Logs",self.root/"home","queue")
        m.record("越界拒绝")
        self.assertTrue(m.failed);self.assertFalse((self.root/"outside").exists())

    def test_unicode_html_looking_and_long_single_paragraph_are_lossless(self):
        m=self.model();text="<table>中文与emoji😀</table>"+"长"*100000
        s=m.record(text)
        self.assertEqual((s.total,s.kept,s.saved),(1,1,1))
        self.assertIn(text,m.path.read_text(encoding="utf-8"))

    def test_encoding_failure_does_not_escape_or_claim_full_save(self):
        m=self.model();s=m.record("\ud800")
        self.assertTrue(s.failed);self.assertEqual(s.saved,0);self.assertIsNone(m.openable_path())

    def test_open_missing_file_never_creates_a_directory(self):
        m=self.model();m.record("甲");m.path.unlink();m.directory.rmdir()
        self.assertIsNone(m.openable_path());self.assertFalse(m.directory.exists());self.assertTrue(m.failed)
