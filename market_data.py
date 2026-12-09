"""Bounded public-data adapters. Never manufacture a value or log secret URLs."""
import os, re, json, csv, io, urllib.request, urllib.parse, urllib.error
from datetime import date, timedelta
from concurrent.futures import ThreadPoolExecutor
from bs4 import BeautifulSoup
from safe_net import get as secure_get

TW='https://openapi.twse.com.tw/v1/'
TP='https://www.tpex.org.tw/openapi/v1/'
TF='https://openapi.taifex.com.tw/v1/'
CAL='https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule'
UA='StockWarRoom/2.4 (public research; low frequency)'

def get(url, headers=None):
    return secure_get(url, {'openapi.twse.com.tw','www.twse.com.tw','www.tpex.org.tw','openapi.taifex.com.tw','www.cbc.gov.tw','api.stlouisfed.org','api.bls.gov','data.sec.gov','api.imf.org','sdmx.oecd.org'}, cap=12_000_000, timeout=10, headers={'User-Agent':UA,**(headers or {})})

def js(url,headers=None): return json.loads(get(url,headers))

def iso(v):
    s=re.sub(r'[^0-9]','',str(v))
    try:
        if len(s)==7: s=str(int(s[:3])+1911)+s[3:]
        if len(s)==8: return date(int(s[:4]),int(s[4:6]),int(s[6:])).isoformat()
    except ValueError: pass
    return None

# Backup of scheduled closures from the TWSE 115-year calendar (2026).
# Source: https://www.twse.com.tw/holidaySchedule/holidaySchedule?queryYear=91&response=html
# The indexed 115-year table was reviewed on 2026-12-10; the live endpoint
# now returns the 116-year table. This is NOT a live emergency-closure feed.
# Never reuse this snapshot for another year.
CALENDAR_SNAPSHOT = {2026: frozenset(
    '2026-01-01 2026-02-12 2026-02-13 2026-02-15 2026-02-16 '
    '2026-02-17 2026-02-18 2026-02-19 2026-02-20 2026-02-27 '
    '2026-02-28 2026-04-03 2026-04-04 2026-04-05 2026-04-06 '
    '2026-05-01 2026-06-19 2026-09-25 2026-09-28 2026-10-09 '
    '2026-10-10 2026-10-25 2026-10-26 2026-12-25'.split())}


def parse_calendar(d, year):
    if isinstance(d, dict):
        if str(d.get('stat', '')).lower() != 'ok':
            raise ValueError('calendar response not ok')
        rows = d.get('data', [])
    elif isinstance(d, list):
        rows = [[field(x, 'Date', '日期'), field(x, 'Name', '名稱'),
                 field(x, 'Description', '說明')] for x in d]
    else:
        raise ValueError('calendar format')
    parsed = []
    for row in rows:
        if not isinstance(row, (tuple, list)) or len(row) < 3:
            raise ValueError('calendar row format')
        day = iso(row[0]); name = str(row[1] or '')
        if not day or not day.startswith(str(year)+'-') or not name:
            raise ValueError('calendar year or row mismatch')
        parsed.append((day, name))
    if (len(set(day for day, _ in parsed)) < 10 or
            not any(day.startswith(f'{year}-01-') for day, _ in parsed) or
            not any(day.startswith(f'{year}-12-') for day, _ in parsed)):
        raise ValueError('incomplete annual calendar')
    return {day for day, name in parsed if not any(x in name for x in
            ('開始交易', '最後交易', '恢復交易', '開市'))}


def calendar(year):
    # Live TWSE data takes precedence; a different year is never accepted.
    for url in (CAL+'?queryYear='+str(year)+'&response=json',
                CAL+'?queryYear='+str(year-1911)+'&response=json',
                TW+'holidaySchedule/holidaySchedule'):
        try:
            result = parse_calendar(js(url), year)
            print(f'TWSE calendar source: LIVE {year}', flush=True)
            return result
        except Exception:
            continue
    if year in CALENDAR_SNAPSHOT:
        print(f'TWSE calendar source: OFFICIAL SNAPSHOT {year} (scheduled closures only)', flush=True)
        return set(CALENDAR_SNAPSHOT[year])
    raise RuntimeError('TWSE 年度休市日曆無法驗證；停止每日更新，保留舊報告')


def is_closed(day, closed): return day.weekday()>=5 or day.isoformat() in closed

