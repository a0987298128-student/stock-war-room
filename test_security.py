import unittest, socket, urllib.error, json
from unittest.mock import patch, Mock
from safe_net import validate_url, resolve_public, get, safe_xml
from article_access import public_news
from market_data import iso, is_closed, previous_trade, calendar, parse_calendar
from datetime import date, datetime
from contextlib import redirect_stdout
from pathlib import Path
import io, tempfile
import update_data
import market_data

class SecurityTests(unittest.TestCase):
    def test_https_allowlist(self):
        self.assertEqual(validate_url('https://www.reuters.com/a',{'reuters.com'}).hostname,'www.reuters.com')
        for u in ['http://reuters.com/a','https://reuters.com.evil.test/','https://evil.test/reuters.com','https://reuters.com@evil.test/','https://user@reuters.com/','https://reuters.com:444/','https://127.0.0.1/','file:///etc/passwd','https://reuters.com/\nfoo','https://reuters.com/#x','https://reuters.com\\@evil.test/']:
            with self.subTest(u=u),self.assertRaises(ValueError): validate_url(u,{'reuters.com'})
    def test_dns_private(self):
        for ip in ['127.0.0.1','10.0.0.1','169.254.169.254','::1','fc00::1','::ffff:127.0.0.1','224.0.0.1','100.64.0.1']:
            with patch('safe_net.socket.getaddrinfo',return_value=[(0,0,0,'',(ip,443))]), self.assertRaises(ValueError): resolve_public('reuters.com')
    def test_dns_public(self):
        with patch('safe_net.socket.getaddrinfo',return_value=[(0,0,0,'',('8.8.8.8',443))]): self.assertEqual(resolve_public('example.com'),['8.8.8.8'])
    def test_redirect_blocked(self):
        c=Mock();c.getresponse.return_value.status=302
        with patch('safe_net.resolve_public',return_value=['8.8.8.8']),patch('safe_net.PinnedHTTPS',return_value=c) as factory, self.assertRaises(urllib.error.HTTPError): get('https://example.com/a',{'example.com'})
        factory.assert_called_once(); c.close.assert_called_once()
    def test_size_cap(self):
        c=Mock();r=c.getresponse.return_value;r.status=200;r.getheader.side_effect=lambda name,default: default;r.read1.return_value=b'x'*11
        with patch('safe_net.resolve_public',return_value=['8.8.8.8']),patch('safe_net.PinnedHTTPS',return_value=c),self.assertRaises(ValueError): get('https://example.com/a',{'example.com'},cap=10)
    def test_xml_entities(self):
        for x in [b'<!DOCTYPE rss [<!ENTITY a SYSTEM "file:///etc/passwd">]><rss>&a;</rss>',b'<rss>\x00</rss>']:
            with self.assertRaises(ValueError): safe_xml(x)
        self.assertEqual(safe_xml(b'<rss/>').tag,'rss')
    def test_no_full_text_public(self):
        self.assertEqual(public_news([{'id':'N01','body_excerpt':'secret body','rss_summary':'secret summary','title':'title'}]),[{'id':'N01','title':'title'}])
    def test_calendar(self):
        self.assertEqual(iso('1151209'),'2026-12-09');self.assertTrue(is_closed(date(2026,12,25),{'2026-12-25'}));self.assertEqual(previous_trade(date(2026,12,28),{'2026-12-25'}),date(2026,12,24))

    def test_calendar_wrong_year_fallback(self):
        with patch('market_data.js',return_value={'stat':'ok','data':[['2027-01-01','休市','']]}):
            closed=calendar(2026)
        self.assertEqual(len(closed),24)
        self.assertTrue(is_closed(date(2026,12,25),closed))
        self.assertFalse(is_closed(date(2026,12,10),closed))
        self.assertFalse(is_closed(date(2026,2,11),closed))
        self.assertTrue(is_closed(date(2026,2,12),closed))
        self.assertEqual(previous_trade(date(2026,2,23),closed),date(2026,2,11))

    def test_calendar_unknown_year_fails_closed(self):
        with patch('market_data.js',side_effect=OSError), self.assertRaises(RuntimeError):
            calendar(2028)

    def test_calendar_mixed_year_rejected(self):
        with self.assertRaises(ValueError):
            parse_calendar({'stat':'ok','data':[['2026-01-01','休市',''],['2027-01-01','休市','']]},2026)

    def test_calendar_live_priority(self):
        dates=['2026-01-01','2026-02-12','2026-02-13','2026-02-16','2026-02-17','2026-02-18','2026-02-19','2026-02-20','2026-12-25','2026-02-11']
        rows=[[day,'農曆春節前最後交易日' if day=='2026-02-11' else '休市',''] for day in dates]
        with patch('market_data.js',return_value={'stat':'ok','data':rows}):
            self.assertEqual(calendar(2026),set(dates)-{'2026-02-11'})

