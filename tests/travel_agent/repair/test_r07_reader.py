"""Offline coverage for the original reader's destination and response limits."""

from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import Mock, patch

import socket

from travel_evidence_reader import MAX_ORIGINAL, PinnedHTTPS, PublicOriginalReader


HOST = "operator.example"
URL = f"https://{HOST}/notice"
PUBLIC_IP = "8.8.8.8"
NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)


def dns_results(*addresses):
    return [(socket.AF_INET6 if ":" in address else socket.AF_INET,
             socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (address, 443))
            for address in addresses]


def reply(status=200, *, location=None, size=None, chunks=()):
    response = Mock(status=status, length=size)
    response.getheader.return_value = location
    response.headers.get_content_type.return_value = "text/plain"
    response.headers.get_content_charset.return_value = "utf-8"
    response.read1.side_effect = iter([*chunks, b""])
    return response


def connection(response):
    result = Mock()
    result.getresponse.return_value = response
    return result


class OriginalReaderTests(TestCase):
    def setUp(self):
        self.reader = PublicOriginalReader({HOST}, clock=lambda: NOW, enabled=True)
        self.resolve = self.enterContext(patch(
            "travel_evidence_reader.socket.getaddrinfo", return_value=dns_results(PUBLIC_IP)))
        self.dial = self.enterContext(patch("travel_evidence_reader.PinnedHTTPS"))

    def test_t07_04_nonpublic_destinations_rejected_before_resolution(self):
        addresses = ("127.0.0.1", "[::1]", "localhost", "10.0.0.1", "169.254.169.254",
                     "[fd00::1]", "[fe80::1]")
        reader = PublicOriginalReader(set(addresses) | {"::1", "fd00::1", "fe80::1"},
                                      clock=lambda: NOW, enabled=True)
        for address in addresses:
            with self.subTest(address=address):
                self.assertEqual(reader.read(f"https://{address}/notice").status, "invalid_response")
        self.resolve.assert_not_called()
        self.dial.assert_not_called()

    def test_t07_05_nonpublic_and_mixed_resolution_rejected_before_connection(self):
        for addresses in (("10.0.0.1",), ("::1",), (PUBLIC_IP, "10.0.0.1"), (PUBLIC_IP, "fe80::1")):
            with self.subTest(addresses=addresses):
                self.resolve.return_value = dns_results(*addresses)
                self.assertEqual(self.reader.read(URL).status, "invalid_response")
        self.dial.assert_not_called()

    def test_t07_05_connection_pins_validated_address_and_verifies_tls_host(self):
        transport = Mock()
        with patch("travel_evidence_reader.ssl.create_default_context") as tls, \
                patch("travel_evidence_reader.socket.create_connection", return_value=transport) as connect:
            verified = PinnedHTTPS(HOST, PUBLIC_IP)
            verified.connect()
            connect.assert_called_once_with((PUBLIC_IP, 443), verified.timeout)
            tls.assert_called_once_with()
            tls.return_value.wrap_socket.assert_called_once_with(transport, server_hostname=HOST)

    def test_t07_06_unsafe_redirect_does_not_dispatch_second_request(self):
        for location in ("https://127.0.0.1/notice", f"http://{HOST}/notice",
                         "https://unlisted.example/notice", f"https://{HOST}:8443/notice",
                         f"https://@{HOST}/notice", "/notice%00", "/a%2Fb",
                         "/notice" + chr(0), "/follow"):
            with self.subTest(location=location):
                active = connection(reply(302, location=location))
                self.dial.return_value = active
                self.dial.reset_mock()
                self.resolve.reset_mock()
                self.resolve.side_effect = [dns_results(PUBLIC_IP), dns_results("10.0.0.1")]
                self.assertEqual(self.reader.read(URL).status, "invalid_response")
                self.assertEqual(self.dial.call_args.args, (HOST, PUBLIC_IP))
                self.assertEqual(self.dial.call_count, 1)
                expected_resolutions = 2 if location == "/follow" else 1
                self.assertEqual(self.resolve.call_count, expected_resolutions)
                active.request.assert_called_once()
                active.close.assert_called_once()

    def test_t07_07_valid_redirect_rechecked_and_redirect_limit_enforced(self):
        for limit_exceeded in (False, True):
            with self.subTest(limit_exceeded=limit_exceeded):
                self.resolve.reset_mock()
                first = connection(reply(302, location="/final"))
                final = connection(reply(302, location="/extra") if limit_exceeded
                                   else reply(chunks=[b"Official notice."]))
                self.dial.reset_mock()
                self.dial.side_effect = [first, final]
                result = self.reader.read(URL)
                self.assertEqual(result.status, "invalid_response" if limit_exceeded else "success")
                self.assertEqual([args.args for args in self.dial.call_args_list],
                                 [(HOST, PUBLIC_IP), (HOST, PUBLIC_IP)])
                self.assertEqual(self.resolve.call_count, 2)
                self.assertEqual(final.request.call_args.args[:2], ("GET", "/final"))
                first.close.assert_called_once()
                final.close.assert_called_once()
                if not limit_exceeded:
                    self.assertEqual((result.data.url, result.data.origin_url, result.data.text),
                                     (f"https://{HOST}/final", URL, "Official notice."))

    def test_t07_07_stream_size_is_enforced_with_unknown_length(self):
        with patch("travel_evidence_reader.MAX_ORIGINAL", 8):
            for body in (b"12345678", b"123456789"):
                with self.subTest(size=len(body)):
                    response = reply(chunks=[body])
                    self.dial.return_value = connection(response)
                    result = self.reader.read(URL)
                    self.assertEqual(result.status, "success" if len(body) == 8 else "invalid_response")
                    if len(body) > 8:
                        self.assertEqual(result.reason, "file_too_large")

    def test_t07_07_response_declared_oversize_is_rejected_without_reading(self):
        response = reply(size=MAX_ORIGINAL + 1)
        self.dial.return_value = connection(response)
        result = self.reader.read(URL)
        self.assertEqual((result.status, result.reason), ("invalid_response", "file_too_large"))
        response.read1.assert_not_called()

    def test_t07_07_resolution_exhausts_deadline_before_dispatch(self):
        self.dial.return_value = connection(reply(chunks=[b"Official notice."]))
        with patch("travel_evidence_reader.monotonic", return_value=0) as clock:
            def resolve(*args, **kwargs):
                clock.return_value = 11
                return dns_results(PUBLIC_IP)

            self.resolve.side_effect = resolve
            result = self.reader.read(URL)
        self.resolve.assert_called_once()
        self.assertEqual(result.status, "timeout")
        self.dial.assert_not_called()

    def test_t07_07_utf8_redirect_preserves_encoded_filename(self):
        target = "/%E8%B4%B5%E5%B7%9E.html"
        self.dial.side_effect = [connection(reply(302, location=target)),
                                 connection(reply(chunks=[b"Official notice."]))]
        result = self.reader.read(URL)
        self.assertEqual(result.status, "success")
        self.assertEqual(result.data.url, f"https://{HOST}{target}")


    def test_t07_07_unicode_path_is_encoded_for_the_http_request(self):
        transport = connection(reply(chunks=[b"Official notice."]))
        self.dial.return_value = transport
        result = self.reader.read(f"https://{HOST}/贵州.html?地点=贵阳")
        self.assertEqual(result.status, "success")
        path = "/%E8%B4%B5%E5%B7%9E.html?%E5%9C%B0%E7%82%B9=%E8%B4%B5%E9%98%B3"
        self.assertEqual(transport.request.call_args.args, ("GET", path))
        self.assertEqual(result.data.url, f"https://{HOST}{path}")
