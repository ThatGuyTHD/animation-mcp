"""Windows reader locks must not randomly discard completed session updates."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from animation_mcp import sessions


def denied(code):
    error=PermissionError(13,'test replacement denial');error.winerror=code
    return error


class AtomicStateTests(unittest.TestCase):
    def test_transient_windows_reader_locks_retry_without_exposing_partial_json(self):
        replace=sessions.os.replace
        for code in (32,33):
            with self.subTest(code=code),tempfile.TemporaryDirectory() as directory:
                path=Path(directory)/'state.json';path.write_text('{"revision":1}',encoding='utf-8')
                calls=[]
                def sometimes_locked(source,target):
                    calls.append((source,target))
                    self.assertEqual(json.loads(path.read_text(encoding='utf-8')),{'revision':1})
                    self.assertEqual(json.loads(Path(source).read_text(encoding='utf-8')),{'revision':2})
                    if len(calls)<3:raise denied(code)
                    replace(source,target)
                with patch.object(sessions.os,'replace',side_effect=sometimes_locked),patch.object(sessions.time,'sleep') as sleep:
                    sessions.atomic_json(path,{'revision':2})
                self.assertEqual(sleep.call_count,2)
                self.assertEqual(json.loads(path.read_text(encoding='utf-8')),{'revision':2})
                self.assertEqual(list(Path(directory).glob('*.tmp')),[])

    def test_persistent_reader_lock_is_bounded_and_preserves_previous_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'state.json';path.write_text('{"revision":1}',encoding='utf-8')
            with patch.object(sessions.os,'replace',side_effect=denied(32)) as replace,patch.object(sessions.time,'sleep') as sleep:
                with self.assertRaises(PermissionError):sessions.atomic_json(path,{'revision':2})
            self.assertEqual(replace.call_count,7)
            self.assertAlmostEqual(sum(c.args[0] for c in sleep.call_args_list),.63)
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')),{'revision':1})
            self.assertEqual(list(Path(directory).glob('*.tmp')),[])

    def test_real_access_denial_is_not_retried(self):
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'state.json'
            with patch.object(sessions.os,'replace',side_effect=denied(5)) as replace,patch.object(sessions.time,'sleep') as sleep:
                with self.assertRaises(PermissionError):sessions.atomic_json(path,{'revision':2})
            self.assertEqual(replace.call_count,1);sleep.assert_not_called()
            self.assertFalse(path.exists());self.assertEqual(list(Path(directory).glob('*.tmp')),[])


if __name__=='__main__':unittest.main()
