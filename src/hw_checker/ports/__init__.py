"""Ports layer: interfaces (Protocol/ABC) for every external capability.

May depend on: domain.
"""

from hw_checker.ports.architecture_evidence import ArchitectureEvidenceReader
from hw_checker.ports.assignments import AssignmentSource
from hw_checker.ports.authoring import AuthoringFiles
from hw_checker.ports.candidate_validation import CandidateValidator
from hw_checker.ports.checks import CheckCatalog, RequirementChecker
from hw_checker.ports.clock import Clock
from hw_checker.ports.code_host import CodeHost
from hw_checker.ports.execution import CodeRunner, DatabaseProvisioner
from hw_checker.ports.git import GitClient
from hw_checker.ports.llm import LLMClient
from hw_checker.ports.reporting import ReportWriter, StatusWriter
from hw_checker.ports.roster import RosterReader
from hw_checker.ports.source_files import SourceFiles
from hw_checker.ports.storage import (
    FindingRepository,
    ProposalRepository,
    ReportEditRepository,
    RunRepository,
)
from hw_checker.ports.templates import TextTemplates

__all__ = [
    "ArchitectureEvidenceReader",
    "AssignmentSource",
    "AuthoringFiles",
    "CandidateValidator",
    "CheckCatalog",
    "Clock",
    "CodeHost",
    "CodeRunner",
    "DatabaseProvisioner",
    "FindingRepository",
    "GitClient",
    "LLMClient",
    "ProposalRepository",
    "ReportEditRepository",
    "ReportWriter",
    "RequirementChecker",
    "RosterReader",
    "RunRepository",
    "SourceFiles",
    "StatusWriter",
    "TextTemplates",
]
