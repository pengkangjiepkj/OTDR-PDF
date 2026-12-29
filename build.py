"""Build the Windows GUI with the supplied PyInstaller specification."""
from pathlib import Path
import subprocess
import sys


if __name__ == '__main__':
    here = Path(__file__).resolve().parent
    if sys.platform != 'win32' or sys.version_info < (3, 12):
        raise SystemExit('请在 Windows 上使用 Python 3.12。')
    spec = here / 'SOR批量导出_v2.1.spec'
    subprocess.run([sys.executable, '-m', 'PyInstaller', '--noconfirm', str(spec)],
                   cwd=here, check=True)
    print(here / 'dist' / 'SOR批量导出_v2.1.exe')
