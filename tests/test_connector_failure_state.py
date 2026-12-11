"""A command that names a service and fails marks that connector in memory.

The connector page reads this flag to draw the red frame, so the matching and
the clearing rules are checked here without a server.
"""

from core import connectors


def failed_ids() -> set[str]:
    return {
        item["id"]
        for item in connectors.connector_payload({})
        if item["failed"]
    }


def test_failed_command_marks_the_named_service():
    connectors._failed_connectors.clear()
    connectors.record_command_result("curl -H \"$SLACK_BOT_TOKEN\" https://slack.com", False)
    assert failed_ids() == {"slack"}


def test_a_service_alias_marks_the_catalog_entry():
    connectors._failed_connectors.clear()
    connectors.record_command_result("gmail-cli send", False)
    assert failed_ids() == {"google"}


def test_a_successful_command_clears_the_mark():
    connectors._failed_connectors.clear()
    connectors.record_command_result("slack-cli post", False)
    connectors.record_command_result("slack-cli post", True)
    assert failed_ids() == set()


def test_a_command_without_a_service_name_changes_nothing():
    connectors._failed_connectors.clear()
    connectors.record_command_result("ls -la", False)
    assert failed_ids() == set()
