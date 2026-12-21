"""The FEEL and variable-scope stand-in in tools/feel_subset.py.

Each case is written from a statement or example on the 8.10 docs pages listed in docs/day06_feel_notes.md. The
stand-in is NOT Camunda's engine, so a passing test shows that the stand-in matches my reading of the docs.
"""

import pytest

from feel_subset import (
    FeelSubsetError, Scope, apply_input_mappings, complete_job, evaluate, parse, set_path,
)


# ---- expressions vs static values ---------------------------------------------------------------


def test_text_without_a_leading_equals_sign_is_a_static_value():
    assert evaluate("PT2H") == "PT2H"
    assert evaluate("  order-items ") == "order-items"


def test_literals_can_be_written_as_expressions():
    assert evaluate('= "foo"') == "foo"
    assert evaluate("= 21") == 21
    assert evaluate("= 2.5") == 2.5
    assert evaluate("= true") is True
    assert evaluate("= null") is None


# ---- variables -----------------------------------------------------------------------------------


def test_a_missing_variable_is_null():
    assert evaluate("= x") is None
    assert evaluate("= x", {"x": 5}) == 5


def test_a_path_into_a_context_reads_an_entry_and_a_path_into_nothing_is_null():
    assert evaluate("= order.customer", {"order": {"customer": "Paul"}}) == "Paul"
    assert evaluate("= order.customer", {"order": {}}) is None
    assert evaluate("= order.customer.name", {}) is None
    assert evaluate("= order.customer", {"order": "not a context"}) is None


def test_names_with_special_characters_can_be_escaped_with_backticks():
    assert evaluate("= `first name`", {"first name": "Ada"}) == "Ada"
    assert evaluate("= order.`total price`", {"order": {"total price": 9}}) == 9


# ---- comparison ----------------------------------------------------------------------------------


@pytest.mark.parametrize("expression, expected", [
    ("= 5 = 5", True), ("= 5 != 5", False), ("= 3 < 5", True), ("= 5 <= 5", True), ("= 6 > 5", True),
    ("= 5 >= 6", False), ('= "a" < "b"', True), ('= "b" = "b"', True),
])
def test_comparison_of_two_values_of_the_same_type(expression, expected):
    assert evaluate(expression) is expected


def test_equality_with_null_is_always_true_or_false_never_null():
    assert evaluate("= null = null") is True
    assert evaluate('= "foo" = null') is False
    assert evaluate("= x = null") is True  # a missing variable is null
    assert evaluate("= x != null", {"x": 1}) is True
    assert evaluate("= x != null") is False


def test_comparing_values_of_different_types_gives_null():
    assert evaluate('= "5" < 6') is None
    assert evaluate('= 5 = "5"') is None
    assert evaluate("= x > 5") is None  # null against a number
    assert evaluate("= true < false") is None  # booleans have no order


# ---- three-valued logic: the examples from the boolean expressions page -------------------------


@pytest.mark.parametrize("expression, expected", [
    ("= true and true", True), ("= true and false", False), ("= true and null", None),
    ('= true and "otherwise"', None), ("= false and null", False), ('= false and "otherwise"', False),
    ("= true or false", True), ("= false or false", False), ("= true or null", True),
    ('= true or "otherwise"', True), ("= false or null", None), ('= false or "otherwise"', None),
])
def test_and_or_follow_the_ternary_logic_of_the_docs(expression, expected):
    assert evaluate(expression) is expected


def test_and_binds_tighter_than_or_and_comparison_tighter_than_and():
    assert evaluate("= true or false and false") is True
    assert evaluate("= 1 < 2 and 2 < 3") is True


def test_not_flips_a_boolean_and_keeps_null():
    assert evaluate("= not(true)") is False
    assert evaluate("= not(false)") is True
    assert evaluate("= not(null)") is None


# ---- if, instance of, is defined, get or else ----------------------------------------------------


