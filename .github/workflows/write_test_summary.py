import argparse
import json
import os
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any


def parse_junit(junit_path: Path) -> dict[str, Any]:
    tree = ET.parse(junit_path)
    root = tree.getroot()
    suites = [root] if root.tag == 'testsuite' else root.findall('testsuite')

    tests = sum(int(suite.attrib.get('tests', 0)) for suite in suites)
    failures = sum(int(suite.attrib.get('failures', 0)) for suite in suites)
    errors = sum(int(suite.attrib.get('errors', 0)) for suite in suites)
    skipped = sum(int(suite.attrib.get('skipped', 0)) for suite in suites)
    duration = sum(float(suite.attrib.get('time', 0.0)) for suite in suites)
    passed = max(0, tests - failures - errors - skipped)

    return {
        'passed': passed,
        'failures': failures,
        'errors': errors,
        'skipped': skipped,
        'duration': duration,
    }


def load_coverage(cov_path: Path) -> dict[str, Any]:
    return json.loads(cov_path.read_text(encoding='utf-8'))


def is_test_file(path: str) -> bool:
    file_path = Path(path)
    return file_path.suffix == '.py' and ('tests' in file_path.parts or file_path.name.startswith('test_'))


def format_test_bullet(junit_stats: dict[str, Any] | None) -> str:
    if junit_stats is None:
        return '- **Tests:** Results unavailable (pytest did not produce JUnit XML).'
    return (
        f"- **Tests:** {junit_stats['passed']} passed, {junit_stats['failures']} failed, "
        f"{junit_stats['errors']} errors, {junit_stats['skipped']} skipped "
        f"({junit_stats['duration']:.2f}s)"
    )


def build_compact_section(
    python_version: str, junit_stats: dict[str, Any] | None, head_cov: dict[str, Any] | None
) -> str:
    lines = [f'### Test Results (Python {python_version})', '', format_test_bullet(junit_stats)]
    if head_cov is not None:
        totals = head_cov['totals']
        pct = float(totals['percent_covered'])
        lines.append(f"- **Line coverage:** {pct:.2f}% ({totals['covered_lines']} / {totals['num_statements']})")
    return '\n'.join(lines) + '\n'


def format_delta_note(delta_pct: float, changed_files: list[str]) -> str:
    has_test_changes = any(is_test_file(path) for path in changed_files)
    if has_test_changes:
        if delta_pct > 0.005:
            return f'New/updated tests in this PR improved coverage by **{delta_pct:+.2f}%**.'
        if delta_pct < -0.005:
            return f'Test files were modified in this PR, while total coverage changed by **{delta_pct:+.2f}%**.'
        return f'Test files were modified in this PR; total coverage is unchanged (**{delta_pct:+.2f}%**).'
    return f'No test files were added or modified in this PR (coverage delta: **{delta_pct:+.2f}%**).'


def build_file_coverage_lines(
    changed_files: list[str],
    base_files: dict[str, Any],
    head_files: dict[str, Any],
) -> list[str]:
    relevant = sorted({path for path in changed_files if path in head_files or path in base_files})
    if not relevant:
        return ['', 'No tracked Python source files were modified in this PR.']

    lines = [
        '',
        '### Changed File Coverage',
        '',
        '| File | Base | PR | Delta | Covered / Stmts |',
        '| --- | ---: | ---: | ---: | ---: |',
    ]
    for path in relevant:
        base_summary = base_files.get(path, {}).get('summary')
        head_summary = head_files.get(path, {}).get('summary')

        base_pct = float(base_summary['percent_covered']) if base_summary is not None else None
        head_pct = float(head_summary['percent_covered']) if head_summary is not None else None

        base_cell = f'{base_pct:.2f}%' if base_pct is not None else '—'
        head_cell = f'{head_pct:.2f}%' if head_pct is not None else '—'

        if base_pct is not None and head_pct is not None:
            delta_cell = f'{head_pct - base_pct:+.2f}%'
        elif head_pct is not None:
            delta_cell = 'new'
        else:
            delta_cell = 'removed'

        if head_summary is not None:
            counts_cell = f"{head_summary['covered_lines']} / {head_summary['num_statements']}"
        else:
            counts_cell = '—'

        lines.append(f'| `{path}` | {base_cell} | {head_cell} | {delta_cell} | {counts_cell} |')

    return lines