class WorkflowRegressionTests(unittest.TestCase):
    def test_verify_entrypoint_uses_calendar_snapshot(self):
        now = datetime(2026, 12, 10, 8, tzinfo=update_data.TZ)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'daily_prompt.txt').write_text('2330', encoding='utf-8')
            (root/'data.json').write_text('original', encoding='utf-8')
            output = io.StringIO()
            with patch('sys.argv', ['update_data.py', 'verify']), patch('update_data.ROOT', root), patch('update_data.datetime') as clock, patch('market_data.js', return_value={'stat':'ok','data':[['2027-01-01','休市','']]}), patch('update_data.fetch_market', return_value=[]), patch('update_data.generate') as generate, patch('update_data.save_report') as save, redirect_stdout(output):
                clock.now.return_value = now
                update_data.main()
                generate.assert_not_called()
                save.assert_not_called()
            self.assertIn('TWSE calendar: 24 verified rows', output.getvalue())
            self.assertEqual((root/'data.json').read_text(), 'original')

    def test_verify_calendar_failure_is_not_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'daily_prompt.txt').write_text('2330', encoding='utf-8')
            with patch('sys.argv', ['update_data.py','verify']), patch('update_data.ROOT', root), patch('update_data.calendar', side_effect=RuntimeError('secret details')), patch('update_data.fetch_market', return_value=[]), redirect_stdout(io.StringIO()) as output, self.assertRaises(RuntimeError):
                update_data.main()
            self.assertIn('unavailable (RuntimeError)', output.getvalue())
            self.assertNotIn('secret details', output.getvalue())

    def test_daily_entrypoint_holiday_skips_generation(self):
        now = datetime(2026,12,25,8,tzinfo=update_data.TZ)
        with patch('sys.argv',['update_data.py','daily']), patch('update_data.datetime') as clock, patch('update_data.calendar', return_value={'2026-12-25'}) as cal, patch('update_data.fetch_market_news') as news, patch('update_data.generate') as generate, redirect_stdout(io.StringIO()):
            clock.now.return_value = now
            update_data.main()
            cal.assert_called_once_with(2026)
            news.assert_not_called()
            generate.assert_not_called()

    def test_daily_entrypoint_trade_day_reaches_news(self):
        now = datetime(2026,12,10,8,tzinfo=update_data.TZ)
        with patch('sys.argv',['update_data.py','daily']), patch('update_data.datetime', wraps=datetime) as clock, patch('update_data.calendar', return_value=set()) as cal, patch('update_data.fetch_market_news', return_value=[]) as news, patch('update_data.generate') as generate, redirect_stdout(io.StringIO()), self.assertRaises(RuntimeError):
            clock.now.return_value = now
            update_data.main()
        cal.assert_called_once_with(2026)
        news.assert_called_once_with('daily', now)
        generate.assert_not_called()

    def test_market_daily_and_weekly_use_year_attribute(self):
        for mode, day, expected in [('daily', 10, '20261209'), ('weekly', 13, '20261211')]:
            with self.subTest(mode=mode), patch('market_data.calendar',return_value=set()) as cal, patch('market_data.js', return_value=[] ) as js, patch('market_data.get',return_value=b''), patch.dict('os.environ',{},clear=True):
                market_data.fetch_market(mode,datetime(2026,12,day,8,tzinfo=update_data.TZ),'2330')
                cal.assert_called_once_with(2026)
                urls=[c.args[0] for c in js.call_args_list]
                self.assertTrue(any('/fund/T86?' in u and 'date='+expected in u for u in urls))

if __name__=='__main__': unittest.main()
