import argparse
import copy
import importlib.util
import json
from pathlib import Path, PurePosixPath
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import fanqie_daily as app


def book(**overrides):
    row = {'title':'系统觉醒','author':'测试作者','book_id':'123','url':'https://fanqienovel.com/page/123','channel':'male','rank_type':'new','category':'都市脑洞','category_id':'262','source_url':'https://fanqienovel.com/rank/1_1_262','rank':1,'reads':70000,'word_count':300000,'rating':None,'favorites':None,'shelf_time':None,'tags':['系统'],'intro':'重生以后觉醒系统。'}
    row.update(overrides)
    return row


def snapshot(day, *rows):
    return {'schema_version':1,'date':day,'complete':True,'demo':False,'records':list(rows)}


def compare(now=None, old=None, old_date='2026-12-10'):
    return app.compare(snapshot('2026-12-11',now or book()),snapshot(old_date,old or book(rank=11,reads=50000)))[0]


class NumberTests(unittest.TestCase):
    def test_units(self):
        for raw, expected in [('2.5万',25000),('1.2亿',120000000),('30万字',300000),('1,234人',1234),('在读 2万人',20000),('2.5k',2500),('０',0),(0,0)]:
            with self.subTest(raw=raw):
                self.assertEqual(app.number(raw),expected)

    def test_missing_or_bounds_are_unknown(self):
        for value in [None,'','--','暂无','未上榜','<1万','1万+','-1','Infinity',True,float('nan')]:
            with self.subTest(value=value):
                self.assertIsNone(app.number(value))

    def test_real_rank_read_count_wins_placeholder(self):
        raw = {'bookName':'书','author':'作者','readCount':'0','read_count':'20345','wordNumber':'300000','currentPos':12,'lastPublishTime':'1796918433'}
        normalized = app.normalize(raw,book(),1)
        self.assertEqual(normalized['reads'],20345)
        self.assertEqual(normalized['rank'],12)
        self.assertIsNone(normalized['shelf_time'])


class DeltaTests(unittest.TestCase):
    def test_exact_boundaries(self):
        row = compare()
        self.assertTrue(row['potential'])
        self.assertEqual(row['rank_change'],10)
        self.assertEqual(row['daily_reads_delta'],20000)

    def test_over_word_limit_rejected(self):
        self.assertFalse(compare(book(word_count=300001))['potential'])

    def test_missing_words_rejected(self):
        self.assertFalse(compare(book(word_count=None))['potential'])

    def test_below_both_thresholds(self):
        self.assertFalse(compare(book(reads=69999,rank=2))['potential'])

    def test_rank_only_and_reads_only(self):
        self.assertTrue(compare(book(reads=None))['potential'])
        self.assertTrue(compare(book(rank=10))['potential'])

    def test_new_observation_has_no_invented_prior(self):
        row = compare(old=book(title='另一本书'))
        self.assertIsNone(row['daily_reads_delta'])
        self.assertIsNone(row['rank_change'])
        self.assertFalse(row['potential'])

    def test_first_day(self):
        row = app.compare(snapshot('2026-12-11',book()),None)[0]
        self.assertFalse(row['potential'])
        self.assertIsNone(row['daily_reads_delta'])

    def test_gap_is_not_daily(self):
        row = compare(old_date='2026-12-08')
        self.assertEqual(row['interval_days'],3)
        self.assertEqual(row['period_reads_delta'],20000)
        self.assertIsNone(row['daily_reads_delta'])
        self.assertFalse(row['potential'])

    def test_decline_is_negative(self):
        row = compare(book(reads=30000,rank=12))
        self.assertEqual(row['daily_reads_delta'],-20000)
        self.assertEqual(row['rank_change'],-1)
        self.assertFalse(row['potential'])

    def test_unknown_is_not_zero_but_real_zero_counts(self):
        self.assertIsNone(compare(old=book(reads=None))['daily_reads_delta'])
        self.assertEqual(compare(old=book(reads=0))['daily_reads_delta'],70000)

    def test_only_same_scope_rank_comparison(self):
        for field, value in [('rank_type','read'),('channel','female'),('category','悬疑脑洞')]:
            with self.subTest(field=field):
                row = compare(book(reads=50500),book(**{field:value,'rank':30,'reads':50000}))
                self.assertIsNone(row['rank_change'])
                self.assertFalse(row['potential'])

    def test_import_without_category_id_matches_by_name(self):
        row = compare(old=book(category_id='',rank=11,reads=50000))
        self.assertEqual(row['rank_change'],10)

    def test_author_is_part_of_identity(self):
        self.assertIsNone(compare(old=book(author='另一作者'))['daily_reads_delta'])

    def test_identity_normalizes_whitespace_and_width(self):
        self.assertEqual(app.identity(book(title='ＡＢＣ　 书')),app.identity(book(title='ABC 书')))

    def test_conflicting_book_ids_block_comparison(self):
        self.assertFalse(compare(old=book(book_id='456'))['potential'])
        current = snapshot('2026-12-11',book(),book(book_id='456',rank_type='read'))
        self.assertFalse(any(r['potential'] for r in app.compare(current,snapshot('2026-12-10',book(reads=100)))))

    def test_duplicate_scoped_rows_block_false_positive(self):
        current = snapshot('2026-12-11',book(),book())
        self.assertFalse(any(r['potential'] for r in app.compare(current,snapshot('2026-12-10',book(rank=30,reads=100)))))

    def test_cross_rank_conflicting_counts_not_maximized(self):
        old = snapshot('2026-12-10',book(rank_type='read',reads=100),book(category='另一个分类',rank_type='read',reads=200))
        row = app.compare(snapshot('2026-12-11',book()),old)[0]
        self.assertIsNone(row['previous_reads'])

    def test_import_to_live_source_change_requires_new_baseline(self):
        now = snapshot('2026-12-11',book())
        old = snapshot('2026-12-10',book(rank=30,reads=0))
        now['source'] = {'rank_basis':'public_web_app2503'}
        old['source'] = {'rank_basis':'imported_json_unspecified'}
        result = app.compare(now,old)[0]
        self.assertFalse(result['potential'])
        self.assertIsNone(result['daily_reads_delta'])
        self.assertIsNone(result['rank_change'])


