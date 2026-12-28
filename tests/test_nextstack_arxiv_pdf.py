"""Validate streamed downloads independently of PostgreSQL and the network."""

from importlib.util import find_spec
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

HAS_WORKER = find_spec("psycopg") is not None
if HAS_WORKER:
    from nextstack.arxiv_pdf import download_pdf
    from nextstack.worker import JobFailure


class ChunkedResponse(BytesIO):
    status = 200
    headers = {}

    def read1(self, size):
        return super().read1(min(2, size))


@skipUnless(HAS_WORKER, "requires the workspace worker dependencies")
class ArxivPdfTest(TestCase):
    def test_stream_counts_bytes_even_without_content_length(self):
        data = b"%PDF-1.4"
        with TemporaryDirectory() as folder, patch("nextstack.arxiv_pdf.MAX_PDF", len(data)):
            directory = Path(folder)
            with patch("nextstack.arxiv_pdf.arxiv_http.open", return_value=ChunkedResponse(data)):
                name, size = download_pdf("2401.01234", directory)
            self.assertEqual(size, len(data))
            self.assertEqual((directory / name).read_bytes(), data)
            with patch("nextstack.arxiv_pdf.arxiv_http.open", return_value=ChunkedResponse(data + b"!")):
                with self.assertRaises(JobFailure) as raised:
                    download_pdf("2401.01234", directory)
            self.assertEqual(raised.exception.code, "arxiv_pdf_too_large")
            self.assertFalse(raised.exception.retry)

    def test_html_is_rejected_even_if_the_server_sends_no_content_type(self):
        with (
            TemporaryDirectory() as folder,
            patch("nextstack.arxiv_pdf.arxiv_http.open", return_value=ChunkedResponse(b"<html>Unexpected</html>")),
        ):
            with self.assertRaises(JobFailure) as raised:
                download_pdf("2401.01234", Path(folder))
        self.assertEqual(raised.exception.code, "arxiv_pdf_invalid")
        self.assertFalse(raised.exception.retry)
