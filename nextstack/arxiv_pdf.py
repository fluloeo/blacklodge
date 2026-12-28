"""Stream PDFs from the arXiv PDF endpoint into private staging storage."""

import hashlib
import http.client
import os
from pathlib import Path
from time import monotonic
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from nextstack.paper_sources import MAX_PDF, UA, arxiv_id_from
from nextstack.worker import JobFailure


class ArxivRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, response, code, message, headers, url):
        target = urlsplit(url)
        if target.scheme != "https" or target.netloc not in {"arxiv.org", "export.arxiv.org"}:
            raise JobFailure("arxiv_pdf_redirect_blocked", retry=False)
        return super().redirect_request(request, response, code, message, headers, url)


arxiv_http = build_opener(ArxivRedirect())


def download_pdf(arxiv_id: str, directory: Path) -> tuple[str, int]:
    # Accept only the normalized identifier, never a URL from article metadata.
    if arxiv_id_from(arxiv_id) != arxiv_id:
        raise JobFailure("invalid_arxiv_id", retry=False)
    url = "https://arxiv.org/pdf/" + quote(arxiv_id, safe="/")
    request = Request(url, headers={"User-Agent": UA, "Accept": "application/pdf", "Accept-Encoding": "identity"})
    deadline = monotonic() + 120
    pending = directory / "download"
    size = 0
    digest = hashlib.sha256()
    try:
        with arxiv_http.open(request, timeout=15) as response:
            length = response.headers.get("Content-Length", "")
            if length.isascii() and length.isdecimal():
                # Strip leading zeroes and bound the conversion even for a malformed header.
                length = length.lstrip("0") or "0"
                if len(length) > len(str(MAX_PDF)) or int(length) > MAX_PDF:
                    raise JobFailure("arxiv_pdf_too_large", retry=False)
                expected = int(length)
            else:
                expected = None
            if response.status != 200:
                raise JobFailure("arxiv_pdf_unavailable")
            try:
                with pending.open("xb") as file:
                    while block := response.read1(256 * 1024):
                        if monotonic() > deadline:
                            raise JobFailure("arxiv_pdf_timeout")
                        if size < 5:
                            # The first five bytes can arrive in separate network chunks.
                            ending = min(5 - size, len(block))
                            if block[:ending] != b"%PDF-"[size : size + ending]:
                                raise JobFailure("arxiv_pdf_invalid", retry=False)
                        size += len(block)
                        if size > MAX_PDF:
                            raise JobFailure("arxiv_pdf_too_large", retry=False)
                        file.write(block)
                        digest.update(block)
                    if expected is not None and size != expected:
                        raise JobFailure("arxiv_pdf_incomplete")
                    if size < 5:
                        raise JobFailure("arxiv_pdf_invalid", retry=False)
                    file.flush()
                    os.fsync(file.fileno())
            except (http.client.HTTPException, TimeoutError, ConnectionError) as error:
                raise JobFailure("arxiv_pdf_unavailable") from error
            except OSError as error:
                raise JobFailure("arxiv_pdf_storage_unavailable") from error
    except HTTPError as error:
        error.close()
        raise JobFailure(
            "arxiv_pdf_not_found" if error.code in (404, 410) else "arxiv_pdf_unavailable",
            retry=error.code not in (404, 410),
        ) from error
    except (URLError, TimeoutError, ConnectionError, http.client.HTTPException) as error:
        raise JobFailure("arxiv_pdf_unavailable") from error
    name = digest.hexdigest() + ".pdf"
    pending.rename(directory / name)
    return name, size
