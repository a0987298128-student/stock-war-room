"""HTTPS-only bounded retrieval; resolve once, pin public IP, verify TLS hostname.
No redirects, no environment proxies, no cookies, no remote code execution.
"""
import http.client, ipaddress, socket, ssl, time, urllib.parse, urllib.error


def validate_url(url, allowed):
    if not isinstance(url,str) or len(url)>8192 or any(ord(c)<33 or ord(c)==127 for c in url) or '\\' in url:
        raise ValueError('invalid URL')
    u=urllib.parse.urlsplit(url)
    host=u.hostname or ''
    if u.scheme!='https' or u.username is not None or u.password is not None or u.port not in (None,443) or u.fragment or not host or host.endswith('.'):
        raise ValueError('unsafe URL')
    if not any(host==d or host.endswith('.'+d) for d in allowed): raise ValueError('host not approved')
    return u


def resolve_public(host):
    results=socket.getaddrinfo(host,443,type=socket.SOCK_STREAM)
    if not results: raise ValueError('empty DNS')
    ips=[]
    for _,_,_,_,addr in results:
        ip=ipaddress.ip_address(addr[0]); mapped=getattr(ip,'ipv4_mapped',None)
        if not ip.is_global or ip.is_multicast or ip.is_reserved or (mapped is not None and not mapped.is_global):
            raise ValueError('nonpublic DNS address')
        if str(ip) not in ips: ips.append(str(ip))
    return ips


class PinnedHTTPS(http.client.HTTPSConnection):
    def __init__(self,host,ip,timeout):
        super().__init__(host,443,timeout=timeout,context=ssl.create_default_context()); self.ip=ip
    def connect(self):
        raw=socket.create_connection((self.ip,443),self.timeout)
        try: self.sock=self._context.wrap_socket(raw,server_hostname=self.host)
        except Exception: raw.close(); raise


def get(url, allowed, cap=2_000_000, timeout=8, headers=None):
    u=validate_url(url,allowed); ips=resolve_public(u.hostname); deadline=time.monotonic()+timeout
    target=urllib.parse.urlunsplit(('', '', u.path or '/',u.query,''))
    c=PinnedHTTPS(u.hostname,ips[0],timeout)
    try:
        c.request('GET',target,headers={'User-Agent':'StockWarRoom/2.4','Accept-Encoding':'identity',**(headers or {})})
        r=c.getresponse()
        if r.status!=200: raise urllib.error.HTTPError('https://'+u.hostname,r.status,'request rejected',None,None)
        if r.getheader('Content-Encoding','identity').lower()!='identity': raise ValueError('compressed response refused')
        if int(r.getheader('Content-Length','0'))>cap: raise ValueError('response too large')
        out=bytearray()
        while True:
            if time.monotonic()>deadline: raise TimeoutError('response deadline')
            part=r.read1(min(65536,cap+1-len(out)))
            if not part: break
            out.extend(part)
            if len(out)>cap: raise ValueError('response too large')
        return bytes(out)
    finally: c.close()


def safe_xml(data):
    import xml.etree.ElementTree as ET
    # Only UTF-8/ASCII compatible RSS, no DTD/entities, no expansion attacks.
    s=data.decode('utf-8-sig','strict')
    if '\x00' in s or '<!DOCTYPE' in s.upper() or '<!ENTITY' in s.upper(): raise ValueError('unsafe XML')
    return ET.fromstring(s)
