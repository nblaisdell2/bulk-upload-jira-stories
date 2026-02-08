# JIRA Bulk Upload Script

A Python script for bulk uploading Epics, Stories, and Subtasks to JIRA Cloud from a CSV file. The script handles parent-child relationships automatically by creating issues in the correct order and linking them together.

## Features

- Bulk create issues using JIRA's bulk API (minimal API calls)
- Automatic parent-child linking (Epic → Story → Subtask)
- Maps human-readable CSV column names to JIRA field names
- Detailed progress output and error reporting

## Prerequisites

- Python 3.10+
- JIRA Cloud account with API access
- Personal Access Token from JIRA

## Setup

1. **Clone the repository and create a virtual environment:**

   ```bash
   git clone <repository-url>
   cd bulk-upload-jira-stories
   python -m venv venv
   ```

2. **Activate the virtual environment:**

   ```bash
   # Windows
   .\venv\Scripts\activate

   # macOS/Linux
   source venv/bin/activate
   ```

3. **Install dependencies:**

   ```bash
   pip install -r requirements.txt
   ```

4. **Configure JIRA credentials:**

   ```bash
   cp .env.example .env
   ```

   Edit `.env` with your JIRA details:
   - `JIRA_BASE_URL`: Your JIRA Cloud URL (e.g., `https://yourcompany.atlassian.net`)
   - `JIRA_EMAIL`: Your Atlassian account email
   - `JIRA_API_TOKEN`: Your API token ([create one here](https://id.atlassian.com/manage-profile/security/api-tokens))

## Usage

```bash
# python jira_bulk_upload.py <path-to-csv-file>
python jira_bulk_upload.py my_issues.csv
```

## CSV Format

The CSV file must include the following columns:

| Column               | Required | Sent to JIRA | Description                                                                    |
| -------------------- | -------- | ------------ | ------------------------------------------------------------------------------ |
| ID                   | Yes      | No           | Internal identifier for parent linking (e.g., 1, 2, 3)                         |
| Parent ID            | No       | No           | References parent's ID (Epic ID for Stories, Story ID for Subtasks)            |
| Project              | Yes      | Yes          | JIRA project key (e.g., "PROJ")                                                |
| Summary              | Yes      | Yes          | Issue title                                                                    |
| Issue Type           | Yes      | Yes          | Must be "Epic", "Story", or "Subtask"                                          |
| Description          | No       | Yes          | Issue description (supports bullet/numbered/task lists)                        |
| Reporter             | No       | Yes          | Atlassian account ID                                                           |
| Assignee             | No       | Yes          | Atlassian account ID                                                           |
| Priority             | No       | Yes          | Priority name (e.g., "High", "Medium", "Low")                                  |
| Story point estimate | No       | Yes          | Numeric estimate (maps to `customfield_10016`)                                 |
| Acceptance Criteria  | No       | Yes          | Text field (supports bullet/numbered/task lists) (maps to `customfield_10075`) |

### Example CSV

```csv
ID,Parent ID,Project,Summary,Issue Type,Description,Priority,Story point estimate
1,,PROJ,User Authentication,Epic,Implement user auth system,High,
2,1,PROJ,Login page,Story,Create login form,High,5
3,1,PROJ,Registration page,Story,Create registration form,High,8
4,2,PROJ,Email validation,Subtask,Add email format validation,Medium,1
```

In this example:

- Epic (ID=1) has no Parent ID since Epics are top-level
- Stories (ID=2,3) have Parent ID=1, linking them to the Epic
- Subtask (ID=4) has Parent ID=2, linking it to the "Login page" Story

### Rich Text Formatting

Description and Acceptance Criteria fields support rich text formatting:

- **Bullet lists**: Lines starting with `- ` or `* `
- **Numbered lists**: Lines starting with `1. `, `2. `, etc.
- **Task lists**: Lines starting with `[]`, `[ ]` (unchecked) or `[x]`, `[X]` (checked)

## How It Works

1. **Parse CSV**: Reads all rows and groups them by issue type
2. **Create Epics**: Bulk creates all Epics (in batches of 50), captures their JIRA keys
3. **Create Stories**: Bulk creates Stories with Epic keys as parents
4. **Create Subtasks**: Bulk creates Subtasks with Story keys as parents

The script uses JIRA's bulk API to minimize API calls. Issues are processed in batches of 50 (JIRA's limit per request).

## Customization

To modify the column-to-field mapping, edit the `COLUMN_MAPPING` dictionary in `jira_bulk_upload.py`:

```python
COLUMN_MAPPING = {
    "Project": "project",
    "Summary": "summary",
    "Issue Type": "issuetype",
    # Add or modify mappings here
}
```

## Troubleshooting

- **Missing environment variables**: Ensure `.env` file exists with all required values
- **Authentication errors**: Verify your email and API token are correct
- **Field errors**: Check that custom field IDs match your JIRA instance
- **Parent linking failures**: Ensure Parent ID values reference valid IDs of the correct issue type
