"""toolchain.releases on made-up listings; never contacts a server."""

import json
from datetime import UTC, datetime

from packaging.specifiers import SpecifierSet
from packaging.version import Version

from toolchain import releases
from toolchain.releases import Release


def release(version, day=None):
    return Release(Version(version), datetime.fromisoformat(f"{day}T12:00:00+00:00") if day else None, version)


def test_pypi_skips_yanked_and_prereleases():
    def page(version, day, yanked=False):
        return [{"upload_time_iso_8601": f"{day}T12:00:00.000000Z", "yanked": yanked}]
    data = {"releases": {"1.0.0": page("1.0.0", "2026-01-01"), "1.1.0": page("1.1.0", "2026-11-01"),
                         "1.2.0rc1": page("1.2.0rc1", "2026-11-10"), "1.3.0": page("1.3.0", "2026-11-11", yanked=True),
                         "1.4.0": []}}
    found = releases.pypi("uv", lambda url: json.dumps(data).encode() if url == "https://pypi.org/pypi/uv/json" else b"")
    assert found == [Release(Version("1.0.0"), datetime(2026, 1, 1, 12, tzinfo=UTC), "1.0.0"),
                     Release(Version("1.1.0"), datetime(2026, 11, 1, 12, tzinfo=UTC), "1.1.0")]


def test_github_skips_drafts_prereleases_and_unparsable_tags():
    def entry(tag, **flags):
        return {"tag_name": tag, "published_at": "2026-11-01T12:00:00Z", "draft": False, "prerelease": False, **flags}
    data = [entry("v1.2.0"), entry("v1.3.0", draft=True), entry("v1.4.0", prerelease=True), entry("nightly"), entry("0.9.0")]
    urls = []

    def fetch(url):
        urls.append(url)
        return json.dumps(data).encode()
    found = releases.github("owner/tool", fetch)
    assert urls == ["https://api.github.com/repos/owner/tool/releases?per_page=100"]
    assert [(r.version, r.name) for r in found] == [(Version("1.2.0"), "v1.2.0"), (Version("0.9.0"), "0.9.0")]
    assert found[0].date == datetime(2026, 11, 1, 12, tzinfo=UTC)


def test_galaxy_follows_next_pages():
    def page(versions, next_link=None):
        return json.dumps({"data": [{"version": v, "created_at": "2026-11-01T12:00:00Z", "requires_ansible": req}
                                    for v, req in versions.items()], "links": {"next": next_link}}).encode()
    index = "https://galaxy.ansible.com/api/v3/plugin/ansible/content/published/collections/index"
    pages = {f"{index}/community/general/versions/?limit=100": page({"2.0.0": ">=2.16", "2.1.0rc1": ">=2.16"}, "/next?offset=100"),
             "https://galaxy.ansible.com/next?offset=100": page({"1.0.0": None})}
    found = releases.galaxy("community.general", lambda url: pages[url])
    assert [(r.name, str(spec)) for r, spec in found] == [("2.0.0", ">=2.16"), ("1.0.0", "")]
    assert found[0][1] == SpecifierSet(">=2.16")


def test_uv_pythons_lists_the_default_variant_only_without_dates():
    asked = []

    def run(argv):
        asked.append(argv)
        return json.dumps([{"version": "3.13.4", "variant": "default"}, {"version": "3.13.9", "variant": "freethreaded"},
                           {"version": "3.13.2"}])
    found = releases.uv_pythons("3.13", run)
    assert asked == [["uv", "python", "list", "cpython-3.13", "--only-downloads", "--output-format", "json"]]
    assert found == [Release(Version("3.13.4"), None, "3.13.4"), Release(Version("3.13.2"), None, "3.13.2")]


def test_newest_is_the_latest_within_what_is_allowed():
    found = [release("2.20.0"), release("2.21.3"), release("2.22.0")]
    assert releases.newest(found).name == "2.22.0"
    assert releases.newest(found, SpecifierSet("<2.22")).name == "2.21.3"
    assert releases.newest([]) is None


def test_newer_is_the_latest_after_the_pin_and_when_the_first_after_it_came_out():
    found = [release("2.20.0", "2026-01-01"), release("2.20.5", "2026-09-01"), release("2.21.3", "2026-10-05"),
             release("2.22.0", "2026-11-01")]
    latest, since = releases.newer(found, "2.20.0")
    assert (latest.name, since) == ("2.22.0", datetime(2026, 9, 1, 12, tzinfo=UTC))
    latest, since = releases.newer(found, "2.20.0", SpecifierSet("<2.22"))
    assert latest.name == "2.21.3"
    assert releases.newer(found, "2.22.0") is None


def test_newer_without_dates_has_none():
    assert releases.newer([release("3.13.4"), release("3.13.9")], "3.13.4") == (release("3.13.9"), None)
