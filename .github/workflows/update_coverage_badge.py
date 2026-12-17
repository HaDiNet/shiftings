import json
import os
import re
import sys
from pathlib import Path

START_MARKER = '<!-- Start Coverage Badge -->'
END_MARKER = '<!-- End Coverage Badge -->'


def select_badge_color(percent: float) -> str:
    if percent >= 90.0:
        return 'brightgreen'
    if percent >= 80.0:
        return 'green'
    if percent >= 70.0:
        return 'yellowgreen'
    if percent >= 50.0:
        return 'yellow'
    if percent >= 30.0:
        return 'orange'
    return 'red'


def main() -> int:
    if len(sys.argv) != 2:
        print('Usage: update_coverage_badge.py <coverage-json-path>', file=sys.stderr)
        return 1

    coverage_path = Path(sys.argv[1])
    if not coverage_path.exists():
        print(f'Coverage file not found: {coverage_path}', file=sys.stderr)
        return 1

    try:
        data = json.loads(coverage_path.read_text(encoding='utf-8'))
        percent = float(data['totals']['percent_covered'])
    except (json.JSONDecodeError, KeyError, TypeError, ValueError) as exc:
        print(f'Failed to read coverage total from {coverage_path}: {exc}', file=sys.stderr)
        return 1

    readme = Path('README.md')
    content = readme.read_text(encoding='utf-8')
    if START_MARKER not in content or END_MARKER not in content:
        print('Coverage badge markers were not found in README.md.', file=sys.stderr)
        return 1

    repository = os.environ.get('GITHUB_REPOSITORY', '').strip()
    if not repository:
        print('GITHUB_REPOSITORY environment variable is not set.', file=sys.stderr)
        return 1

    color = select_badge_color(percent)
    badge = (
        f'[![Coverage](https://img.shields.io/badge/Coverage-{percent:.1f}%25-{color}'
        f'?logo=pytest&logoColor=white)]'
        f'(https://github.com/{repository}/actions/workflows/run_tests.yml)'
    )
    pattern = re.compile(rf'{re.escape(START_MARKER)}.*?{re.escape(END_MARKER)}', re.DOTALL)
    updated = pattern.sub(f'{START_MARKER}\n{badge}\n{END_MARKER}', content, count=1)
    readme.write_text(updated, encoding='utf-8')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
