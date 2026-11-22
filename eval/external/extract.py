"""Stand-in for the prototype extractor (scratch proto/extract.py, lost) that adapt_urlscan.py imports as `X`.

adapt_urlscan.py only uses the prototype's helpers; the repo's extractor carries the same helpers
(eval/collect_urlscan_pl.py relies on them for the same feature names and normalisation).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from ftf.extractor.assets import is_library  # noqa: E402,F401
from ftf.extractor.common import (  # noqa: E402,F401
    is_public_host,
    is_shared_infra_ip,
    norm_asset_name,
    path_pattern,
    reg_domain,
)
from ftf.extractor.page import TRACK_PATTERNS  # noqa: E402,F401
