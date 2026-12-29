"""Run a two-page export test on user-supplied SOR files in a temporary directory."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from pypdf import PdfReader
from export_engine import collect, export, match_metadata


def check(folder):
    files = collect([folder], False)[:2]
    if not files:
        raise ValueError('请提供直接包含 SOR 文件的目录。')
    with TemporaryDirectory() as temp:
        for hide,metres in ((True,True),(False,True),(True,False),(False,False)):
            pdf = Path(temp) / f'sample-{hide}-{metres}.pdf'
            info = export(files, pdf, lambda *_: None, hide_page_numbers=hide, metres=metres)
            assert info['files'] == len(files)
            r = PdfReader(pdf)
            assert len(r.pages) == info['pages']
            for i, pg in enumerate(r.pages, 1):
                text = ''.join(pg.extract_text().split())
                assert (f'第{i}页' in text) == (not hide)
                assert ('距离以m计' in text) == metres
                assert ('距离以km计' in text) == (not metres)
                assert 'dB/km' in text
            r.close()
            print('隐藏页码' if hide else '保留页码', '通过', info)
            if info['pages'] != len(files):
                print('样本有续页，跳过仅适用于每条记录一页的核对测试。')
                continue
            for remove in (True, False):
                checked = Path(temp) / f'checked-{hide}-{remove}-{metres}.pdf'
                export(files, checked, lambda *_: None, pdf, remove)
                with PdfReader(checked) as result:
                    leaves = [node for group in result.outline if isinstance(group, list)
                              for node in group]
                    assert len(leaves) == len(files) == len(result.pages)
                    for i, node in enumerate(leaves):
                        dest = result.get_destination_page_number(node)
                        assert dest is not None and node.title == files[dest][1].stem
                        text = ''.join(result.pages[dest].extract_text().split())
                        assert (f'第{dest+1}页' in text) == (not hide and not remove)
                        assert '距离以m计' in text and 'dB/km' in text
                        assert '位置(m)' in text and '区段长度(m)' in text
                    assert sorted(result.get_destination_page_number(n) for n in leaves) == list(range(len(files)))
                print('重新核对书签和页码通过', hide, remove)
    stamp = '2025-01-01 12:00:00'
    fields = dict(timestamp=stamp, wavelength_nm=1550, pulse_ns=25)
    text = f'sample[1550nm 25ns].sor\n{stamp}\n波长 1550 nm\n脉宽 50 ns'
    try:
        match_metadata(text, fields, 1, 'sample.sor')
    except ValueError as exc:
        assert '脉宽' in str(exc)
    else:
        raise AssertionError('脉宽不一致时应停止核对')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('folder')
    check(parser.parse_args().folder)
