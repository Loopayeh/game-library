"""Tests for the self-update repository override and GitHub token retry."""
from __future__ import annotations

import atexit
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest import mock

_TEST_HOME = tempfile.mkdtemp(prefix="gl-updater-tests-")
atexit.register(shutil.rmtree, _TEST_HOME, ignore_errors=True)
os.environ["LOCALAPPDATA"] = _TEST_HOME
os.environ["APPDATA"] = _TEST_HOME

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import gamelibrary as core  # noqa: E402
import gamelibrary_app as app  # noqa: E402
import updater as up  # noqa: E402


class FakeResponse:
    def __init__(self, body=b""):
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _clean_env(**extra):
    env = {k: v for k, v in os.environ.items()
           if k not in ("GAMELIBRARY_UPDATE_REPO", "GAMELIBRARY_GH_TOKEN", "GITHUB_TOKEN")}
    env.update(extra)
    return env


class UpdateRepoTests(unittest.TestCase):
    def test_local_updater_module_wins_over_sibling_checkout(self):
        self.assertEqual(Path(up.__file__).resolve(),
                         (ROOT / "updater.py").resolve())

    def test_normalize_update_repo(self):
        self.assertEqual(up.normalize_update_repo("Loopayeh/game-library-releases"),
                         "Loopayeh/game-library-releases")
        self.assertEqual(up.normalize_update_repo("Loopayeh/game-library-releases.git"),
                         "Loopayeh/game-library-releases")
        self.assertEqual(up.normalize_update_repo(" https://github.com/Acme/GL-Releases.git "),
                         "Acme/GL-Releases")
        self.assertEqual(up.normalize_update_repo("http://www.github.com/a/b/"), "a/b")
        self.assertEqual(up.normalize_update_repo("https://github.com/a/b.git/"), "a/b")
        for bad in ("", "   ", "not a repo", "owner", "owner/repo/extra",
                    "owner/..", "own er/repo", "https://gitlab.com/a/b",
                    "owner/repo?x=1", "owner/repo#tag", None):
            self.assertEqual(up.normalize_update_repo(bad), "", repr(bad))

    def test_resolve_update_repo_priority_and_invalid_overrides(self):
        self.assertEqual(up.UPDATE_REPO_ENV, "GAMELIBRARY_UPDATE_REPO")
        default = "Loopayeh/game-library"
        self.assertEqual(up.resolve_update_repo(default, environ={}), default)
        self.assertEqual(up.resolve_update_repo(default, setting="loopayeh/releases",
                                                environ={}), "loopayeh/releases")
        self.assertEqual(up.resolve_update_repo(
            default, setting="loopayeh/releases",
            environ={"GAMELIBRARY_UPDATE_REPO": "Env/Releases"}), "Env/Releases")
        # full URLs are normalized at every level
        self.assertEqual(up.resolve_update_repo(
            default, setting="https://github.com/acme/set-releases.git", environ={}),
            "acme/set-releases")
        self.assertEqual(up.resolve_update_repo(
            default, setting="acme/set-releases",
            environ={"GAMELIBRARY_UPDATE_REPO": "https://github.com/Env/Releases/"}),
            "Env/Releases")
        # invalid overrides are ignored and never break the fallback chain
        self.assertEqual(up.resolve_update_repo(
            default, setting="bad repo",
            environ={"GAMELIBRARY_UPDATE_REPO": "also bad"}), default)
        self.assertEqual(up.resolve_update_repo(
            default, setting="https://github.com/good/releases",
            environ={"GAMELIBRARY_UPDATE_REPO": "bad"}), "good/releases")

    def test_update_repo_env_beats_setting_and_default_in_real_environ(self):
        with mock.patch.dict(os.environ, _clean_env(GAMELIBRARY_UPDATE_REPO="pub/releases"),
                             clear=True):
            self.assertEqual(up.resolve_update_repo("priv/src", setting="set/repo"),
                             "pub/releases")
        with mock.patch.dict(os.environ, _clean_env(), clear=True):
            self.assertEqual(up.resolve_update_repo("priv/src", setting="set/repo"),
                             "set/repo")
            self.assertEqual(up.resolve_update_repo("priv/src"), "priv/src")


