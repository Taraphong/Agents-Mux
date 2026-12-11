"""A command marks a connector only when it uses that service.

The connector page reads this flag to draw the red frame. A command that only
mentions a service name must not mark it, or a general failure would turn cards
red that the Agent never touched.
"""

from core import connectors


def failed_ids() -> set[str]:
    return {item["id"] for item in connectors.connector_payload({}) if item["failed"]}


def test_failed_command_marks_the_token_variable_it_reads():
    connectors._failed_connectors.clear()
    connectors.record_command_result(
        'curl -H "Authorization: Bearer $SLACK_BOT_TOKEN" https://slack.com/api',
        False,
    )
    assert failed_ids() == {"slack"}


def test_braces_and_percent_forms_of_the_variable_are_read():
    connectors._failed_connectors.clear()
    connectors.record_command_result("curl -d token=${SLACK_BOT_TOKEN}", False)
    assert failed_ids() == {"slack"}
    connectors.record_command_result("curl -d token=%SLACK_BOT_TOKEN%", True)
    assert failed_ids() == set()


def test_failed_command_marks_the_service_command_it_runs():
    connectors._failed_connectors.clear()
    connectors.record_command_result("slack-cli post --text hi", False)
    assert failed_ids() == {"slack"}


def test_a_prefix_before_the_service_command_still_counts():
    connectors._failed_connectors.clear()
    connectors.record_command_result("sudo slack-cli post", False)
    assert failed_ids() == {"slack"}


def test_a_service_command_after_a_separator_still_counts():
    connectors._failed_connectors.clear()
    connectors.record_command_result("cd /tmp && gmail send", False)
    assert failed_ids() == {"google"}


def test_a_mention_of_the_name_is_not_a_call():
    connectors._failed_connectors.clear()
    for command in (
        "curl -s https://slack.com/api/auth.test",
        "git log --grep slack",
        "npm run slack",
        "ls slack",
        "grep -r telegram .",
    ):
        connectors.record_command_result(command, False)
    assert failed_ids() == set()


def test_a_successful_command_clears_the_mark():
    connectors._failed_connectors.clear()
    connectors.record_command_result("slack-cli post", False)
    connectors.record_command_result("slack-cli post", True)
    assert failed_ids() == set()


def test_a_command_without_a_service_changes_nothing():
    connectors._failed_connectors.clear()
    connectors.record_command_result("ls -la", False)
    assert failed_ids() == set()
