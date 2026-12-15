import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class LogTest(unittest.TestCase):
    def test_protocol(self):
        with tempfile.TemporaryDirectory() as home:
            def run(*args, ok=True):
                r = subprocess.run([sys.executable, 'skydive/scripts/log.py', *args],
                                   env=dict(os.environ, HOME=home), capture_output=True, text=True)
                self.assertEqual(r.returncode == 0, ok, r.stderr)
                if not ok:
                    self.assertEqual(r.stdout, '')
                return r.stdout.strip()

            log = Path(home) / 'Skydive.txt'
            token = run('send', 'check')
            self.assertEqual(log.stat().st_mode & 0o777, 0o600)
            original = log.read_bytes()
            args = ('wait', token, '--timeout', '0')
            for suffix in ['', 'partial', 'answer\nCOMPLETE other', 'COMPLETE '+token,
                           'answer\nCOMPLETE '+token+'\nmore']:
                log.write_bytes(original + suffix.encode())
                run(*args, ok=False)
                run('send', 'other', ok=False)
            log.write_bytes(original + f'one\ntwo\nCOMPLETE {token}\n'.encode())
            run('send', 'unread', ok=False)
            self.assertEqual(run(*args), 'one\ntwo')
            new = run('send', 'again')
            run(*args, ok=False)
            run('wait', new, '--timeout', '0', ok=False)
            log.write_bytes(b'edited')
            run('wait', new, '--timeout', '0', ok=False)


if __name__ == '__main__':
    unittest.main()
