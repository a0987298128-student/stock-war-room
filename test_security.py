import unittest, socket, urllib.error, json
from unittest.mock import patch, Mock
from safe_net import validate_url, resolve_public, get, safe_xml
from article_access import public_news
from market_data import iso, is_closed, previous_trade
from datetime import date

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

if __name__=='__main__': unittest.main()
