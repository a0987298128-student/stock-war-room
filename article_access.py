"""Read only whitelisted, policy-approved publisher pages. No paywall bypass.
Unresolved Google News links remain headline-only, not decoded by unofficial APIs.
"""
import re, urllib.parse, urllib.request, urllib.robotparser, urllib.error
from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
from safe_net import get, validate_url
from pathlib import Path
import json, time
UA='StockWarRoom/2.4'
ROOT=Path(__file__).resolve().parent

def enrich(news,identity,limit):
    # Explicit per-publisher terms/permission approval is separate from credibility whitelist.
    policy=json.loads((ROOT/'source_access.json').read_text(encoding='utf-8'))
    allowed=set(policy['body_allowed_domains'])
    def approved(url):
        i=identity(url)
        try: u=validate_url(url,allowed)
        except ValueError: return False
        return bool(i and i[0] in allowed and u.scheme=='https' and not u.username and not u.password and u.port in (None,443))
    def request(url,cap):
        return get(url,allowed,cap=cap,timeout=7,headers={'User-Agent':UA,'Accept':'text/html,text/plain'}).decode('utf-8','replace')
    # One page per host concurrently at most: sequential batches by publisher.
    groups={}
    for row in news:
        if approved(row['url']): groups.setdefault(row['publisher_domain'],[]).append(row)
    selected=[]
    while groups and len(selected)<limit:
        for d in list(groups):
            if len(selected)>=limit: break
            selected.append(groups[d].pop(0))
            if not groups[d]: del groups[d]
    robots={}
    def robot(url):
        u=urllib.parse.urlsplit(url); origin=u.scheme+'://'+u.netloc
        if origin not in robots:
            try:
                raw=request(origin+'/robots.txt',250000)
                rp=urllib.robotparser.RobotFileParser();rp.parse(raw.splitlines());robots[origin]=rp
            except urllib.error.HTTPError as e:
                # 404 alone means no robots restrictions; terms approval still required.
                if e.code==404:
                    rp=urllib.robotparser.RobotFileParser();rp.parse([]);robots[origin]=rp
                else: robots[origin]=None
            except Exception: robots[origin]=None
        rp=robots[origin]
        return rp if rp and rp.can_fetch(UA,url) else None
    def work(rows):
        for row in rows:
            url=row['url']
            try:
                rp=robot(url)
                if not rp: continue
                time.sleep(max(1,rp.crawl_delay(UA) or rp.crawl_delay('*') or 1)) if (rp.crawl_delay(UA) or rp.crawl_delay('*') or 1)<=5 else None
                if (rp.crawl_delay(UA) or rp.crawl_delay('*') or 1)>5: continue
                raw=request(url,1_500_000)
                soup=BeautifulSoup(raw,'html.parser')
                # Conservative: no extraction if paywall signals are present.
                if re.search(r'"isAccessibleForFree"\s*:\s*(false|"false")',raw,re.I) or soup.select_one('[class*="paywall" i],[id*="paywall" i],[class*="subscription-wall" i]'): continue
                for node in soup.select('script,style,nav,footer,aside,form,header'): node.decompose()
                main=soup.select_one('article,main,[role="main"]')
                if not main: continue
                paras=[p.get_text(' ',strip=True) for p in main.select('p')]
                text='\n'.join(p for p in paras if len(p)>=35)
                if len(text)<200: continue
                # UTF-8 bytes conservative local budget; final SDK count_tokens verifies total.
                row['body_excerpt']=text.encode('utf-8')[:1000].decode('utf-8','ignore')
                row['evidence_level']='public_body_excerpt'
            except Exception: continue
    by_domain={}
    for row in selected: by_domain.setdefault(row['publisher_domain'],[]).append(row)
    with ThreadPoolExecutor(max_workers=5) as p: list(p.map(work,by_domain.values()))
    return {'body_attempt_candidates':len(selected),'body_success':sum(n.get('evidence_level')=='public_body_excerpt' for n in news),'summary_only':sum(n.get('evidence_level')=='public_summary' for n in news),'headline_only':sum(n.get('evidence_level')=='headline_only' for n in news)}

def public_news(news):
    return [{k:v for k,v in r.items() if k not in ('body_excerpt','rss_summary')} for r in news]
