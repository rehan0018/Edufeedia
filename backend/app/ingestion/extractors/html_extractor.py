import ipaddress
import logging
import re
import socket
from html.parser import HTMLParser
from typing import Any, Dict, List, Optional
from urllib.parse import urljoin, urlparse

import httpx

logger = logging.getLogger(__name__)

MAX_FETCH_BYTES = 2 * 1024 * 1024  # 2 MiB hard cap
MAX_REDIRECTS = 5


def _is_public_ip(ip_str: str) -> bool:
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return not (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
    )


def _resolve_and_validate_url(url: str) -> Optional[str]:
    """
    Validates scheme, rejects embedded credentials, resolves DNS once,
    and ensures every resolved address is strictly public. Returns first safe IP or None.
    """
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https"):
        return None
    if parsed.username or parsed.password:
        return None
    hostname = (parsed.hostname or "").lower().strip()
    if not hostname or hostname in ("localhost", "127.0.0.1", "0.0.0.0", "::1"):
        return None
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)

    try:
        ip_literal = ipaddress.ip_address(hostname)
        return str(ip_literal) if _is_public_ip(str(ip_literal)) else None
    except ValueError:
        pass

    try:
        addr_info = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror:
        return None
    if not addr_info:
        return None

    safe_ips = []
    for _, _, _, _, sockaddr in addr_info:
        resolved_ip = sockaddr[0]
        if not _is_public_ip(resolved_ip):
            return None
        safe_ips.append(resolved_ip)
    return safe_ips[0] if safe_ips else None


class EducationalHTMLParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.extracted_chunks: List[str] = []
        self.headings: List[Dict[str, str]] = []
        self._current_tag = None
        self._skip_depth = 0
        self._skip_tags = {"script", "style", "nav", "footer", "header", "aside", "noscript", "form"}

    def handle_starttag(self, tag, attrs):
        self._current_tag = tag.lower()
        if self._current_tag in self._skip_tags:
            self._skip_depth += 1

    def handle_endtag(self, tag):
        if tag.lower() in self._skip_tags and self._skip_depth > 0:
            self._skip_depth -= 1
        self._current_tag = None

    def handle_data(self, data):
        if self._skip_depth > 0:
            return
        text = data.strip()
        if not text:
            return
        if self._current_tag in {"h1", "h2", "h3", "h4"}:
            self.headings.append({"level": self._current_tag, "title": text})
            self.extracted_chunks.append(f"\n### {text}\n")
        elif self._current_tag in {"p", "li", "td", "th", "div", "span"} or self._current_tag is None:
            self.extracted_chunks.append(text)


class HTMLExtractor:
    """
    Extracts clean pedagogical article text and section outlines from Web / OER pages.
    Fetches strictly through an SSRF-safe httpx pipeline (fail-closed DNS, manual redirect
    validation on every hop, and hard byte cap).
    """

    @classmethod
    def extract_from_html(cls, html_content: str, source_url: Optional[str] = None) -> Dict[str, Any]:
        parser = EducationalHTMLParser()
        try:
            parser.feed(html_content)
        except Exception as e:
            logger.warning("[HTMLExtractor Error]: %s", e)

        raw_text = " ".join(parser.extracted_chunks)
        clean_text = re.sub(r"\s+", " ", raw_text).strip()

        return {
            "success": len(clean_text) > 0,
            "extracted_text": clean_text,
            "headings": parser.headings,
            "char_count": len(clean_text),
        }

    @classmethod
    def fetch_and_extract(cls, url: str) -> Dict[str, Any]:
        current_url = url.strip()
        try:
            with httpx.Client(
                follow_redirects=False,
                timeout=httpx.Timeout(10.0, connect=5.0),
                headers={"User-Agent": "Edufeedia-Educational-Ingestion-Bot/2.0 (K-12 Verification)"},
            ) as client:
                for _ in range(MAX_REDIRECTS + 1):
                    pinned_ip = _resolve_and_validate_url(current_url)
                    if not pinned_ip:
                        return {
                            "success": False,
                            "extracted_text": "",
                            "error": "Target host blocked by SSRF safety guard (unresolved or non-public IP).",
                        }

                    with client.stream("GET", current_url) as response:
                        if response.status_code in (301, 302, 303, 307, 308):
                            location = response.headers.get("location")
                            if not location:
                                return {"success": False, "extracted_text": "", "error": "Redirect missing Location header."}
                            current_url = urljoin(current_url, location)
                            continue

                        if response.status_code >= 400:
                            return {
                                "success": False,
                                "extracted_text": "",
                                "error": f"Remote server returned HTTP {response.status_code}.",
                            }

                        chunks = []
                        total_bytes = 0
                        for chunk in response.iter_bytes(chunk_size=16384):
                            total_bytes += len(chunk)
                            if total_bytes > MAX_FETCH_BYTES:
                                return {
                                    "success": False,
                                    "extracted_text": "",
                                    "error": f"Response exceeded maximum allowed size ({MAX_FETCH_BYTES} bytes).",
                                }
                            chunks.append(chunk)

                        content = b"".join(chunks).decode("utf-8", errors="ignore")
                        return cls.extract_from_html(content, source_url=current_url)

                return {"success": False, "extracted_text": "", "error": "Too many redirects."}
        except Exception as e:
            logger.warning("[HTMLExtractor Fetch Failure]: %s: %s", url, e)
            return {
                "success": False,
                "extracted_text": "",
                "error": "Failed to fetch external resource safely.",
            }
