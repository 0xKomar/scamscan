"""ftf/capture.py refuses what must never be opened; checked without network (IP literals, schemes)."""

import pytest

from ftf.capture import CaptureError, check_url


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8000/api/health",
        "http://localhost/",
        "http://10.0.0.5/",
        "http://192.168.1.1/admin",
        "http://169.254.169.254/latest/meta-data",
        "http://[::1]/",
        "file:///etc/passwd",
        "ftp://93.184.215.14/",
        "javascript:alert(1)",
        "http://intranet.local/",
    ],
)
def test_refused(url):
    with pytest.raises(CaptureError):
        check_url(url)


def test_public_ip_and_bare_host_are_accepted():
    assert check_url("http://93.184.215.14/x") == "http://93.184.215.14/x"
    assert check_url("93.184.215.14").startswith("https://")