def previous_trade(day,closed):
    day-=timedelta(days=1)
    for _ in range(31):
        if not is_closed(day,closed): return day
        day-=timedelta(days=1)
    raise ValueError('前一交易日無法確認')

def field(row,*keys):
    norm=lambda k: re.sub(r'\s+','',str(k)).casefold()
    m={norm(k):v for k,v in row.items()}
    return next((m[norm(k)] for k in keys if norm(k) in m),None)

def rowdate(r): return iso(field(r,'Date','TradingDate','日期','交易日期','出表日期','資料日期','年月日'))

def clean(row): return {str(k):str(v)[:160] for k,v in row.items() if v is not None and isinstance(v,(str,int,float))}

def fetch_market(mode,now,prompt):
    # Only exact four-digit stock codes from original prompt; no replacement watchlist.
    codes=set(re.findall(r'(?<!\d)[1-9]\d{3}(?!\d)',prompt))
    cutoff=now.date().isoformat()
    market_cutoff=(now.date()-timedelta(days=1)).isoformat() if mode=='daily' else cutoff
    n=7 if mode=='weekly' else 2
    tasks=[]
    def add(name,url,fn,public=None): tasks.append((name,url,fn,public or url.split('?')[0]))
    def table(url,kind='market'):
        rows=js(url)
        if not isinstance(rows,list) or not rows: raise ValueError('empty table')
        rows=[r for r in rows if isinstance(r,dict)]
        if kind=='stocks':
            rows=[r for r in rows if str(field(r,'Code','SecuritiesCompanyCode','股票代號','證券代號','公司代號','SecuritiesCode') or '').strip() in codes]
            rows=[r for r in rows if not rowdate(r) or rowdate(r)<=market_cutoff]
            return [{**clean(r),'_date_status':rowdate(r) or '未確認（不得視為最新行情）'} for r in rows[:80]]
        if kind=='futures':
            rows=[r for r in rows if str(field(r,'Contract','ContractCode','商品代號','契約','期貨契約','Commodity') or '').strip() in ('TX','臺股期貨','台股期貨')]
        rows=[r for r in rows if rowdate(r) and rowdate(r)<=market_cutoff]
        rows.sort(key=lambda r:rowdate(r),reverse=True)
        return [clean(r) for r in rows[:(20 if kind=='futures' else n)]]
    for name,url,kind in [('TWSE 大盤',TW+'exchangeReport/FMTQIK','market'),('TWSE 上市行情',TW+'exchangeReport/STOCK_DAY_ALL','stocks'),('TWSE 上市月營收（MOPS）',TW+'opendata/t187ap05_L','stocks'),('TWSE 上市一般業綜合損益（MOPS）',TW+'opendata/t187ap06_L_ci','stocks'),('TPEx 上櫃行情',TP+'tpex_mainboard_daily_close_quotes','stocks'),('TPEx 上櫃法人',TP+'tpex_3insti_daily_trading','stocks'),('TPEx 月營收（MOPS）',TP+'mopsfin_t187ap05_O','stocks'),('TAIFEX 台指期',TF+'DailyMarketReportFut','futures'),('TAIFEX 法人期貨',TF+'MarketDataOfMajorInstitutionalTradersDetailsOfFuturesContractsBytheDate','futures')]:
        add(name,url,lambda u,k=kind:table(u,k))
    def t86(u):
        d=js(u); rows=d.get('data',[]); fields=d.get('fields',[])
        if not rows or not fields: raise ValueError('no T86 data')
        return [{'資料日期':iso(d.get('date')),**clean(dict(zip(fields,r)))} for r in rows if str(r[0]).strip() in codes][:80]
    # Date-specific TWSE institutional data; Monday and holidays need previous trade.
    if mode=='daily':
        closed=calendar(now.year)
        if now.month==1 and now.day<=10:
            closed |= calendar(now.year-1)
        prior=previous_trade(now.date(),closed)
    else:
        try:
            prior=previous_trade(now.date()+timedelta(days=1),calendar(now.year))
        except Exception:
            prior=now.date()-timedelta(days=2 if now.weekday()==6 else 1)
    add('TWSE 上市法人','https://www.twse.com.tw/rwd/zh/fund/T86?response=json&selectType=ALLBUT0999&date='+prior.strftime('%Y%m%d'),t86)
    def cbc(u):
        soup=BeautifulSoup(get(u),'html.parser'); out=[]
        for tr in soup.select('tr'):
            cells=[c.get_text(strip=True) for c in tr.select('td')]
            if len(cells)>=2 and re.fullmatch(r'\d{4}/\d{2}/\d{2}',cells[0]) and re.fullmatch(r'\d+\.\d+',cells[1]) and iso(cells[0])<=market_cutoff:
                out.append({'date':iso(cells[0]),'value':cells[1],'unit':'NTD/USD'})
        return sorted(out,key=lambda r:r['date'],reverse=True)[:n]
    add('CBC 新台幣收盤匯率','https://www.cbc.gov.tw/tw/lp-645-1-1-60.html',cbc)
    key=os.getenv('FRED_API_KEY','')
    for series,name,unit in [('DGS10','美國10年期公債殖利率','%'),('DGS2','美國2年期公債殖利率','%'),('EFFR','有效聯邦基金利率','%'),('PCEPI','BEA PCE價格指數','指數'),('GDPC1','BEA 實質GDP','十億美元（季調年率，鏈式美元）'),('CPIAUCSL','BLS CPI','指數'),('UNRATE','BLS 失業率','%')]:
        public='https://fred.stlouisfed.org/series/'+series
        def fred(u,s=series,unit=unit):
            if not key: raise ValueError('FRED_API_KEY not set')
            d=js(u); return [{'date':x['date'],'value':x['value'],'unit':unit,'series':s} for x in d['observations'] if x['value']!='.' and x['date']<=cutoff][:n]
        url='https://api.stlouisfed.org/fred/series/observations?'+urllib.parse.urlencode({'series_id':series,'api_key':key,'file_type':'json','sort_order':'desc','limit':20,'observation_end':cutoff})
        add('FRED '+name,url,fred,public)
    def bls(u):
        d=js(u); return [{'series':s['seriesID'],'year':x['year'],'period':x['period'],'value':x['value']} for s in d['Results']['series'] for x in s['data'][:2]]
    add('BLS CPI 官方API','https://api.bls.gov/publicAPI/v2/timeseries/data/CUUR0000SA0',bls)
    add('BLS 非農就業 官方API','https://api.bls.gov/publicAPI/v2/timeseries/data/CES0000000001',bls)
    # SEC requires an identifying contact. Only fetch if explicitly supplied.
    for cik,ticker in [('0001046179','TSM'),('0001045810','NVDA'),('0001730168','AVGO'),('0000723125','MU')]:
        def sec(u,t=ticker):
            contact=os.getenv('SEC_CONTACT','')
            if not contact: raise ValueError('SEC_CONTACT not set')
            d=js(u,{'User-Agent':'StockWarRoom '+contact})['filings']['recent']; out=[]
            for i,day in enumerate(d['filingDate']):
                if day<=cutoff and d['form'][i] in ('10-K','10-Q','8-K','20-F','6-K'):
                    out.append({'ticker':t,'filing_date':day,'form':d['form'][i],'accession':d['accessionNumber'][i]})
                if len(out)>=2: break
            return out
        add('SEC '+ticker,'https://data.sec.gov/submissions/CIK'+cik+'.json',sec)
    # Optional user-configured official SDMX data queries, never arbitrary hosts.
    for name,env,host in [('IMF','IMF_DATA_URL','api.imf.org'),('OECD','OECD_DATA_URL','sdmx.oecd.org')]:
        u=os.getenv(env,''); public='https://'+host
        def sdmx(url,h=host):
            if urllib.parse.urlsplit(url).hostname!=h or not url.startswith('https://'): raise ValueError('official dataset URL not configured')
            raw=get(url,{'Accept':'text/csv'}).decode('utf-8-sig'); rows=list(csv.DictReader(io.StringIO(raw)))
            if not rows or not any('OBS_VALUE' in r for r in rows): raise ValueError('invalid SDMX CSV')
            return [clean(r) for r in rows[-10:]]
        add(name,u,sdmx,public)
    def run(t):
        name,url,fn,public=t
        try:
            rows=fn(url)
            if not rows: raise ValueError('no matching rows')
            return {'name':name,'source_url':public,'status':'ok','rows':rows}
        except Exception as e:
            reason = type(e).__name__
            # Safe diagnostics only: never print full URLs or exception messages.
            if isinstance(e, urllib.error.HTTPError):
                reason += f' HTTP {e.code}'
            return {'name':name,'source_url':public,'status':'unavailable','reason':reason}
    with ThreadPoolExecutor(max_workers=5) as pool: results=list(pool.map(run,tasks))
    for i,r in enumerate(results,1): r['id']=f'D{i:02}'
    return results