def test_if_takes_the_else_branch_unless_the_condition_is_true():
    assert evaluate('= if 5 < 10 then "low" else "high"') == "low"
    assert evaluate('= if 12 < 10 then "low" else "high"') == "high"
    assert evaluate('= if null then "low" else "high"') == "high"  # the docs' own example
    assert evaluate('= if "text" then "low" else "high"') == "high"


def test_if_can_be_chained_and_wrapped_in_parentheses():
    chain = '= if x < 1 then "a" else if x < 2 then "b" else "c"'
    assert [evaluate(chain, {"x": v}) for v in (0, 1, 2)] == ["a", "b", "c"]
    assert evaluate('= (if true then 1 else 2) + 10') == 11


@pytest.mark.parametrize("expression, expected", [
    ("= 1 instance of number", True), ("= 1 instance of string", False), ("= 1 instance of Any", True),
    ("= null instance of Any", False),  # the docs' own example
    ('= "a" instance of string', True), ("= true instance of boolean", True),
])
def test_instance_of(expression, expected):
    assert evaluate(expression) is expected


def test_is_defined_is_false_for_null_and_for_a_missing_variable_or_property():
    assert evaluate("= is defined(1)") is True
    assert evaluate("= is defined(null)") is False
    assert evaluate("= is defined(x)") is False
    assert evaluate("= is defined(x.y)") is False
    assert evaluate("= is defined(x.y)", {"x": {"y": 0}}) is True


def test_get_or_else_returns_the_default_only_for_null():
    assert evaluate('= get or else("this", "default")') == "this"
    assert evaluate('= get or else(null, "default")') == "default"
    assert evaluate("= get or else(x, 0)") == 0
    assert evaluate("= get or else(x, 0)", {"x": 4}) == 4


# ---- arithmetic and strings ----------------------------------------------------------------------


def test_arithmetic_and_string_concatenation():
    assert evaluate("= 2 + 3 * 4") == 14
    assert evaluate("= (2 + 3) * 4") == 20
    assert evaluate("= -5 + 2") == -3
    assert evaluate('= "order-" + group', {"group": "gold"}) == "order-gold"
    assert evaluate('= "a" + 1') is None
    assert evaluate("= 1 / 0") is None


# ---- limits of the stand-in ----------------------------------------------------------------------


@pytest.mark.parametrize("expression", [
    "= for x in [1] return x", "= some x in [1] satisfies x > 0", "= [1, 2, 3][item > 1][2]x",
    "= x between 1 and 2", "= x in (1, 2)", "= 5 instance of function", "= if true then 1",
    "= not()", "= (1", "= 1 2", "= ?",
])
def test_syntax_outside_the_slice_is_rejected_not_guessed(expression):
    with pytest.raises(FeelSubsetError):
        evaluate(expression)


def test_parse_accepts_the_text_after_the_equals_sign():
    assert parse("x > 1")[0] == "cmp"


# ---- variable scopes: the examples on the Variables page ----------------------------------------


def _scopes():
    root = Scope({"a": 1, "b": 2})
    subprocess = root.child()
    subprocess.variables["c"] = 3
    task_a = subprocess.child()
    task_a.variables["b"] = "local"
    task_b = subprocess.child()
    return root, subprocess, task_a, task_b


def test_an_inner_variable_covers_an_outer_one_of_the_same_name_and_outer_scopes_stay_visible():
    root, subprocess, task_a, task_b = _scopes()
    assert task_a.visible() == {"a": 1, "b": "local", "c": 3}
    assert task_b.visible() == {"a": 1, "b": 2, "c": 3}
    assert root.visible() == {"a": 1, "b": 2}  # c is not visible outside the subprocess


def test_propagation_updates_the_nearest_scope_with_the_name_and_creates_new_ones_in_the_root():
    root, subprocess, task_a, task_b = _scopes()
    complete_job(task_b, {"b": "B", "c": "C", "d": "D"})
    assert root.variables == {"a": 1, "b": "B", "d": "D"}
    assert subprocess.variables == {"c": "C"}
    assert task_a.variables == {"b": "local"}  # a sibling's local variable is untouched
    assert task_b.variables == {}