class WorkflowTests(unittest.TestCase):
    def test_latest_two_distinct_dates(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for day in ['2026-12-02','2026-12-10','2026-12-11']:
                app.atomic_json(root/('daily_'+day.replace('-','')+'.json'),snapshot(day,book()))
            now, old = app.load_snapshots(root)
            self.assertEqual(now['date'],'2026-12-11')
            self.assertEqual(old['date'],'2026-12-10')

    def test_incomplete_snapshot_is_not_used(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            app.atomic_json(root/'daily_20261210.json',snapshot('2026-12-10',book()))
            bad = snapshot('2026-12-11',book())
            bad['complete'] = False
            app.atomic_json(root/'daily_20261211.json',bad)
            now, old = app.load_snapshots(root)
            self.assertEqual(now['date'],'2026-12-10')
            self.assertIsNone(old)

    def test_excel_roundtrip_and_injection_protection(self):
        from openpyxl import load_workbook
        with tempfile.TemporaryDirectory() as folder:
            now = snapshot('2026-12-11',book(title='=HYPERLINK("bad")'))
            old = snapshot('2026-12-10',book(title='=HYPERLINK("bad")',reads=50000,rank=11))
            rows = app.compare(now,old)
            path = Path(folder)/'test.xlsx'
            app.write_report(path,now,old,rows)
            wb = load_workbook(path)
            self.assertEqual(wb.sheetnames,['今日黑马飙升榜','全量榜单明细','高频热词统计'])
            ws = wb['全量榜单明细']
            self.assertEqual(ws['G8'].data_type,'s')
            self.assertEqual(ws['G8'].value,'=HYPERLINK("bad")')
            self.assertEqual(ws['P8'].value,20000)
            self.assertEqual(ws['V8'].hyperlink.target,'https://fanqienovel.com/page/123')
            self.assertEqual(len(ws.conditional_formatting),1)
            self.assertEqual(ws.freeze_panes,'I8')
            self.assertIsNone(ws['J8'].value)
            wb.close()

    def test_hotwords_deduplicate_cross_list_books(self):
        rows, method = app.hotwords([book(),book(rank_type='read')])
        word = next(row for row in rows if row['word']=='系统')
        self.assertEqual(word['books'],1)
        self.assertEqual(word['share'],1)

    def test_import_keeps_days_and_flat_category_ranks(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            incoming = root/'input'
            incoming.mkdir()
            payload = {'date':'20261210','books':[{'title':'书一','author':'甲','reads':'2万','category':'分类一'},{'title':'书二','author':'乙','reads':'3万','category':'分类二'}]}
            app.atomic_json(incoming/'fanqie_male_new_ranks_20261210.json',payload)
            args = argparse.Namespace(input_dir=incoming,data_dir=root/'data',replace=False)
            app.import_snapshots(args)
            now, _ = app.load_snapshots(args.data_dir)
            self.assertEqual([row['rank'] for row in now['records']],[1,1])
            self.assertIsNone(now['records'][0]['word_count'])

    def test_public_pagination_validates_version_and_deduplication(self):
        args = argparse.Namespace(sleep=1,timeout=10,retries=0,limit=20)
        collector = app.Collector(args,None)
        raw = lambda index: {'title':str(index),'author':'作者','bookid':str(index),'currentPos':index,'reads':100,'wordNumber':100000}
        state = {'rank':{'rankVersion':'v1','total_num':30},'books':[dict(raw(i),bookid='SSR'+str(i)) for i in range(1,11)]}
        class Scraper:
            decode_text = staticmethod(lambda text:text)
            _extract_books = staticmethod(lambda state:state['books'])
            _normalize_book = staticmethod(lambda raw,cat:{})
        collector.scraper = Scraper()
        target = {key:book()[key] for key in ['channel','rank_type','category','category_id','source_url']}
        page = {'code':0,'data':{'rankVersion':'v1','book_list':[raw(i) for i in range(11,21)]}}
        first_page = {'code':0,'data':{'rankVersion':'v1','total_num':30,'book_list':[raw(i) for i in range(1,11)]}}
        with patch.object(collector,'state',return_value=('',state)), patch.object(collector,'fetch',side_effect=[json.dumps(first_page),json.dumps(page)]) as fetch:
            rows, audit = collector.books(target)
            self.assertEqual(len(rows),20)
            self.assertEqual(rows[0]['book_id'],'1')
            self.assertEqual(fetch.call_count,2)
            self.assertIn('rank_version=v1',fetch.call_args.args[0])
        page['data']['rankVersion'] = 'v2'
        with patch.object(collector,'state',return_value=('',copy.deepcopy({'rank':{'rankVersion':'v1','total_num':30},'books':[raw(i) for i in range(1,11)]}))), patch.object(collector,'fetch',return_value=json.dumps(page)):
            with self.assertRaisesRegex(ValueError,'版本'):
                collector.books(target)

    def test_explicit_short_public_page_is_end_of_available_data(self):
        args = argparse.Namespace(sleep=1,timeout=10,retries=0,limit=30)
        class Scraper:
            decode_text = staticmethod(lambda text:text)
            _extract_books = staticmethod(lambda state:state['books'])
            _normalize_book = staticmethod(lambda raw,cat:{})
        collector = app.Collector(args,Scraper())
        target = {key:book()[key] for key in ['channel','rank_type','category','category_id','source_url']}
        rows = [{'title':str(i),'author':'作者','bookid':str(i),'currentPos':i,'reads':100} for i in range(1,4)]
        state = {'rank':{'rankVersion':'v1','total_num':100},'books':rows}
        page = {'code':0,'data':{'rankVersion':'v1','total_num':100,'book_list':rows}}
        with patch.object(collector,'state',return_value=('',state)), patch.object(collector,'fetch',return_value=json.dumps(page)):
            output, audit = collector.books(target)
            self.assertEqual(len(output),3)
            self.assertTrue(audit['source_exhausted'])
            self.assertEqual(audit['requested'],30)

    def test_failed_collection_preserves_existing_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            args = argparse.Namespace(data_dir=Path(folder),channels=list(app.CHANNELS),ranks=list(app.RANKS),categories=[],limit=30,details='none',retries=0)
            day = app.datetime.now(app.CN_TZ).strftime('%Y%m%d')
            existing = Path(folder)/f'daily_{day}.json'
            existing.write_text('previous valid contents',encoding='utf-8')
            target = {key:book()[key] for key in ['channel','rank_type','category','category_id','source_url']}
            with patch.object(app,'get_upstream',return_value=object()), patch.object(app.Collector,'discover',return_value=[target]), patch.object(app.Collector,'books',side_effect=ValueError('test failure')):
                with self.assertRaises(RuntimeError):
                    app.collect(args)
            self.assertEqual(existing.read_text(encoding='utf-8'),'previous valid contents')
            self.assertEqual(len(list((Path(folder)/'failures').glob('*.json'))),1)

    def test_macos_plist_has_fixed_calendar_and_absolute_arguments(self):
        spec = importlib.util.spec_from_file_location('installer',ROOT/'install_macos_launchd.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        config = module.make_plist(PurePosixPath('/Users/test/Fanqie Daily'))
        self.assertEqual(config['StartCalendarInterval'],{'Hour':9,'Minute':0})
        self.assertEqual(config['ProgramArguments'][0],'/Users/test/Fanqie Daily/.venv/bin/python')


if __name__ == '__main__':
    unittest.main()
