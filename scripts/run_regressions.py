"""Run local application regressions; pass --browser for the Chrome workflow."""

import argparse
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--browser',action='store_true',
                        help='Run Chrome using QA_CHROME and QA_PLAYWRIGHT_MODULE. Set QA_JOURNAL_PDF to test journal recovery.')
    args = parser.parse_args()
    env = dict(os.environ)
    commands = [[sys.executable,'-m','unittest','discover','-s','tests','-p','test_*.py'],
                ['node','--test','tests/test_frontend.mjs','tests/test_citations.mjs','tests/test_template_layout.mjs']]
    if args.browser:
        if not env.get('QA_CHROME'):
            parser.error('--browser requires QA_CHROME to name the Chrome executable')
        env['QA_PYTHON'] = sys.executable
        if not env.get('QA_CMDS_DOCX'):
            sys.path[:0] = [str(ROOT),str(ROOT/'tests')]
            from test_cross_format import fixture_docx
            folder = Path(env.get('QA_OUTPUT',ROOT/'output/stabilization')).resolve()
            folder.mkdir(parents=True,exist_ok=True)
            (folder/'word-fixture.docx').write_bytes(fixture_docx())
        commands.extend([
            ['node','tests/test_roundtrip_browser.cjs'],
            ['node','tests/test_ps9_browser.cjs'],
            ['node','tests/test_pulse_browser.cjs'],
        ])
    return int(any(result != 0 for result in [subprocess.run(cmd,cwd=ROOT,env=env,check=False).returncode for cmd in commands]))


if __name__=='__main__':
    raise SystemExit(main())
