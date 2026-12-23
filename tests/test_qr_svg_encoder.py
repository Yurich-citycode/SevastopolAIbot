from __future__ import annotations

import base64

from ecosystem_http import _qr_svg_data_uri


def test_qr_svg_uses_core_matrix_without_optional_image_backend() -> None:
    encoded = _qr_svg_data_uri("qr_test-token-123")
    prefix, payload = encoded.split(",", 1)
    assert prefix == "data:image/svg+xml;base64"
    svg = base64.b64decode(payload).decode("utf-8")
    assert '<svg xmlns="http://www.w3.org/2000/svg"' in svg
    assert "<path d=\"M" in svg
    assert "qr_test-token-123" not in svg