def build_comparison_lines(
    head_cov: dict[str, Any],
    base_cov: dict[str, Any],
    changed_files: list[str],
    base_ref: str | None,
) -> list[str]:
    base_totals = base_cov['totals']
    head_totals = head_cov['totals']
    base_pct = float(base_totals['percent_covered'])
    head_pct = float(head_totals['percent_covered'])
    delta_pct = head_pct - base_pct
    delta_lines = int(head_totals['covered_lines']) - int(base_totals['covered_lines'])
    base_label = f'Base (`{base_ref}`)' if base_ref else 'Base'

    lines = [
        '',
        f'| Metric | {base_label} | PR | Delta |',
        '| --- | ---: | ---: | ---: |',
        f'| Line coverage | {base_pct:.2f}% | {head_pct:.2f}% | {delta_pct:+.2f}% |',
        (
            f"| Covered lines | {base_totals['covered_lines']} / {base_totals['num_statements']} | "
            f"{head_totals['covered_lines']} / {head_totals['num_statements']} | {delta_lines:+d} |"
        ),
        '',
        format_delta_note(delta_pct, changed_files),
    ]
    lines.extend(build_file_coverage_lines(changed_files, base_cov.get('files', {}), head_cov.get('files', {})))
    return lines


def build_standalone_lines(head_cov: dict[str, Any], base_ref: str | None) -> list[str]:
    totals = head_cov['totals']
    pct = float(totals['percent_covered'])
    lines = [
        '',
        '| Metric | Value |',
        '| --- | ---: |',
        f'| Line coverage | {pct:.2f}% |',
        f"| Covered lines | {totals['covered_lines']} / {totals['num_statements']} |",
        f"| Missing lines | {totals['missing_lines']} |",
    ]
    if base_ref:
        lines.extend(['', f'Base branch (`{base_ref}`) coverage comparison was unavailable for this run.'])
    return lines


def build_detailed_section(
    args: argparse.Namespace,
    junit_stats: dict[str, Any] | None,
    head_cov: dict[str, Any] | None,
    base_cov: dict[str, Any] | None,
    changed_files: list[str],
) -> str:
    lines = [f'## Test & Coverage Summary (Python {args.python_version})', '', format_test_bullet(junit_stats)]

    if head_cov is not None and base_cov is not None:
        lines.extend(build_comparison_lines(head_cov, base_cov, changed_files, args.base_ref))
    elif head_cov is not None:
        lines.extend(build_standalone_lines(head_cov, args.base_ref))

    return '\n'.join(lines) + '\n'


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='Write pytest and coverage summary to GITHUB_STEP_SUMMARY.')
    parser.add_argument('--python-version', required=True)
    parser.add_argument('--junit-xml', type=Path)
    parser.add_argument('--head-coverage', type=Path)
    parser.add_argument('--base-coverage', type=Path)
    parser.add_argument('--changed-files', type=Path)
    parser.add_argument('--base-ref')
    parser.add_argument('--detailed', action='store_true')
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    junit_stats = parse_junit(args.junit_xml) if args.junit_xml and args.junit_xml.exists() else None
    head_cov = load_coverage(args.head_coverage) if args.head_coverage and args.head_coverage.exists() else None
    base_cov = load_coverage(args.base_coverage) if args.base_coverage and args.base_coverage.exists() else None

    changed_files: list[str] = []
    if args.changed_files and args.changed_files.exists():
        changed_files = [
            line.strip() for line in args.changed_files.read_text(encoding='utf-8').splitlines() if line.strip()
        ]

    if args.detailed:
        markdown = build_detailed_section(args, junit_stats, head_cov, base_cov, changed_files)
    else:
        markdown = build_compact_section(args.python_version, junit_stats, head_cov)

    summary_path = os.environ.get('GITHUB_STEP_SUMMARY')
    if summary_path:
        with Path(summary_path).open('a', encoding='utf-8') as summary_file:
            summary_file.write(markdown)
    else:
        print(markdown, end='')

    return 0


if __name__ == '__main__':
    raise SystemExit(main())
