"""Reads one public web page, then ends. Run: python -I webread.py   One JSON request on stdin, one JSON answer on stdout.
It knows nothing about the books. What may be opened is decided here, whatever the app asks for.
Request: {"url", "allowed": [host names], "approved": one more host name the user agreed to, "language": "en"}. Anything else in it is refused."""
import html.parser
import http.client
import ipaddress
import json
import os
import re
import socket
import ssl
import sys
import threading
from urllib.parse import quote, unquote, urljoin, urlsplit

SECONDS, MAX, REDIRECTS = 20, 8_000_000, 3
PORTS = {"http": 80, "https": 443}
AGENT = "pagereader"  # the name a site can use in its robots.txt
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; PageReader/1.0)", "Accept": "*/*", "Connection": "close"}
PEM = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sectigo_ov_r36.pem")
NAT64 = ipaddress.ip_network("64:ff9b::/96")
MONTH = r"[A-Za-z]{3,9}"
UPDATED = re.compile(rf"last\s+(?:updated|modified|reviewed)(?:\s+(?:on|date))?[\s:-]*(\d{{1,2}}[ ./-](?:\d{{1,2}}|{MONTH})[ ,./-]+\d{{4}}|{MONTH} \d{{1,2}},? \d{{4}}|\d{{4}}-\d\d-\d\d)", re.I)


class Stop(Exception):
    """The page was not read. The code is for the app, the sentence for the user."""
    def __init__(self, code, why, url=""):
        self.code, self.why, self.url = code, why, url


def public(address):
    """True only for an address on the open internet, never one inside this computer or its network."""
    ip = ipaddress.ip_address(address)
    if ip in NAT64:  # phone networks give an older site an address like this, with the real one inside
        ip = ipaddress.IPv4Address(int(ip) & 0xffffffff)
    elif ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip.is_site_local):
        return False
    return ip.is_global and not (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified)


def check(url, allowed):
    """The parts of a link that may be opened: scheme, host, port, path."""
    try:
        p = urlsplit(url)
        host, port = p.hostname or "", p.port
    except ValueError:
        raise Stop("blocked", "This link can't be read")
    if p.scheme not in PORTS or port not in (None, PORTS[p.scheme]) or "@" in p.netloc or not re.fullmatch(r"[a-z0-9.-]{1,253}", host):
        raise Stop("blocked", "Only plain http and https links can be read, without a user name or a special port")
    path = quote(p.path or "/", safe="/%:@!$&'()*+,;=~") + ("?" + quote(p.query, safe="/?%:@!$&'()*+,;=~") if p.query else "")
    if host not in allowed:
        try:
            inside = not public(host)
        except ValueError:  # a name, not an address
            inside = False
        if inside:
            raise Stop("blocked", f"{host} is not a public address")
        raise Stop("approval", f"{host} is not one of the official sites. It is only opened if you agree.", f"{p.scheme}://{host}{path}")
    return p.scheme, host, PORTS[p.scheme], path


def connect(scheme, host, port):
    """A connection to an address that was just checked. The name is not looked up a second time."""
    proxy = os.environ.get("HTTPS_PROXY")
    try:
        found = list(dict.fromkeys(a[4][0] for a in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)))
    except (OSError, UnicodeError):
        if not proxy:
            raise Stop("failed", f"{host} was not found. Please check the internet connection.")
        found = []  # behind a proxy this computer may not be able to look names up
    if not all(public(a) for a in found):
        raise Stop("blocked", f"{host} leads to an address that is not public")
    if proxy:  # the proxy looks the name up again, so for https the certificate is what proves the site
        p = urlsplit(proxy)
        tunnel = http.client.HTTPConnection(p.hostname, p.port, timeout=SECONDS)
        tunnel.set_tunnel(host, port)
        tunnel.connect()
        sock = tunnel.sock
    else:
        for n, address in enumerate(found, 1):
            try:
                sock = socket.create_connection((address, port), timeout=6)
                break
            except OSError:
                if n == len(found):
                    raise
        sock.settimeout(SECONDS)
    if scheme == "http":
        return sock
    context = ssl.create_default_context()
    context.load_verify_locations(PEM)
    context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN  # as Python 3.13 does by itself: Windows may not have fetched Sectigo's root yet
    return context.wrap_socket(sock, server_hostname=host)


def matches(rule, path):
    """robots.txt pattern: * is any text, $ at the end is the end of the path."""
    end = rule.endswith("$")
    first, *rest = rule[:-1].split("*") if end else rule.split("*")
    if not path.startswith(first):
        return False
    at = len(first)
    for n, part in enumerate(rest, 1):
        if end and n == len(rest):
            return len(path) - len(part) >= at and path.endswith(part)
        at = path.find(part, at)
        if at < 0:
            return False
        at += len(part)
    return not end or at == len(path)


def may_read(robots, path):
    """RFC 9309: the longest rule that fits decides, and allow wins a tie. Text that is no robots file has no rules in it."""
    groups, agents, in_rules = {}, [], False
    for line in robots.lstrip("\ufeff").splitlines():
        key, _, value = line.split("#")[0].partition(":")
        key, value = key.strip().lower(), value.strip()
        if key == "user-agent":
            agents, in_rules = [] if in_rules else agents, False
            agents.append(value.lower())
            groups.setdefault(value.lower(), [])
        elif key in ("allow", "disallow"):
            in_rules = True
            for a in agents if value else []:
                groups[a].append((quote(unquote(value), safe="/?&=*$"), key == "allow"))
    path = quote(unquote(path), safe="/?&=*$")
    return max(((len(rule), allow) for rule, allow in groups.get(AGENT, groups.get("*", [])) if matches(rule, path)), default=(0, True))[1]


class Page(html.parser.HTMLParser):
    """Turns HTML into plain text, and collects the links as data."""
    HIDDEN = {"script", "style", "template", "svg"}
    BLOCKS = {"p", "div", "br", "li", "ul", "ol", "tr", "table", "section", "article", "header", "footer", "nav", "h1", "h2", "h3", "h4", "h5", "h6", "dt", "dd", "option", "hr", "form"}

    def __init__(self, url, text):
        super().__init__()
        self.base, self.out, self.titles, self.noscript, self.found, self.link, self.inside, self.has, self.day = url, [], [], [], [], None, [], set(), ""
        self.feed(text)
        self.close()
        self.text = "\n".join(line for line in (" ".join(x.split()).strip("| ") for x in "".join(self.out).split("\n")) if line)
        self.title, self.links = " ".join("".join(self.titles).split()), {}
        for link, parts in self.found:
            self.links[link] = self.links.get(link) or " ".join("".join(parts).split())

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag in self.HIDDEN | {"title", "noscript"}:
            self.inside.append(tag)
        if tag in self.BLOCKS:
            self.out.append("\n")
        elif tag in ("td", "th"):
            self.out.append(" | ")
        if tag == "a":
            self.link = None
            try:
                link = urljoin(self.base, a.get("href", "#").strip())
            except ValueError:
                link = ""
            if link.startswith(("http://", "https://")) and not a.get("href", "#").startswith("#"):
                self.link = []
                self.found.append((link, self.link))
        elif tag == "base" and a.get("href"):
            self.base = urljoin(self.base, a["href"])
        elif tag == "meta" and re.search(r"modified|updated|^date$", (a.get("name") or a.get("property") or "").lower()):
            self.day = self.day or a.get("content", "")[:40]
        elif tag == "input" and a.get("type", "").lower() == "password":
            self.has.add("login")
        if tag == "script":
            self.has.add("script")
        elif tag != "link" and re.search(r"captcha|cf-turnstile", " ".join(a.get(k, "") for k in ("class", "id", "name", "src")), re.I):
            self.has.add("captcha")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if self.inside and self.inside[-1] == tag:
            self.inside.pop()

    def handle_endtag(self, tag):
        if tag in self.inside:
            del self.inside[self.inside.index(tag):]
        if tag in self.BLOCKS:
            self.out.append("\n")
        elif tag == "a":
            self.link = None

    def handle_data(self, data):
        if self.HIDDEN & set(self.inside):
            return
        (self.titles if "title" in self.inside else self.noscript if "noscript" in self.inside else self.out).append(data)
        if self.link is not None:
            self.link.append(data)

    def stop(self):
        """Why this is not a page a program can or may read, if so."""
        everything, short = self.text + " " + " ".join(self.noscript), len(self.text) < 1500
        if "login" in self.has:
            raise Stop("login", "This page asks for a login. Please open it yourself.")
        if "captcha" in self.has or short and re.search(r"captcha|human visitor|verify (that )?you are (a )?human|not a robot|code is in the image", everything, re.I):
            raise Stop("captcha", "This page wants to check that you are a person. Please open it yourself.")
        if short and re.search(r"requested URL was rejected|access denied", everything, re.I):
            raise Stop("failed", "The site refused to show this page. Please open it yourself.")
        if self.text.count("{{") > 2 or len(self.text) < 500 and re.search(r"javascript", everything, re.I) or len(self.text) < 50 and "script" in self.has:
            raise Stop("javascript", "This page only fills in inside a browser. Please open it yourself.")


class Reader:
    def __init__(self, request):
        self.url, self.robots = str(request.get("url", "")), {}
        if set(request) - {"url", "allowed", "approved", "language"} or request.get("language", "") not in ("", "en"):
            raise Stop("blocked", "Unknown request")
        self.allowed = {str(h).lower() for h in [*request.get("allowed", []), request.get("approved")] if h}
        self.headers = {**HEADERS, **({"language": "en"} if request.get("language") else {})}

    def obey(self, scheme, host, path):
        """Stops if the site's robots.txt does not want programs on this page."""
        if (scheme, host) not in self.robots:
            text = ""
            try:
                with self.follow(f"{scheme}://{host}/robots.txt", False) as r:
                    if r.status >= 500:
                        raise Stop("robots", f"{host} could not say which pages programs may read, so nothing was opened. Please try again later.")
                    if r.status == 200:
                        text = r.read(512_000).decode("utf-8", "replace")
            except Stop as s:
                if s.code not in ("approval", "blocked"):  # a robots.txt that points elsewhere counts as not there
                    raise
            self.robots[scheme, host] = text
        if not may_read(self.robots[scheme, host], path):
            raise Stop("robots", f"{host} asks programs not to read this page. Please open it yourself.")

    def follow(self, url, page=True):
        """GET, with each redirect checked like a new link."""
        for _ in range(REDIRECTS + 1):
            scheme, host, port, path = check(url, self.allowed)
            url = f"{scheme}://{host}{path}"
            if page:
                self.url = url
                self.obey(scheme, host, path)
            conn = http.client.HTTPConnection(host, port)
            conn.sock = sock = connect(scheme, host, port)
            conn.request("GET", path, headers={"Host": host, **self.headers})
            r = conn.getresponse()
            sock.close()  # r holds it open until r is closed
            if r.status not in (301, 302, 303, 307, 308):
                return r
            r.close()
            url = urljoin(url, r.getheader("Location", ""))
        raise Stop("failed", "This link keeps pointing to other pages")

    def read(self):
        with self.follow(self.url) as r:
            return self.content(r)

    def content(self, r):
        if r.status == 401:
            raise Stop("login", "This page asks for a login. Please open it yourself.")
        if not 200 <= r.status < 300:
            raise Stop("failed", f"The site answered with error {r.status}")
        kind = r.getheader("Content-Type", "").split(";")[0].strip().lower()
        size = int(r.getheader("Content-Length") or 0)
        file = {"kind": "file", "name": unquote(urlsplit(self.url).path).rsplit("/", 1)[-1] or urlsplit(self.url).hostname, "type": kind, "size": size}
        if kind and not re.search(r"^text/|json$|xml$", kind):
            return file
        body = b"" if size > MAX else r.read(MAX + 1)
        if size > MAX or len(body) > MAX:
            raise Stop("big", "This page is too big to read here. Please open it yourself.")
        if len(body) < size:
            raise Stop("failed", "The connection broke before the whole page came. Please try again.")
        if r.getheader("Content-Encoding", "identity") != "identity":
            raise Stop("failed", "The site sent the page in a packed form")
        if b"\0" in body[:2000] or body.startswith(b"%PDF"):
            return {**file, "size": len(body)}
        charset = re.search(r"charset=[\"']?([\w-]+)", r.getheader("Content-Type", "") + " " + body[:2000].decode("latin-1"), re.I)
        charset = charset[1] if charset and re.fullmatch(r"iso-8859-\d+|windows-125\d", charset[1], re.I) else "utf-8"
        text = body.decode(charset, "replace")
        if kind.endswith("json") or text.lstrip()[:1] in ("{", "["):
            try:
                data = json.loads(text)
            except (ValueError, RecursionError):
                raise Stop("failed", "The site's answer was not complete or not readable")
            inner = data.get("data") if isinstance(data, dict) else None
            if isinstance(inner, str) and len(inner) > 200 and re.fullmatch(r"[A-Za-z0-9+/=\s]+", inner[:1000]) and " " not in inner[:1000]:  # a file wrapped in JSON, as the CBIC site does
                return {**file, "name": str(data.get("fileName") or file["name"]).replace("\\", "/").rsplit("/", 1)[-1], "size": len(inner) * 3 // 4 - inner[-2:].count("="),
                        "type": "application/pdf" if inner.startswith("JVBERi") else "application/octet-stream"}
            return {"kind": "json", "data": data}
        if "html" not in kind and not re.match(r"\s*<(!doctype html|html)", text, re.I):
            return {"kind": "text", "text": text}
        page = Page(self.url, text)
        page.stop()
        found = UPDATED.search(" ".join(page.text.split()))
        return {"kind": "html", "title": page.title, "date": found[1] if found else page.day, "text": page.text, "links": [{"text": t, "url": u} for u, t in page.links.items()]}


def answer(request):
    reader = None
    try:
        reader = Reader(request)
        found = reader.read()
        return {"ok": True, "url": reader.url, **found}
    except Stop as s:
        code, why, url = s.code, s.why, s.url
    except ssl.SSLCertVerificationError:
        code, why, url = "certificate", "The site could not prove who it is, so nothing was read", ""
    except Exception:  # whatever a page does, the app gets an answer
        code, why, url = "failed", "The page could not be read. Please try again later.", ""
    return {"ok": False, "stop": code, "why": why, "url": url or (reader.url if reader else "")}


def run(request):
    """The answer, or "slow" when it takes too long altogether."""
    box = []
    worker = threading.Thread(target=lambda: box.append(answer(request)), daemon=True)
    worker.start()
    worker.join(SECONDS)
    return box[0] if box else {"ok": False, "stop": "slow", "why": f"The site took longer than {SECONDS} seconds. Please try again later.", "url": str(request.get("url", ""))}


if __name__ == "__main__":
    print(json.dumps(run(json.load(sys.stdin.buffer))))