class FetchLatestTokenTests(unittest.TestCase):
    def test_fetch_latest_retries_anonymously_when_token_is_rejected(self):
        calls = []

        def fake(req, timeout=12):
            calls.append(req.get_header("Authorization"))
            if req.get_header("Authorization"):
                raise urllib.error.HTTPError(req.full_url, 401, "Bad credentials", {}, None)
            return FakeResponse(json.dumps({"tag_name": "v3.0.0", "assets": []}).encode())

        with mock.patch.dict(os.environ, _clean_env(), clear=True), \
                mock.patch("urllib.request.urlopen", side_effect=fake):
            info = up.fetch_latest("loopayeh/game-library-releases", token="stale-token")
        self.assertEqual(info["tag"], "v3.0.0")
        self.assertEqual(calls, ["Bearer stale-token", None])

    def test_fetch_latest_uses_env_token_and_retries_anonymous(self):
        calls = []

        def fake(req, timeout=12):
            calls.append(req.get_header("Authorization"))
            raise urllib.error.HTTPError(req.full_url, 401, "Bad credentials", {}, None)

        with mock.patch.dict(os.environ, _clean_env(GAMELIBRARY_GH_TOKEN="env-token"),
                             clear=True), \
                mock.patch("urllib.request.urlopen", side_effect=fake):
            self.assertIsNone(up.fetch_latest("loopayeh/game-library"))
        self.assertEqual(calls, ["Bearer env-token", None])

        calls.clear()
        with mock.patch.dict(os.environ, _clean_env(GITHUB_TOKEN="gh-token"), clear=True), \
                mock.patch("urllib.request.urlopen", side_effect=fake):
            self.assertIsNone(up.fetch_latest("loopayeh/game-library"))
        self.assertEqual(calls, ["Bearer gh-token", None])

    def test_fetch_latest_without_token_never_sends_authorization(self):
        calls = []

        def fake(req, timeout=12):
            calls.append(req.get_header("Authorization"))
            raise urllib.error.URLError("offline")

        with mock.patch.dict(os.environ, _clean_env(), clear=True), \
                mock.patch("urllib.request.urlopen", side_effect=fake):
            self.assertIsNone(up.fetch_latest("loopayeh/game-library"))
        self.assertEqual(calls, [None])

    def test_fetch_latest_stable_vs_prerelease_and_token_header(self):
        releases = [
            {"tag_name": "v2.3.1-pre2", "name": "pre2", "prerelease": True, "assets": []},
            {"tag_name": "v2.3.0", "name": "stable", "prerelease": False, "assets": []},
            {"tag_name": "v2.4.0", "name": "draft", "draft": True, "assets": []},
        ]
        calls = []

        def fake(req, timeout=12):
            calls.append(req.get_header("Authorization"))
            return FakeResponse(json.dumps(releases).encode())

        with mock.patch.dict(os.environ, _clean_env(), clear=True), \
                mock.patch("urllib.request.urlopen", side_effect=fake):
            stable = up.fetch_latest("o/r", token="tok")
            pre = up.fetch_latest("o/r", token="tok", include_prereleases=True)
        self.assertEqual(stable["tag"], "v2.3.0")
        self.assertEqual(pre["tag"], "v2.3.1-pre2")
        self.assertEqual(calls, ["Bearer tok", "Bearer tok"])


class BridgeUpdateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.data_dir = self.tmp_path / "data"
        self.data_dir.mkdir()
        self.enterContext(mock.patch.dict(os.environ, _clean_env(), clear=True))
        self.enterContext(mock.patch.object(core, "_user_data_dir",
                                            return_value=str(self.data_dir)))
        self.release = {
            "tag": "v9.9.9",
            "name": "v9.9.9",
            "body": "notes",
            "assets": [{"name": "GameLibrary.exe",
                        "url": "https://example.test/GameLibrary.exe",
                        "size": 3}],
        }

    def tearDown(self):
        self.tmp.cleanup()

    def test_update_repo_env_setting_and_default_in_bridge(self):
        api = app.Api()
        self.assertEqual(api._update_repo(), core.UPDATE_REPO)
        self.assertEqual(api.get_about()["update_repo"], core.UPDATE_REPO)

        # update_repo in settings.json (save_settings accepts it; URLs normalize)
        self.assertTrue(api.save_settings(
            {"update_repo": "https://github.com/Acme/GameLibrary-Releases.git"})["ok"])
        self.assertEqual(api._update_repo(), "Acme/GameLibrary-Releases")
        self.assertEqual(api.get_about()["update_repo"], "Acme/GameLibrary-Releases")
        # persisted and loaded by a new Api instance
        self.assertEqual(app.Api()._update_repo(), "Acme/GameLibrary-Releases")

        # GAMELIBRARY_UPDATE_REPO env beats the setting
        with mock.patch.dict(os.environ, {"GAMELIBRARY_UPDATE_REPO": "Env/Releases"}):
            self.assertEqual(api._update_repo(), "Env/Releases")
            self.assertEqual(api.get_about()["update_repo"], "Env/Releases")
        with mock.patch.dict(os.environ, {"GAMELIBRARY_UPDATE_REPO": "not a repo"}):
            self.assertEqual(api._update_repo(), "Acme/GameLibrary-Releases")

    def test_check_updates_and_download_update_use_resolved_repo_and_token(self):
        api = app.Api()
        api.save_settings({"update_repo": "Acme/GameLibrary-Releases",
                           "github_token": "set-token"})
        with mock.patch.object(up, "fetch_latest", return_value=self.release) as fetch:
            r = api.check_updates()
        fetch.assert_called_once_with("Acme/GameLibrary-Releases", token="set-token",
                                      include_prereleases=False)
        self.assertTrue(r["ok"])
        self.assertTrue(r["newer"])
        self.assertEqual(r["current"], core.APP_VERSION)

        with mock.patch.object(up, "fetch_latest", return_value=self.release) as fetch, \
                mock.patch.object(up, "download") as download, \
                mock.patch.object(up, "stage_and_restart", return_value=False), \
                mock.patch("tempfile.mkdtemp",
                           return_value=str(self.tmp_path / "upd")):
            r = api.download_update()
        fetch.assert_called_once_with("Acme/GameLibrary-Releases", token="set-token",
                                      include_prereleases=False)
        download.assert_called_once_with(
            "https://example.test/GameLibrary.exe",
            str(self.tmp_path / "upd" / "GameLibrary.exe"))
        self.assertTrue(r["ok"])
        self.assertFalse(r["restart"])
        self.assertEqual(r["path"], str(self.tmp_path / "upd" / "GameLibrary.exe"))

    def test_env_override_used_by_check_and_prerelease_flag_preserved(self):
        api = app.Api()
        api.save_settings({"update_prerelease": True})
        with mock.patch.dict(os.environ,
                             {"GAMELIBRARY_UPDATE_REPO": "https://github.com/Env/Releases.git",
                              "GAMELIBRARY_GH_TOKEN": "env-token"}):
            with mock.patch.object(up, "fetch_latest", return_value=self.release) as fetch:
                r = api.check_updates()
            fetch.assert_called_once_with("Env/Releases", token="env-token",
                                          include_prereleases=True)
            self.assertTrue(r["ok"])
            with mock.patch.object(up, "fetch_latest", return_value=self.release) as fetch:
                r = api.download_update()
            fetch.assert_called_once_with("Env/Releases", token="env-token",
                                          include_prereleases=True)

    def test_missing_release_error_names_repo_and_override_knobs(self):
        api = app.Api()
        with mock.patch.dict(os.environ, {"GAMELIBRARY_UPDATE_REPO": "Env/Releases"}):
            with mock.patch.object(up, "fetch_latest", return_value=None) as fetch:
                r = api.check_updates()
        fetch.assert_called_once_with("Env/Releases", token=None,
                                      include_prereleases=False)
        self.assertFalse(r["ok"])
        self.assertIn("Env/Releases", r["error"])
        self.assertIn("GAMELIBRARY_UPDATE_REPO", r["error"])
        self.assertIn("update_repo", r["error"])

    def test_gh_token_prefers_setting_then_env(self):
        api = app.Api()
        self.assertIsNone(api._gh_token())
        with mock.patch.dict(os.environ, {"GAMELIBRARY_GH_TOKEN": "env-tok"}):
            self.assertEqual(api._gh_token(), "env-tok")
            api.settings["github_token"] = "set-tok"
            self.assertEqual(api._gh_token(), "set-tok")
        api.settings.pop("github_token", None)
        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "gh-tok"}):
            self.assertEqual(api._gh_token(), "gh-tok")

    def test_classic_tk_update_check_resolves_env_and_setting_override(self):
        src = (ROOT / "gamelibrary.py").read_text(encoding="utf-8")
        self.assertIn("_settings = _web_settings()", src)
        self.assertIn("_up.resolve_update_repo(UPDATE_REPO,", src)
        self.assertIn('_settings.get("update_repo", "")', src)
        self.assertIn("_up.check_in_background(_repo, _done)", src)


if __name__ == "__main__":
    unittest.main()
