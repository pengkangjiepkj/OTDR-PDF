"""Launch the interactive app, or export an explicitly specified batch with --out."""
import sys
from pathlib import Path

def main():
    args=sys.argv[1:]
    if '--out' not in args:
        from sor_gui import main as gui
        gui(args)
        return 0
    import argparse
    from export_engine import collect,export
    p=argparse.ArgumentParser()
    p.add_argument('--out',required=True)
    p.add_argument('--original')
    p.add_argument('--show-page-numbers',action='store_true')
    p.add_argument('--keep-units',action='store_true',help='直接导出使用千米，核对 PDF 时保留原单位')
    p.add_argument('--recursive',action='store_true')
    p.add_argument('folders',nargs='+')
    a=p.parse_args(args)
    def progress(i,n,msg):
        if sys.stdout:
            print(msg,flush=True)
    try:
        result=export(collect(a.folders,a.recursive),a.out,progress,a.original,not a.show_page_numbers,not a.keep_units)
        if sys.stdout:
            print(result)
        return 0
    except Exception as e:
        if sys.stderr:
            print(e,file=sys.stderr)
        return 1

if __name__=='__main__':
    sys.exit(main())
