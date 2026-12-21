import pytest

from agent.prompts import DOMAIN_NOTES, build_system_prompt
from agent.schema import find_table, load_card, render_card
from agent.usage import Prices, Usage


def test_keys_detail_shows_keys_and_names_the_rest(card):
    text = render_card(card)
    assert "marts.fct_sales_line (fact, transaction)" in text
    assert "Grain: One line item." in text
    assert "- branch_key VARCHAR — -> dim_branch.branch_key" in text
    assert "other columns: sale_line_id, net_amount, sold_on, sale_no" in text
    assert "Net value in IDR." not in text  # non-key detail is for describe_table


def test_full_detail_shows_every_column(card):
    text = render_card(card, detail="full")
    assert "- net_amount DECIMAL(18,2) — Net value in IDR." in text
    assert "other columns" not in text
    with pytest.raises(ValueError):
        render_card(card, detail="some")


def test_find_table_accepts_qualified_and_mixed_case(card):
    assert find_table(card, "marts.DIM_BRANCH")["name"] == "dim_branch"
    assert find_table(card, " dim_branch ")["name"] == "dim_branch"
    assert find_table(card, "raw.sale") is None


def test_system_prompt_layers(card):
    base = build_system_prompt(card, domain_notes=False)
    with_notes = build_system_prompt(card)
    with_glossary = build_system_prompt(card, glossary="net_sales: sum(net_amount)")
    assert "marts.dim_branch" in base and DOMAIN_NOTES not in base
    assert with_notes.startswith(base) and with_notes.endswith(DOMAIN_NOTES)
    assert with_glossary.endswith("Business glossary:\n\nnet_sales: sum(net_amount)")
    assert "at most 50 rows" in build_system_prompt(card, max_rows=50)


def test_the_real_card_renders_every_table_and_every_column_once_asked():
    card = load_card()
    keys = render_card(card)
    full = render_card(card, detail="full")
    for table in card["tables"]:
        assert f"marts.{table['name']} (" in keys
        for column in table["columns"]:
            assert f"- {column['name']} " in full
    # Small enough to send whole on every request.
    assert len(build_system_prompt(card)) < 12_000
    assert len(build_system_prompt(card, detail="full")) < 16_000


def test_domain_notes_only_name_columns_that_exist():
    card = load_card()
    columns = {c["name"] for t in card["tables"] for c in t["columns"]}
    for name in ["is_voided", "valid_from", "valid_to", "is_current", "qty_on_hand", "stock_value", "snapshot_date",
                 "member_key", "is_member", "branch_type", "product_id", "member_id", "employee_id"]:
        assert name in columns, name
        assert name in DOMAIN_NOTES, name


def test_usage_adds_up():
    total = Usage(100, 10, 80) + Usage(50, 5)
    assert total == Usage(150, 15, 80)
    assert total.total_tokens == 165


def test_cost_per_million_tokens():
    usage = Usage(input_tokens=1_000_000, output_tokens=100_000, cached_tokens=800_000)
    assert Prices(input=3.0, output=15.0).cost(usage) == pytest.approx(3.0 + 1.5)
    # Cached tokens are part of the input and billed at their own price.
    assert Prices(input=3.0, output=15.0, cached_input=0.3).cost(usage) == pytest.approx(0.6 + 0.24 + 1.5)
    assert Prices(input=3.0, output=15.0).cost(Usage()) == 0
