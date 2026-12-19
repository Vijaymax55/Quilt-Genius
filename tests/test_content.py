"""Phase 0: every reference solution passes its own tests; reviewed hints carry no code."""
from app.config import settings
from app.content import Content
from scripts.check_content import check


def test_content_passes_phase_0_checks():
    assert check(Content(settings.content_dir)) == []
