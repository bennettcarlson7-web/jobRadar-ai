import pytest

from app.matching.roletrack import classify_role_track

MANAGEMENT = ["Engineering Manager - Warehouse", "Engineering Manager, Data API", "Director of Engineering",
              "Head of Platform Engineering", "VP, Engineering", "Senior Manager, Software Engineering", "CTO",
              "Manager, Site Reliability Engineering"]
IC = ["Senior Software Engineer II - Ads Quality", "Staff Machine Learning Engineer, AI Platform",
      "Full-Stack Software Engineer, Signals", "Tech Lead, Payments Infrastructure", "Lead Backend Engineer",
      "Solutions Architect", "Senior Staff Engineer, Ads Formats, Catalogs and Safety"]


@pytest.mark.parametrize("title", MANAGEMENT)
def test_management_titles(title: str) -> None:
    assert classify_role_track(title) == "management"


@pytest.mark.parametrize("title", IC)
def test_individual_contributor_titles(title: str) -> None:
    assert classify_role_track(title) == "ic"


def test_lead_with_people_management_in_the_description_is_management() -> None:
    desc = "You will manage a team of 6 engineers, run performance reviews and grow the team."
    assert classify_role_track("Engineering Lead, Growth", desc) == "management"
    assert classify_role_track("Senior Engineer", desc) == "ic"  # the title decides when it isn't a lead role
