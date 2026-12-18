import pytest
from unittest.mock import patch, MagicMock
from typer.testing import CliRunner
from actorio_cli.main import app
from actorio_cli.config import Config, save_config

runner = CliRunner()
EMPTY = {"results": [], "pagination": {"page": 1, "per_page": 20, "total": 0, "has_more": False}}


def _login():
    save_config(Config(base_url="https://a", token="t", token_label="l"))


@patch("actorio_cli.commands._common.Client")
def test_favorites_search(mock_client_cls, isolated_config_path):
    _login()
    m = MagicMock(); m.search.return_value = EMPTY; mock_client_cls.return_value = m
    result = runner.invoke(app, ["favorites", "search", "--country", "DE"])
    assert result.exit_code == 0, result.output
    assert m.search.call_args.args[0] == "favorites"


@patch("actorio_cli.commands._common.Client")
def test_amazon_search(mock_client_cls, isolated_config_path):
    _login()
    m = MagicMock(); m.search.return_value = EMPTY; mock_client_cls.return_value = m
    result = runner.invoke(app, ["amazon", "search", "lego"])
    assert result.exit_code == 0
    assert m.search.call_args.args[0] == "amazon"
    assert "lego" in str(m.search.call_args.args[1])


def test_reverse_command_removed():
    """Reverse search runs in the webapp frontend only (issue #1)."""
    result = runner.invoke(app, ["reverse", "search", "B00X"])
    assert result.exit_code != 0
    assert "No such command" in result.output


@patch("actorio_cli.commands._common.Client")
def test_search_sends_advanced_filters(mock_client_cls, isolated_config_path):
    _login()
    m = MagicMock()
    m.search.return_value = {
        "results": [],
        "pagination": {"page": 1, "per_page": 20, "total": 0, "has_more": False},
    }
    m.last_credits = None
    mock_client_cls.return_value = m
    result = runner.invoke(
        app,
        [
            "products", "search", "lego",
            "--roi-min", "25",
            "--profit-month-min", "100",
            "--missing-fba",
            "--category", "toys",
            "--category", "games",
            "--marketplace", "DE",
        ],
    )
    assert result.exit_code == 0, result.output
    params = m.search.call_args.args[1]
    assert params["roi_min"] == 25.0
    assert params["profit_month_min"] == 100.0
    assert params["missing_fba"] == "true"
    assert params["category"] == ["toys", "games"]
    assert params["marketplace"] == "DE"


@patch("actorio_cli.commands._common.Client")
def test_buy_credits_prints_url(mock_client_cls, isolated_config_path):
    _login()
    m = MagicMock()
    m.purchase_info.return_value = {"purchase_url": "https://app.actorio.com/subscriptions/cli_credits/"}
    mock_client_cls.return_value = m
    with patch("typer.launch") as mock_launch:
        result = runner.invoke(app, ["buy-credits"])
    assert result.exit_code == 0, result.output
    assert "cli_credits" in result.output
    mock_launch.assert_called_once()

    with patch("typer.launch") as mock_launch:
        result = runner.invoke(app, ["buy-credits", "--no-open"])
    assert result.exit_code == 0
    mock_launch.assert_not_called()


@pytest.mark.parametrize("kind", ["products", "favorites", "amazon"])
def test_no_export_commands(kind):
    """There are no exports (#10): results are read in the terminal or chat."""
    result = runner.invoke(app, [kind, "export"])
    assert result.exit_code != 0
    assert "export" not in runner.invoke(app, [kind, "--help"]).output.lower()
