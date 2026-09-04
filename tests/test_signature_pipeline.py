"""Tests for signature_pipeline.py — Gmail client mocked."""

from unittest.mock import MagicMock, patch

import pytest

import signature_pipeline


class TestRenderLocationBlock:
    def test_basic(self):
        out = signature_pipeline.render_location_block(
            37.78, -122.42, 10.5, "San Francisco, United States"
        )
        assert out == "37.78°N, 122.42°W, 10.50m<br>Location: San Francisco, United States"

    def test_html_escapes_place(self):
        out = signature_pipeline.render_location_block(0.0, 0.0, 0.0, "<script>x</script>")
        assert "<script>" not in out
        assert "&lt;script&gt;" in out

    def test_negative_coords(self):
        out = signature_pipeline.render_location_block(-33.87, 151.21, 0.0, "Sydney, Australia")
        assert "33.87°S" in out
        assert "151.21°E" in out


class TestRenderTemplate:
    def test_substitutes_placeholder(self):
        tmpl = "<div>Corbin</div>{LOCATION_BLOCK}<div>--</div>"
        out = signature_pipeline.render_template(tmpl, 47.49, -121.80, 0.0, "North Bend, US")
        assert "{LOCATION_BLOCK}" not in out
        assert "47.49°N, 121.80°W, 0.00m<br>Location: North Bend, US" in out
        assert out.startswith("<div>Corbin</div>")
        assert out.endswith("<div>--</div>")

    def test_missing_placeholder_raises(self):
        with pytest.raises(RuntimeError, match="missing"):
            signature_pipeline.render_template("no marker here", 0, 0, 0, "Nowhere")


class TestLoadAccounts:
    def test_parses_toml(self, tmp_path):
        path = tmp_path / "accounts.toml"
        path.write_text(
            "[[account]]\n"
            'email = "a@x.com"\n'
            'auth_as = "a@x.com"\n'
            'template = "signatures/a@x.com.html"\n'
            "\n"
            "[[account]]\n"
            'email = "alias@x.com"\n'
            'template = "signatures/alias@x.com.html"\n'
        )
        accounts = signature_pipeline.load_accounts(str(path))
        assert len(accounts) == 2
        assert accounts[0].email == "a@x.com"
        assert accounts[0].auth_as == "a@x.com"
        assert accounts[1].email == "alias@x.com"
        # auth_as defaults to email when omitted
        assert accounts[1].auth_as == "alias@x.com"

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(RuntimeError, match="Missing"):
            signature_pipeline.load_accounts(str(tmp_path / "nope.toml"))

    def test_empty_raises(self, tmp_path):
        path = tmp_path / "accounts.toml"
        path.write_text("")
        with pytest.raises(RuntimeError, match="No \\[\\[account\\]\\]"):
            signature_pipeline.load_accounts(str(path))


class TestUpdateAll:
    def test_pushes_rendered_signature(self, tmp_path, monkeypatch):
        # Set up an accounts.toml + template in a temp repo dir.
        accounts = tmp_path / "accounts.toml"
        accounts.write_text(
            "[[account]]\n"
            'email = "me@x.com"\n'
            'auth_as = "me@x.com"\n'
            f'template = "{tmp_path}/sig.html"\n'
        )
        (tmp_path / "sig.html").write_text("Hi.<br>{LOCATION_BLOCK}<br>-Corbin")

        monkeypatch.setattr(signature_pipeline, "REPO_DIR", str(tmp_path))

        fake_creds = object()
        with (
            patch.object(
                signature_pipeline.gmail_signature,
                "get_credentials",
                return_value=("me@x.com", fake_creds),
            ) as get_creds,
            patch.object(signature_pipeline.gmail_signature, "set_signature") as set_sig,
        ):
            results = signature_pipeline.update_all(
                47.49, -121.80, 0.0, "North Bend, United States"
            )

        assert results == [("me@x.com", "ok")]
        get_creds.assert_called_once_with("me@x.com")
        args, _ = set_sig.call_args
        assert args[0] is fake_creds
        assert args[1] == "me@x.com"
        assert "47.49°N, 121.80°W, 0.00m" in args[2]
        assert "Location: North Bend, United States" in args[2]

    def test_per_account_failure_reported(self, tmp_path, monkeypatch):
        accounts = tmp_path / "accounts.toml"
        accounts.write_text(
            "[[account]]\n"
            'email = "ok@x.com"\n'
            f'template = "{tmp_path}/sig.html"\n'
            "\n[[account]]\n"
            'email = "bad@x.com"\n'
            f'template = "{tmp_path}/missing.html"\n'
        )
        (tmp_path / "sig.html").write_text("{LOCATION_BLOCK}")
        monkeypatch.setattr(signature_pipeline, "REPO_DIR", str(tmp_path))

        with (
            patch.object(
                signature_pipeline.gmail_signature,
                "get_credentials",
                return_value=("x", MagicMock()),
            ),
            patch.object(signature_pipeline.gmail_signature, "set_signature"),
        ):
            results = signature_pipeline.update_all(0, 0, 0, "Nowhere")

        statuses = dict(results)
        assert statuses["ok@x.com"] == "ok"
        assert statuses["bad@x.com"].startswith("error:")

    def test_creds_cached_per_auth_account(self, tmp_path, monkeypatch):
        accounts = tmp_path / "accounts.toml"
        accounts.write_text(
            "[[account]]\n"
            'email = "primary@x.com"\n'
            'auth_as = "primary@x.com"\n'
            f'template = "{tmp_path}/sig.html"\n'
            "\n[[account]]\n"
            'email = "alias@x.com"\n'
            'auth_as = "primary@x.com"\n'
            f'template = "{tmp_path}/sig.html"\n'
        )
        (tmp_path / "sig.html").write_text("{LOCATION_BLOCK}")
        monkeypatch.setattr(signature_pipeline, "REPO_DIR", str(tmp_path))

        with (
            patch.object(
                signature_pipeline.gmail_signature,
                "get_credentials",
                return_value=("primary@x.com", MagicMock()),
            ) as get_creds,
            patch.object(signature_pipeline.gmail_signature, "set_signature"),
        ):
            signature_pipeline.update_all(0, 0, 0, "Nowhere")

        # Both aliases share an auth_as, so we authenticate once.
        assert get_creds.call_count == 1
