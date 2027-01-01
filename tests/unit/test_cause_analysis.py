"""Tests of the root-cause analysis tool (ki_scan_ursache) and of the module list after removing old layers (#3).

No regression test runs this tool. Usage (from the repository root): python -B -m unittest discover -s tests/unit
"""

from __future__ import annotations

import ast
import contextlib
import importlib
import io
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / 'tools'))
import assemble_package  # noqa: E402 - found through the path added above


class CauseAnalysis(unittest.TestCase):

    @classmethod
    def setUpClass(cls) -> None:
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.package = Path(folder.name) / 'package'
        assemble_package.assemble(cls.package)
        sys.path.insert(0, str(cls.package))
        cls.addClassCleanup(sys.path.remove, str(cls.package))
        cls.addClassCleanup(cls.forget_package)
        cls.tool = importlib.import_module('ki_scan_ursache')

    @classmethod
    def forget_package(cls) -> None:
        """Later tests must not use modules from the folder that is deleted now."""
        for name, module in list(sys.modules.items()):
            if Path(getattr(module, '__file__', None) or '/').is_relative_to(cls.package):
                del sys.modules[name]

    def run_main(self, *arguments: str) -> tuple[list[tuple], str]:
        """Calls of the analysis and the console output of one start; Ollama and documents are not touched."""
        calls: list[tuple] = []
        output = io.StringIO()
        with (contextlib.redirect_stdout(output), patch.object(sys, 'argv', ['tool', *arguments]),
              patch.object(self.tool, 'analyse', lambda _root, folder: calls.append(('without AI', folder))),
              patch.object(self.tool, 'run_with_ollama', lambda folder: calls.append(('with AI', folder)) or 0)):
            self.assertEqual(self.tool.main(), 0)
        return calls, output.getvalue()

    def test_selftest(self) -> None:
        # The tool looks for its category file next to itself, which is only true in the flat package.
        with contextlib.redirect_stdout(io.StringIO()) as output, patch.object(self.tool, 'HERE', self.package):
            self.tool.selftest()
        self.assertIn('Selbsttest OK', output.getvalue())

    def test_start_files_of_earlier_builds_still_work(self) -> None:
        calls, output = self.run_main('eval', '--mit-v473')
        self.assertEqual(calls, [('with AI', Path('eval'))])
        self.assertIn('--mit-v473 hat keine Wirkung', output)

    def test_start_without_the_old_switch(self) -> None:
        self.assertEqual(self.run_main('eval'), ([('with AI', Path('eval'))], ''))
        self.assertEqual(self.run_main('--ohne-ki', 'eval'), ([('without AI', Path('eval'))], ''))

    def test_new_start_files_do_not_use_the_old_switch(self) -> None:
        self.assertNotIn('--mit-v473', (self.package / 'Install_KI_Scan.py').read_text(encoding='utf-8'))


class ModuleList(unittest.TestCase):

    def test_every_imported_product_module_is_shipped(self) -> None:
        files = assemble_package.package_files()
        for name, path in files.items():
            if path.suffix != '.py':
                continue
            imported = set()
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8-sig'))):
                if isinstance(node, ast.Import):
                    imported |= {alias.name for alias in node.names}
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module)
            product = {m for m in imported if m.startswith(('ki_scan_', 'archive_routing', 'analysis_'))}
            missing = {m for m in product if f'{m}.py' not in files}
            self.assertEqual(missing, set(), name)

    def test_installer_lists_existing_files(self) -> None:
        files = assemble_package.package_files()
        text = files['Install_KI_Scan.py'].read_text(encoding='utf-8-sig')
        for block in re.findall(r'^(?:NEW|BASE)_FILES = \[(.*?)\]', text, re.MULTILINE | re.DOTALL):
            for name in re.findall(r"'([^']+)'", block):
                self.assertIn(name, files)


if __name__ == '__main__':
    unittest.main()