def test_a_local_variable_blocks_a_later_write_of_the_same_name_and_the_write_is_lost():
    process = Scope({"x": "before"})
    task = apply_input_mappings(process, [("=x", "x")])  # local copy named x
    complete_job(task, {"x": "after"})  # no output mapping
    assert task.variables["x"] == "after"
    assert process.variables["x"] == "before"  # never reached the process instance


def test_an_output_mapping_gets_the_value_out_of_the_scope():
    process = Scope({"x": "before"})
    task = apply_input_mappings(process, [("=x", "x")])
    complete_job(task, {"x": "after"}, [("=x", "x")])
    assert process.variables["x"] == "after"


# ---- input mappings: the examples table ----------------------------------------------------------


def _inputs(variables, mappings):
    return apply_input_mappings(Scope(variables), mappings).variables


def test_input_mapping_examples():
    assert _inputs({"orderId": "order-123"}, [("=orderId", "reference")]) == {"reference": "order-123"}
    assert _inputs({"customer": {"name": "John"}}, [("=customer.name", "sender")]) == {"sender": "John"}
    assert _inputs({}, [('="Peter"', "sender")]) == {"sender": "Peter"}
    assert _inputs({"customer": {"name": "John"}}, [("", "customer")]) == {"customer": None}


def test_two_input_mappings_can_build_one_nested_variable():
    local = _inputs({"customer": "John", "iban": "DE456"}, [("=customer", "sender.name"), ("=iban", "sender.iban")])
    assert local == {"sender": {"name": "John", "iban": "DE456"}}


def test_input_mappings_run_in_order_and_a_source_may_read_an_earlier_target():
    local = _inputs({"name": "Ada"}, [("=name", "who"), ('="Dear " + who', "greeting")])
    assert local == {"who": "Ada", "greeting": "Dear Ada"}


def test_a_source_that_does_not_exist_maps_null_and_input_mappings_do_not_touch_the_process():
    process = Scope({"orderId": "o-1"})
    task = apply_input_mappings(process, [("=missing", "copy")])
    assert task.variables == {"copy": None}
    assert process.variables == {"orderId": "o-1"}


# ---- output mappings: the examples table and the "only mapped variables" rule ------------------


def _outputs(result, mappings):
    process = Scope({})
    complete_job(process.child(), result, mappings)
    return process.variables


def test_output_mapping_examples():
    assert _outputs({"status": "Ok"}, [("=status", "paymentStatus")]) == {"paymentStatus": "Ok"}
    result = {"result": {"status": "Ok", "transactionId": "t-789"}}
    mappings = [("=result.status", "paymentStatus"), ("=result.transactionId", "transactionId")]
    assert _outputs(result, mappings) == {"paymentStatus": "Ok", "transactionId": "t-789"}


def test_with_an_output_mapping_unmapped_job_variables_are_not_merged_and_without_one_everything_is():
    result = {"status": "Ok", "debug": "x"}
    assert _outputs(result, [("=status", "paymentStatus")]) == {"paymentStatus": "Ok"}
    assert _outputs(result, []) == {"status": "Ok", "debug": "x"}


def test_nested_output_targets_are_not_modelled():
    with pytest.raises(FeelSubsetError):
        _outputs({"a": 1}, [("=a", "order.status")])


def test_set_path_creates_contexts_and_replaces_non_contexts():
    target = {"a": 1}
    set_path(target, "a.b", 2)
    assert target == {"a": {"b": 2}}


# ---- day 23: lists, contexts, filters and count ---------------------------------------------------


def test_list_and_context_literals():
    assert evaluate("= [1, 2, 3]") == [1, 2, 3]
    assert evaluate("= []") == []
    assert evaluate("= {a: 1, b: x}", {"x": "y"}) == {"a": 1, "b": "y"}
    assert evaluate('= {"a b": 1}') == {"a b": 1}
    assert evaluate("= {}") == {}
    assert evaluate("= {nested: {d: 3}}") == {"nested": {"d": 3}}


