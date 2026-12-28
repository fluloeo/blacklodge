import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from nextstack import paper_sources
from nextstack.library_text import LibError


class DownloadTest(unittest.TestCase):
    def test_a_name_that_changed_after_the_check_does_not_lead_inside(self):
        asked = []

        class Inner(BaseHTTPRequestHandler):
            def do_GET(self):
                asked.append(self.path)
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Inner)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        address = f"http://127.0.0.1:{server.server_port}/secret.pdf"
        with self.assertRaises(LibError) as refused:
            paper_sources.download_pdf("http://127.0.0.1/secret.pdf", Path())
        self.assertEqual(refused.exception.status, 400)
        with patch.object(paper_sources, "check_public_host"), self.assertRaises(LibError) as refused:
            paper_sources.download_pdf(address, Path())  # the name was public when it was checked
        self.assertEqual(refused.exception.status, 400)
        self.assertEqual(asked, [])

    def test_a_pdf_that_was_cut_off_is_not_kept(self):
        """The beginning of a PDF still opens as a PDF, so nobody would notice."""
        pdf = b"%PDF-1.4\n" + b"x" * 200_000
        head = b"HTTP/1.1 200 OK\r\nContent-Type: application/pdf\r\n"
        named = head + b"Content-Length: %d\r\n\r\n" % len(pdf)
        part = b"Content-Length: 90000\r\nContent-Range: bytes 0-89999/%d\r\n\r\n" % len(pdf)
        whole = b"Content-Length: %d\r\nContent-Range: bytes 0-%d/%d\r\n\r\n" % (len(pdf), len(pdf) - 1, len(pdf))
        in_chunks = head + b"Transfer-Encoding: chunked\r\n\r\n" + b"%x\r\n" % len(pdf)

        def get(answer, folder):
            """The site sends exactly these bytes and hangs up."""
            server = socket.create_server(("127.0.0.1", 0))
            address = f"http://127.0.0.1:{server.getsockname()[1]}/paper.pdf"

            def serve():
                with server, server.accept()[0] as visitor:
                    visitor.recv(65536)
                    visitor.sendall(answer)
                    visitor.shutdown(socket.SHUT_WR)
                    visitor.recv(1)

            threading.Thread(target=serve, daemon=True).start()
            with patch.object(paper_sources, "check_public_host"), patch.object(paper_sources, "public_peer"):
                return paper_sources.download_pdf(address, Path(folder))

        with TemporaryDirectory() as folder:
            for answer in (
                named + pdf[:90_000],
                in_chunks + pdf[:90_000],
                b"not a site\r\n\r\n",
                head.replace(b"200 OK", b"206 Partial Content") + part + pdf[:90_000],
                head + part + pdf[:90_000],
            ):
                with self.assertRaises(LibError) as refused:
                    get(answer, folder)
                self.assertEqual(refused.exception.status, 502)
                self.assertEqual(list(Path(folder).iterdir()), [])
            name, size, title = get(named + pdf, folder)
            kept = [file.name for file in Path(folder).iterdir()]
            self.assertEqual((size, title, kept), (len(pdf), "paper.pdf", [name]))
            self.assertEqual(get(in_chunks + pdf + b"\r\n0\r\n\r\n", folder)[:2], (name, size))
            self.assertEqual(get(head + whole + pdf, folder)[:2], (name, size))

    def test_an_address_that_cannot_be_is_refused_in_words(self):
        for address in ("http://a..b/x", f"http://{'a' * 70}.org/x", "http://[::1/x", "http://example.org:port/x"):
            with self.assertRaises(LibError) as refused:
                paper_sources.check_public_host(address)
            self.assertEqual(refused.exception.status, 400, address)
        self.assertIsNone(paper_sources.arxiv_id_from("http://[arxiv.org/abs/2401.01234"))


if __name__ == "__main__":
    unittest.main()
