#!/usr/bin/env python3
"""
JIRA Bulk Upload Script

Uploads Epics, Stories, and Subtasks from a CSV file to JIRA Cloud
using the bulk issue creation API.
"""

import argparse
import csv
import os
import re
import sys
from typing import Any

import requests
from dotenv import load_dotenv


# Column name mapping: CSV header -> JIRA field
# Note: "ID" and "Parent ID" are internal fields for linking and are NOT sent to JIRA
COLUMN_MAPPING = {
    "Project": "project",
    "Summary": "summary",
    "Issue Type": "issuetype",
    "Description": "description",
    "Reporter": "reporter",
    "Assignee": "assignee",
    "Priority": "priority",
    "Story point estimate": "customfield_10016",
    "Acceptance Criteria": "customfield_10075",
}

# Fields that require Atlassian Document Format (ADF)
ADF_FIELDS = {"description", "customfield_10075"}

# Maximum issues per bulk API request (JIRA limit)
BATCH_SIZE = 50


def parse_line_type(line: str) -> tuple[str, str, bool]:
    """
    Parse a line and determine its type.
    Returns: (type, text_content, is_checked) where type is one of:
    - 'bullet': line starts with '- ' or '* '
    - 'ordered': line starts with '1. ', '2. ', etc.
    - 'task': line starts with '[]', '[ ]', '[x]', or '[X]'
    - 'paragraph': regular text
    """
    stripped = line.strip()

    # Check for bullet list: starts with '- ' or '* '
    if stripped.startswith("- ") or stripped.startswith("* "):
        return ("bullet", stripped[2:].strip(), False)

    # Check for ordered list: starts with number followed by '. '
    ordered_match = re.match(r"^(\d+)\.\s+(.*)$", stripped)
    if ordered_match:
        return ("ordered", ordered_match.group(2).strip(), False)

    # Check for task list: starts with '[]', '[ ]', '[x]', or '[X]'
    task_match = re.match(r"^\[([xX\s]?)\]\s*(.*)$", stripped)
    if task_match:
        is_checked = task_match.group(1).lower() == "x"
        return ("task", task_match.group(2).strip(), is_checked)

    # Default to paragraph
    return ("paragraph", stripped, False)


def create_list_item(text: str) -> dict[str, Any]:
    """Create a list item with paragraph content."""
    return {
        "type": "listItem",
        "content": [
            {
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": text}
                ] if text else []
            }
        ]
    }


def create_task_item(text: str, is_checked: bool) -> dict[str, Any]:
    """Create a task list item with checkbox state."""
    return {
        "type": "taskItem",
        "attrs": {"state": "DONE" if is_checked else "TODO"},
        "content": [
            {"type": "text", "text": text}
        ] if text else []
    }


def text_to_adf(text: str) -> dict[str, Any]:
    """
    Convert plain text to Atlassian Document Format (ADF).
    Supports:
    - Bullet lists (lines starting with '- ' or '* ')
    - Numbered lists (lines starting with '1. ', '2. ', etc.)
    - Task lists (lines starting with '[]', '[ ]', '[x]', '[X]')
    - Regular paragraphs
    """
    if not text:
        return {
            "type": "doc",
            "version": 1,
            "content": []
        }

    content = []
    current_list_type = None
    current_list_items = []

    def flush_list():
        """Add accumulated list items to content."""
        nonlocal current_list_type, current_list_items
        if current_list_items:
            if current_list_type == "bullet":
                content.append({
                    "type": "bulletList",
                    "content": current_list_items
                })
            elif current_list_type == "ordered":
                content.append({
                    "type": "orderedList",
                    "content": current_list_items
                })
            elif current_list_type == "task":
                content.append({
                    "type": "taskList",
                    "attrs": {"localId": "task-list-1"},
                    "content": current_list_items
                })
            current_list_items = []
            current_list_type = None

    for line in text.split("\n"):
        if not line.strip():
            continue

        line_type, line_text, is_checked = parse_line_type(line)

        if line_type == "paragraph":
            # Flush any pending list
            flush_list()
            content.append({
                "type": "paragraph",
                "content": [
                    {"type": "text", "text": line_text}
                ]
            })
        elif line_type in ("bullet", "ordered"):
            # If switching list types, flush the old list
            if current_list_type and current_list_type != line_type:
                flush_list()
            current_list_type = line_type
            current_list_items.append(create_list_item(line_text))
        elif line_type == "task":
            # If switching list types, flush the old list
            if current_list_type and current_list_type != "task":
                flush_list()
            current_list_type = "task"
            current_list_items.append(create_task_item(line_text, is_checked))

    # Flush any remaining list
    flush_list()

    return {
        "type": "doc",
        "version": 1,
        "content": content
    }