def test_a_context_entry_may_read_the_entries_before_it():
    assert evaluate("= {a: 2, b: a + 1}") == {"a": 2, "b": 3}


def test_filter_assigns_each_element_to_item():
    assert evaluate("= [1, 2, 3, 4][item > 2]") == [3, 4]
    assert evaluate("= [1, 2, 3, 4][item > 10]") == []


def test_filter_lets_a_context_element_be_read_by_key_as_well_as_through_item():
    rows = {"rows": [{"valid": True, "n": 1}, {"valid": False, "n": 2}, {"valid": False, "n": 3}]}
    assert evaluate("= rows[valid = false]", rows) == [{"valid": False, "n": 2}, {"valid": False, "n": 3}]
    assert evaluate("= rows[item.n >= 2]", rows) == [{"valid": False, "n": 2}, {"valid": False, "n": 3}]
    assert evaluate("= rows[valid = false][1].n", rows) == 2


def test_a_filter_keeps_only_elements_where_the_condition_is_true():
    # null (a missing key, a null element) is not true, so the element is left out
    assert evaluate("= rows[item.valid = true]", {"rows": [{"valid": True}, None, {"x": 1}]}) == [{"valid": True}]
    assert evaluate("= rows[item.valid != true]", {"rows": [{"valid": True}, None, {"x": 1}]}) == [None, {"x": 1}]


def test_a_literal_index_counts_from_one_and_from_the_end_when_negative():
    assert evaluate("= [10, 20, 30][1]") == 10
    assert evaluate("= [10, 20, 30][-1]") == 30
    assert evaluate("= [10, 20, 30][4]") is None
    assert evaluate("= [10, 20, 30][0]") is None


def test_a_filter_on_null_is_null_and_on_something_that_is_not_a_list_is_outside_the_slice():
    assert evaluate("= missing[item > 1]") is None
    with pytest.raises(FeelSubsetError):
        evaluate("= x[item > 1]", {"x": 5})


def test_count_of_a_list():
    assert evaluate("= count([1, 2, 3])") == 3
    assert evaluate("= count([])") == 0
    assert evaluate("= count(rows[item > 1])", {"rows": [1, 2, 3]}) == 2
    assert evaluate("= count(rows) = 0", {"rows": []}) is True
    assert evaluate("= count(missing)") is None
    assert evaluate("= count(5)") is None


# ---- Day 25: floor, min and max ------------------------------------------------------------------


def test_floor_rounds_a_number_down_and_gives_null_for_anything_else():
    assert evaluate("= floor(12345.67 / 100) * 100") == 12300
    assert evaluate("= floor(-1.5)") == -2
    assert evaluate("= floor(3)") == 3
    assert evaluate('= floor("3")') is None
    assert evaluate("= floor(missing)") is None


def test_min_and_max_take_a_list_or_several_arguments():
    assert evaluate("= min([4, 2, 9])") == 2
    assert evaluate("= max([4, 2, 9])") == 9
    assert evaluate("= min(4, 2, 9)") == 2
    assert evaluate("= max(4, 2, 9)") == 9
    assert evaluate("= min(7)") == 7
    assert evaluate("= min(rows)", {"rows": [3, 1, 2]}) == 1


def test_min_and_max_of_nothing_useful_are_null():
    assert evaluate("= min([])") is None
    assert evaluate("= max([1, null, 3])") is None  # a null element: the result is null (my reading)
    assert evaluate('= max([1, "a"])') is None       # mixed types
    assert evaluate("= min(missing)") is None


def test_min_and_max_compare_text_when_every_element_is_text():
    assert evaluate('= min(["b", "a"])') == "a"
    assert evaluate('= max("b", "a")') == "b"


def test_floor_takes_one_argument_and_min_needs_at_least_one():
    with pytest.raises(FeelSubsetError):
        evaluate("= floor(1, 2)")
    with pytest.raises(FeelSubsetError):
        evaluate("= min()")
