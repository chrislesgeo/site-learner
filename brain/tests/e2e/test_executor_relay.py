"""The Phase 1 executor suite, run through the real extension (SPEC §9 Phase 2 acceptance).

pytest collects the imported tests here, with this directory's `open_site`
(RelayDriver + extension) instead of tests/browser's (DirectCdpDriver).
"""

from ..browser.test_executor import *  # noqa: F403