def load_config() -> dict[str, str]:
    """Load JIRA configuration from environment variables."""
    load_dotenv()

    config = {
        "base_url": os.getenv("JIRA_BASE_URL", "").rstrip("/"),
        "email": os.getenv("JIRA_EMAIL", ""),
        "api_token": os.getenv("JIRA_API_TOKEN", ""),
    }

    missing = [k for k, v in config.items() if not v]
    if missing:
        print(f"Error: Missing environment variables: {', '.join(missing)}")
        print("Please copy .env.example to .env and fill in your values.")
        sys.exit(1)

    return config


def read_csv(file_path: str) -> list[dict[str, str]]:
    """Read CSV file and return list of row dictionaries."""
    if not os.path.exists(file_path):
        print(f"Error: File not found: {file_path}")
        sys.exit(1)

    with open(file_path, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    if not rows:
        print("Error: CSV file is empty")
        sys.exit(1)

    # Validate required columns
    required = ["ID", "Issue Type", "Summary", "Project"]
    missing = [col for col in required if col not in rows[0]]
    if missing:
        print(f"Error: Missing required columns: {', '.join(missing)}")
        sys.exit(1)

    return rows


def group_issues_by_type(
    rows: list[dict[str, str]],
) -> tuple[list[dict], list[dict], list[dict]]:
    """
    Group rows by issue type and return (epics, stories, subtasks).
    Also builds a mapping of temp_id -> row for parent lookups.
    """
    epics = []
    stories = []
    subtasks = []

    # Build temp_id -> row mapping for parent lookups
    id_to_row = {row["ID"]: row for row in rows}

    for row in rows:
        issue_type = row.get("Issue Type", "").strip()
        parent_id = row.get("Parent ID", "").strip()

        # Determine issue type and validate parent relationship
        if issue_type == "Epic":
            epics.append(row)
        elif issue_type == "Story":
            if parent_id and parent_id in id_to_row:
                parent_type = id_to_row[parent_id].get("Issue Type", "")
                if parent_type != "Epic":
                    print(
                        f"Warning: Story '{row['Summary']}' has non-Epic parent, skipping parent link"
                    )
            stories.append(row)
        elif issue_type == "Subtask":
            if parent_id and parent_id in id_to_row:
                parent_type = id_to_row[parent_id].get("Issue Type", "")
                if parent_type != "Story":
                    print(
                        f"Warning: Subtask '{row['Summary']}' has non-Story parent, skipping parent link"
                    )
            subtasks.append(row)
        else:
            print(f"Warning: Unknown issue type '{issue_type}' for '{row['Summary']}'")

    return epics, stories, subtasks


def build_issue_payload(
    row: dict[str, str], temp_id_to_jira_key: dict[str, str]
) -> dict[str, Any]:
    """Build JIRA issue payload from a CSV row."""
    fields: dict[str, Any] = {}

    # Map columns to JIRA fields
    for csv_col, jira_field in COLUMN_MAPPING.items():
        value = row.get(csv_col, "").strip()
        if not value:
            continue

        if jira_field == "project":
            fields["project"] = {"key": value}
        elif jira_field == "issuetype":
            fields["issuetype"] = {"name": value}
        elif jira_field == "priority":
            fields["priority"] = {"name": value}
        elif jira_field == "reporter":
            fields["reporter"] = {"id": value}
        elif jira_field == "assignee":
            fields["assignee"] = {"id": value}
        elif jira_field == "customfield_10016":
            # Story point estimate - numeric field (integer)
            try:
                # Try int first, fall back to float for decimal values
                num_value = float(value)
                fields[jira_field] = int(num_value) if num_value.is_integer() else num_value
            except ValueError:
                print(f"Warning: Invalid story point estimate value '{value}'")
        elif jira_field in ADF_FIELDS:
            # Rich text fields require Atlassian Document Format
            fields[jira_field] = text_to_adf(value)
        else:
            fields[jira_field] = value

    # Handle parent reference - uses internal "Parent ID" column to look up the real JIRA key
    parent_id = row.get("Parent ID", "").strip()
    if parent_id and parent_id in temp_id_to_jira_key:
        fields["parent"] = {"key": temp_id_to_jira_key[parent_id]}

    return {"fields": fields}


def create_issues_bulk(
    config: dict[str, str],
    rows: list[dict[str, str]],
    temp_id_to_jira_key: dict[str, str],
    issue_type_name: str,
) -> dict[str, str]:
    """
    Create multiple issues via JIRA bulk API.
    Handles batching to stay within JIRA's 50 issue limit per request.
    Returns mapping of temp_id -> created JIRA key.
    """
    if not rows:
        return {}

    url = f"{config['base_url']}/rest/api/3/issue/bulk"
    auth = (config["email"], config["api_token"])
    headers = {"Content-Type": "application/json", "Accept": "application/json"}

    total_count = len(rows)
    total_batches = (total_count + BATCH_SIZE - 1) // BATCH_SIZE
    print(f"\nCreating {total_count} {issue_type_name}(s) in {total_batches} batch(es)...")

    result_mapping = {}

    # Process in batches of BATCH_SIZE
    for batch_num in range(total_batches):
        start_idx = batch_num * BATCH_SIZE
        end_idx = min(start_idx + BATCH_SIZE, total_count)
        batch_rows = rows[start_idx:end_idx]

        print(f"  Batch {batch_num + 1}/{total_batches}: issues {start_idx + 1}-{end_idx}")

        # Build payloads for this batch
        issue_updates = []
        for row in batch_rows:
            payload = build_issue_payload(row, temp_id_to_jira_key)
            issue_updates.append(payload)

        request_body = {"issueUpdates": issue_updates}

        try:
            response = requests.post(
                url, json=request_body, auth=auth, headers=headers, timeout=120
            )
        except requests.RequestException as e:
            print(f"    Error: Request failed: {e}")
            continue

        if response.status_code not in (200, 201):
            print(f"    Error: API returned {response.status_code}")
            try:
                error_data = response.json()
                if "errors" in error_data:
                    for error in error_data["errors"]:
                        print(f"      - {error}")
                if "errorMessages" in error_data:
                    for msg in error_data["errorMessages"]:
                        print(f"      - {msg}")
            except Exception:
                print(f"      Response: {response.text[:500]}")
            continue

        # Parse response and build mapping for this batch
        try:
            data = response.json()
            issues = data.get("issues", [])
            errors = data.get("errors", [])

            # Map created issues back to temp IDs
            for i, row in enumerate(batch_rows):
                if i < len(issues) and issues[i].get("key"):
                    temp_id = row["ID"]
                    jira_key = issues[i]["key"]
                    result_mapping[temp_id] = jira_key
                    print(f"    Created: {jira_key} - {row['Summary']}")
                elif i < len(errors) and errors[i]:
                    print(f"    Failed: {row['Summary']}")
                    for field, msgs in errors[i].get("errors", {}).items():
                        print(f"      {field}: {msgs}")
                    for msg in errors[i].get("errorMessages", []):
                        print(f"      {msg}")

        except Exception as e:
            print(f"    Error parsing response: {e}")

    return result_mapping


def main():
    parser = argparse.ArgumentParser(
        description="Bulk upload issues to JIRA from a CSV file"
    )
    parser.add_argument("csv_file", help="Path to the CSV file containing issues")
    args = parser.parse_args()

    # Load configuration
    config = load_config()
    print(f"Using JIRA instance: {config['base_url']}")

    # Read and parse CSV
    rows = read_csv(args.csv_file)
    print(f"Read {len(rows)} rows from CSV")

    # Group issues by type
    epics, stories, subtasks = group_issues_by_type(rows)
    print(f"Found: {len(epics)} Epic(s), {len(stories)} Story/Stories, {len(subtasks)} Subtask(s)")

    # Mapping of temp IDs to created JIRA keys
    temp_id_to_jira_key: dict[str, str] = {}

    # Phase 1: Create Epics
    if epics:
        epic_mapping = create_issues_bulk(config, epics, temp_id_to_jira_key, "Epic")
        temp_id_to_jira_key.update(epic_mapping)

    # Phase 2: Create Stories (with Epic parents)
    if stories:
        story_mapping = create_issues_bulk(
            config, stories, temp_id_to_jira_key, "Story"
        )
        temp_id_to_jira_key.update(story_mapping)

    # Phase 3: Create Subtasks (with Story parents)
    if subtasks:
        subtask_mapping = create_issues_bulk(
            config, subtasks, temp_id_to_jira_key, "Subtask"
        )
        temp_id_to_jira_key.update(subtask_mapping)

    # Summary
    total_created = len(temp_id_to_jira_key)
    total_attempted = len(rows)
    print(f"\nComplete! Created {total_created}/{total_attempted} issues.")

    if total_created < total_attempted:
        print("Some issues failed to create. Check the output above for details.")
        sys.exit(1)


if __name__ == "__main__":
    main()
