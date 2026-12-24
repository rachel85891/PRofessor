"""Fixed wording of the status workbook, kept in one place."""

from hw_checker.domain import AssignmentStatus

STATUS_TEXT: dict[AssignmentStatus, str] = {
    AssignmentStatus.DONE: "Done",
    AssignmentStatus.NOT_STARTED: "Not started",
    AssignmentStatus.MOVED_ON: "Moved on to {next}",
    AssignmentStatus.NOT_CHECKED_BUILD: "Not checked (build failed)",
    AssignmentStatus.NOT_CHECKED_ENVIRONMENT: "Not checked (environment)",
    AssignmentStatus.NOT_CHECKED_CONDITION: "Not checked (needs review)",
    AssignmentStatus.NOT_CHECKED_YET: "Not checked yet",
}
"""The text of each status; `Moved on to {next}` names the next assignment (`HW3`)."""

MOVED_ON_LAST = "Moved on"
"""The text of `moved_on` for the last assignment, which has no next one."""

STATUS_MEANING: dict[AssignmentStatus, str] = {
    AssignmentStatus.DONE: "The assignment applies to the repo and was checked.",
    AssignmentStatus.NOT_STARTED: "The student has not started the assignment.",
    AssignmentStatus.MOVED_ON: "The student moved on to the next path; this one does not apply.",
    AssignmentStatus.NOT_CHECKED_BUILD: "The project did not build, so nothing could be checked.",
    AssignmentStatus.NOT_CHECKED_ENVIRONMENT: (
        "A problem on the checking machine kept every requirement from being checked."
    ),
    AssignmentStatus.NOT_CHECKED_CONDITION: (
        "Whether the assignment applies could not be decided; a reviewer decides."
    ),
    AssignmentStatus.NOT_CHECKED_YET: "The repo is in no stored round for this assignment.",
}
"""One line per status, for the workbook's "How to read" sheet."""

SHEET_STATUS = "Status"
SHEET_NOT_STARTED = "Not started"
SHEET_ASSIGNMENTS = "Assignments"
SHEET_HOW_TO_READ = "How to read"
STATUS_FIXED_HEADERS = ("Student", "Partner", "Repo URL")
STATUS_COUNT_HEADERS = ("Critical", "Major", "Minor", "Not evaluated")
STATUS_CANDIDATE_HEADERS = ("Candidates removed", "Candidates not judged")
STATUS_LAST_HEADERS = ("Last run", "Last run date", "Review PR")
NOT_STARTED_HEADERS = ("Assignment", "Student", "Repo URL")
ASSIGNMENTS_HEADERS = ("Id", "Title")
HOW_TO_READ_HEADERS = ("Status", "Meaning")
PREAMBLE = "Updated {updated} from the stored rounds; nothing is checked again."

COLUMN_MEANING: dict[str, str] = {
    STATUS_CANDIDATE_HEADERS[0]: (
        "In the repo's latest checked round: how many problems the code reviewer proposed "
        "that were removed before the report, because a validator or the judge rejected "
        "them. Blank when the round had no reviewer candidate."
    ),
    STATUS_CANDIDATE_HEADERS[1]: (
        "In the repo's latest checked round: how many problems the code reviewer proposed "
        "that the judge could not check, so they are not in the report. Blank when the "
        "round had no reviewer candidate."
    ),
}
"""One line per column that is not an assignment's, for the "How to read" sheet."""
