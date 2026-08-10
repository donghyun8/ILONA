from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
HOME_PATH = re.compile(r"/home/[A-Za-z0-9._-]+")


def _docstring_lines(tree: ast.Module) -> set[int]:
    """docstring 이 차지하는 줄 번호.

    설명하는 글에 예시 경로가 나오는 것은 문제가 아니다. 실행되는 코드에
    박힌 경로만 잡아야 한다 - 이 테스트 자신의 docstring 도 규칙을 설명하려고
    `/home/orin` 을 쓴다.
    """
    lines: set[int] = set()
    targets = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for node in ast.walk(tree):
        if not isinstance(node, targets):
            continue
        body = getattr(node, "body", None)
        if not body:
            continue
        first = body[0]
        if (
            isinstance(first, ast.Expr)
            and isinstance(first.value, ast.Constant)
            and isinstance(first.value.value, str)
        ):
            end = getattr(first, "end_lineno", first.lineno)
            lines.update(range(first.lineno, end + 1))
    return lines


class TestSuitePortabilityTest(unittest.TestCase):
    """테스트가 특정 머신의 절대경로에 묶이지 않게 막는다.

    받는 사람이 다른 경로에 풀면 하드코딩된 절대경로는 두 가지로 깨진다:

      - `Path("/home/orin/...").read_text()` -> FileNotFoundError -> **FAIL**
      - import 시점의 `sys.path.insert("/home/orin/...")` -> ModuleNotFoundError
        -> **모듈 수집 단계 ERROR** (그 파일의 테스트가 아예 돌지 않는다)

    둘 다 받는 사람이 자기 설치를 의심하게 만든다. 저장소 밖 경로는
    `tests/_paths.py` 한 곳에서만 해석하고, 없으면 skip 으로 끝나야 한다.

    실측 2026-08-07: 이 규칙을 세우기 전에는 `/home/orin` 이 없는 경로에서
    9개가 수집 ERROR, 5개가 FAIL 이었다. 지금은 364 OK / 12 skipped / 실패 0.
    """

    ALLOWED = {"_paths.py"}

    def test_no_test_file_hardcodes_a_home_directory(self):
        offenders = []
        for path in sorted(REPO.glob("tests/*.py")):
            if path.name in self.ALLOWED:
                continue
            source = path.read_text(encoding="utf-8")
            skip = _docstring_lines(ast.parse(source))
            for number, line in enumerate(source.splitlines(), 1):
                if number in skip or line.lstrip().startswith("#"):
                    continue  # 설명하는 글의 예시 경로는 실행되지 않는다
                if HOME_PATH.search(line):
                    offenders.append(f"{path.name}:{number}: {line.strip()}")

        self.assertEqual(
            offenders,
            [],
            "절대 홈 경로를 쓰지 말 것. tests/_paths.py 의 "
            "EDGE_VOICE_ROOT / FRONTEND_DIST 를 쓴다:\n  "
            + "\n  ".join(offenders),
        )

    def test_external_paths_are_overridable_by_the_runtime_variables(self):
        """런타임과 같은 변수로 덮어쓸 수 있어야 한다.

        테스트 전용 변수를 새로 만들면 포팅하는 사람이 같은 경로를 두 번
        알려줘야 한다.
        """
        source = (REPO / "tests" / "_paths.py").read_text(encoding="utf-8")

        self.assertIn("ILONA_EDGE_VOICE_ROOT", source)
        self.assertIn("ILONA_FRONTEND_DIST", source)
        # 형제 디렉터리 배치는 설정 없이 잡혀야 한다.
        self.assertIn("REPO_ROOT.parent", source)

    def test_frontend_bundle_is_found_by_glob_not_by_content_hash(self):
        """Vite 가 붙이는 내용 해시를 박으면 재빌드마다 테스트가 깨진다."""
        source = (REPO / "tests" / "test_frontend_runtime_patch.py").read_text(
            encoding="utf-8"
        )

        self.assertIn('self.read_dist("assets/index-*.js")', source)

        # 해시가 박힌 파일명이 실행되는 코드에 남아 있으면 안 된다. 왜 glob 을
        # 쓰는지 설명하는 docstring 은 그 이름을 예시로 들어야 하므로 뺀다.
        skip = _docstring_lines(ast.parse(source))
        code = "\n".join(
            line
            for number, line in enumerate(source.splitlines(), 1)
            if number not in skip and not line.lstrip().startswith("#")
        )

        self.assertNotIn("index-CbDPYPeH.js", code)


class PortingManualTest(unittest.TestCase):
    """포팅 매뉴얼이 실제 환경변수 목록과 어긋나지 않게 한다."""

    MANUAL = REPO / "docs" / "34_porting_manual_20260807.md"
    VARIABLE = re.compile(r"\b(?:ILONA|ORIN_CALLBACK)_[A-Z0-9_]+\b")
    READ_SITES = (
        re.compile(r'environ(?:\.get)?\(\s*["\']((?:ILONA|ORIN_CALLBACK)_[A-Z0-9_]+)'),
        re.compile(r'_environment_\w+\(\s*["\'](ILONA_[A-Z0-9_]+)'),
        re.compile(r'getenv\(\s*["\']((?:ILONA|ORIN_CALLBACK)_[A-Z0-9_]+)'),
        re.compile(r'\$\{((?:ILONA|ORIN_CALLBACK)_[A-Z0-9_]+)[:}]'),
        re.compile(r'^\s*export\s+((?:ILONA|ORIN_CALLBACK)_[A-Z0-9_]+)=', re.M),
    )
    SKIP = (".venv", "__pycache__", "/logs/", "/backups/", "/turns/", "node_modules")

    def _code_variables(self) -> set[str]:
        found: set[str] = set()
        for path in REPO.rglob("*"):
            if not path.is_file() or path.suffix not in (".py", ".sh", ".yaml", ".js"):
                continue
            if any(part in str(path) for part in self.SKIP):
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            for pattern in self.READ_SITES:
                found.update(pattern.findall(text))
        return found

    def test_manual_documents_every_variable_the_code_reads(self):
        documented = set(self.VARIABLE.findall(
            self.MANUAL.read_text(encoding="utf-8")
        ))
        # 표에서 접미사를 묶어 쓴 항목을 펼친다.
        for group, members in (
            ("ILONA_DRIVER_ROI_X_MIN/X_MAX/Y_MIN/Y_MAX",
             ("ILONA_DRIVER_ROI_X_MIN", "ILONA_DRIVER_ROI_X_MAX",
              "ILONA_DRIVER_ROI_Y_MIN", "ILONA_DRIVER_ROI_Y_MAX")),
            ("ILONA_LEVEL{1,2,3}_WAV",
             ("ILONA_LEVEL1_WAV", "ILONA_LEVEL2_WAV", "ILONA_LEVEL3_WAV")),
        ):
            if group in self.MANUAL.read_text(encoding="utf-8"):
                documented.update(members)

        missing = sorted(self._code_variables() - documented)

        self.assertEqual(
            missing,
            [],
            "포팅 매뉴얼(docs/34) 6절에 빠진 환경변수:\n  " + "\n  ".join(missing),
        )


if __name__ == "__main__":
    unittest.main()
