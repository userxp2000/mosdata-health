"""HTML reporter: render a ``HealthCheckResult`` through a Jinja2 template."""

from __future__ import annotations

from pathlib import Path

from jinja2 import Environment, FileSystemLoader

from mosdata_health import __version__
from mosdata_health.models import HealthCheckResult

_TEMPLATE_DIR = Path(__file__).parent / "templates"
_ENV = Environment(loader=FileSystemLoader(_TEMPLATE_DIR), autoescape=True)

#: (group title, severity) in report order.
_GROUPS = (
    ("Errors", "error"),
    ("Warnings", "warning"),
    ("Info", "info"),
)


def generate_html_report(result: HealthCheckResult) -> str:
    """Render a standalone HTML health report for a single dataset."""
    template = _ENV.get_template("report.html.j2")
    groups = []
    for title, severity in _GROUPS:
        issues = [issue for issue in result.issues if issue.severity == severity]
        if issues:
            groups.append({"title": title, "severity": severity, "issues": issues})
    return template.render(
        result=result,
        checked_at=f"{result.checked_at:%Y-%m-%d %H:%M:%S %Z}",
        groups=groups,
        version=__version__,
    )
