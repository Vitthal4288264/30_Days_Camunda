"""Secrets from files (day 20): what is read, what is refused, and that no message gives a path or a value away."""

import pytest

from camunda30.secret_files import MAX_SECRET_BYTES, SECRET_VARIABLES, resolve_secret_files

SECRET = "s3cret-value"


def secret_file(tmp_path, content, name="secret"):
    path = tmp_path / name
    path.write_bytes(content if isinstance(content, bytes) else content.encode("utf-8"))
    return str(path)


@pytest.mark.parametrize("name", SECRET_VARIABLES)
def test_the_content_of_the_file_becomes_the_variable_without_the_newline(tmp_path, name):
    env = {f"{name}_FILE": secret_file(tmp_path, SECRET + "\n")}
    resolved, problems = resolve_secret_files(env)
    assert (resolved[name], problems) == (SECRET, [])
    assert name not in env  # the mapping that came in is not changed


def test_without_file_variables_nothing_changes_and_nothing_is_read():
    env = {"CAMUNDA_CLIENT_SECRET": "direct", "CAMUNDA_CLIENT_SECRET_FILE": "  ", "OTHER_FILE": "/does/not/exist"}
    assert resolve_secret_files(env) == (env, [])


def test_the_variable_and_its_file_together_are_refused(tmp_path):
    env = {"PAYMENT_API_TOKEN": "direct", "PAYMENT_API_TOKEN_FILE": secret_file(tmp_path, SECRET)}
    resolved, problems = resolve_secret_files(env)
    assert problems == ["PAYMENT_API_TOKEN and PAYMENT_API_TOKEN_FILE are both set; set only one"]
    assert resolved["PAYMENT_API_TOKEN"] == "direct"


@pytest.mark.parametrize(
    ("content", "reason"),
    [
        (b"", "the file is empty"),
        (b"  \n", "the file is empty"),
        (b"first\nsecond\n", "the file must hold one line"),
        (b"first\rsecond", "the file must hold one line"),
        (b"x" * (MAX_SECRET_BYTES + 1), f"the file is larger than {MAX_SECRET_BYTES} bytes"),
        (b"\xff\xfe\xfd", "the file cannot be read (UnicodeDecodeError)"),
    ],
    ids=["empty", "blank", "two-lines", "carriage-return", "too-large", "not-utf8"],
)
def test_a_file_that_cannot_be_a_secret_is_refused(tmp_path, content, reason):
    resolved, problems = resolve_secret_files({"CAMUNDA_CLIENT_SECRET_FILE": secret_file(tmp_path, content)})
    assert problems == [f"CAMUNDA_CLIENT_SECRET_FILE: {reason}"]
    assert "CAMUNDA_CLIENT_SECRET" not in resolved


def test_the_largest_allowed_secret_is_read(tmp_path):
    resolved, problems = resolve_secret_files({"PAYMENT_API_TOKEN_FILE": secret_file(tmp_path, "x" * MAX_SECRET_BYTES)})
    assert problems == [] and len(resolved["PAYMENT_API_TOKEN"]) == MAX_SECRET_BYTES


@pytest.mark.parametrize("path", ["/no/such/file-s3cret", ".", "bad\0path"], ids=["missing", "a-folder", "nul-byte"])
def test_a_path_that_cannot_be_read_is_reported_without_the_path(path):
    _, problems = resolve_secret_files({"CAMUNDA_BASIC_AUTH_PASSWORD_FILE": path})
    (problem,) = problems
    assert problem.startswith("CAMUNDA_BASIC_AUTH_PASSWORD_FILE: the file cannot be read (")
    assert "s3cret" not in problem and "such" not in problem  # a secret pasted here by mistake stays out


def test_every_broken_file_is_reported_at_once():
    env = {f"{name}_FILE": "/no/such/file" for name in SECRET_VARIABLES}
    assert len(resolve_secret_files(env)[1]) == len(SECRET_VARIABLES)
