"""Indexer orchestrator.

Runs the Phase 1 pipeline end-to-end:

  scan -> classify -> parse -> extract relationships -> validate -> emit JSON

Phase 2+ work (R, notebooks, SQL, config, lineage, summarization) hooks in
here as new parsers are registered. The orchestrator itself stays language-
agnostic.
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from codeintel.extractors.relationship_extractor import RelationshipExtractor
from codeintel.parsers.base import BaseParser, ParseOutcome
from codeintel.parsers.python_parser import PythonParser
from codeintel.scanner import (
    RepositoryScanner,
    ScanResult,
    build_repository_structure,
    classify,
)
from codeintel.schema import (
    CodeIntelligence,
    FileRecord,
    FileType,
    IndexMetadata,
    Language,
    ParsingError,
    ProjectMetadata,
    SummariesBlock,
)
from codeintel.utils.ids import file_id
from codeintel.utils.ignore import IgnoreMatcher
from codeintel.utils.logging import get_logger

log = get_logger(__name__)

# FileType -> Language mapping for ProjectMetadata.primary_languages.
_FILE_TYPE_TO_LANG: dict[FileType, Language] = {
    FileType.PYTHON: Language.PYTHON,
    FileType.TEST_PYTHON: Language.PYTHON,
    FileType.R: Language.R,
    FileType.TEST_R: Language.R,
    FileType.JUPYTER: Language.JUPYTER,
    FileType.R_MARKDOWN: Language.RMARKDOWN,
    FileType.SQL: Language.SQL,
    FileType.YAML: Language.YAML,
    FileType.JSON: Language.JSON,
    FileType.TOML: Language.TOML,
    FileType.INI: Language.INI,
    FileType.ENV: Language.ENV,
    FileType.MARKDOWN: Language.MARKDOWN,
    FileType.OTHER: Language.UNKNOWN,
}


class Indexer:
    """End-to-end pipeline runner."""

    def __init__(self, config: dict[str, Any]) -> None:
        self._config = config

    # ------------------------------------------------------------- public
    def run(self, root: Path, project_name: str | None = None) -> CodeIntelligence:
        started = datetime.utcnow()
        log.info("[bold]Indexing[/bold] %s", root)

        ignore = IgnoreMatcher.from_config_and_root(
            self._config["scanner"]["ignore_patterns"], root
        )
        scanner = RepositoryScanner(ignore, self._config["scanner"]["max_file_bytes"])

        # 1. Scan + classify.
        scans, files = self._scan_and_classify(scanner, root)
        log.info("Scanned %d files.", len(files))

        # 2. Parse each file with the right parser.
        parsers = self._build_parsers()
        components = []
        relationships = []
        sql_artifacts = []
        config_artifacts = []
        notebook_cells = []
        tests = []
        file_imports_by_path: dict[str, list[str]] = {}
        parsing_errors: list[ParsingError] = []
        files_parsed = 0

        for scan, frec in zip(scans, files, strict=True):
            parser = parsers.get(frec.file_type)
            if parser is None:
                continue
            try:
                outcome = parser.parse(scan.absolute_path, scan.relative_path)
            except Exception as exc:  # parser must not raise — defensive guard
                log.exception("Parser %s crashed on %s", parser.name, scan.relative_path)
                parsing_errors.append(
                    ParsingError(
                        file_path=scan.relative_path,
                        error=f"{type(exc).__name__}: {exc}",
                        parser=parser.name,
                    )
                )
                frec.parse_error = str(exc)
                continue
            self._apply_outcome(frec, outcome, scan.relative_path)
            components.extend(outcome.components)
            relationships.extend(outcome.relationships)
            sql_artifacts.extend(outcome.sql_artifacts)
            config_artifacts.extend(outcome.config_artifacts)
            notebook_cells.extend(outcome.notebook_cells)
            tests.extend(outcome.tests)
            if outcome.file_imports:
                file_imports_by_path[scan.relative_path] = outcome.file_imports
            if outcome.parse_error:
                parsing_errors.append(
                    ParsingError(
                        file_path=scan.relative_path,
                        error=outcome.parse_error,
                        parser=parser.name,
                    )
                )
            else:
                files_parsed += 1

        # 3. Cross-file relationship resolution.
        rel_extractor = RelationshipExtractor(
            mode=self._config["extraction"]["call_resolution_mode"]
        )
        relationships = rel_extractor.extract(
            components, files, relationships, file_imports_by_path
        )
        log.info(
            "Extracted %d components and %d relationships.", len(components), len(relationships)
        )

        # 4. Build the repo structure tree.
        repo_structure = build_repository_structure(
            root,
            [(f.relative_path, f.file_type, f.size_bytes, f.file_id) for f in files],
        )

        # 5. Project metadata — primary languages = top 3 by file count.
        primary_langs = self._top_languages(files)

        # 5b. Detect entry points (Phase 2).
        from codeintel.extractors.entry_point_detector import EntryPointDetector
        entry_points = EntryPointDetector().detect(files, components, scan_root=root)
        log.info("Detected %d entry points.", len(entry_points))

        # 5c. Embedded SQL extraction (Phase 3) — scan Python and R sources
        # for SQL strings passed to executor calls.
        from codeintel.extractors.embedded_sql_extractor import EmbeddedSQLExtractor
        embedded_sql = EmbeddedSQLExtractor(
            dialect=self._config["parsers"].get("sql", {}).get("dialect", "auto"),
        )
        # Build line -> component_id map per file so we can attribute SQL.
        comp_by_file: dict[str, dict[int, str]] = {}
        for c in components:
            comp_by_file.setdefault(c.file_path, {})[c.line_start] = c.component_id

        for frec in files:
            if not frec.parsed:
                continue
            full_path = root / frec.relative_path
            line_map = comp_by_file.get(frec.relative_path, {})
            if frec.file_type.value in {"python", "test_python"}:
                sqls, sql_rels = embedded_sql.extract_from_python(
                    full_path, frec.relative_path, line_map
                )
                sql_artifacts.extend(sqls)
                relationships.extend(sql_rels)
            elif frec.file_type.value in {"r", "test_r"}:
                sqls, sql_rels = embedded_sql.extract_from_r(
                    full_path, frec.relative_path, line_map
                )
                sql_artifacts.extend(sqls)
                relationships.extend(sql_rels)
        log.info("Total SQL artifacts: %d.", len(sql_artifacts))

        # 5d. Data lineage (Phase 3) — infer source -> transform -> target edges.
        from codeintel.extractors.lineage_builder import LineageBuilder
        data_lineage = LineageBuilder(scan_root=root).build(components, sql_artifacts)
        log.info("Inferred %d data lineage edges.", len(data_lineage))

        # 5e. Test linking (Phase 3) — connect tests to production components.
        from codeintel.extractors.test_linker import TestLinker
        tests, test_rels = TestLinker().link(components, files)
        relationships.extend(test_rels)
        log.info("Linked %d tests with %d relationships.", len(tests), len(test_rels))

        # 6. Stitch the final document.
        intel = CodeIntelligence(
            project_metadata=ProjectMetadata(
                project_name=project_name or root.name,
                root_path=str(root),
                primary_languages=primary_langs,
                indexed_at=started,
            ),
            repository_structure=repo_structure,
            entry_points=entry_points,
            files=files,
            components=components,
            relationships=relationships,
            data_lineage=data_lineage,
            sql_artifacts=sql_artifacts,
            configuration_artifacts=config_artifacts,
            runtime_artifacts=notebook_cells,
            tests=tests,
            summaries=SummariesBlock(),
            index_metadata=IndexMetadata(
                started_at=started,
                finished_at=datetime.utcnow(),
                files_scanned=len(files),
                files_parsed=files_parsed,
                files_skipped=len(files) - files_parsed,
                components_extracted=len(components),
                relationships_extracted=len(relationships),
                parsing_errors=parsing_errors,
                config_used={
                    "extraction": self._config["extraction"],
                    "storage": self._config["storage"],
                    "parsers": self._config["parsers"],
                },
            ),
        )

        # 7. Summarization (Phase 4) — enriches the JSON in place.
        self._run_summarization(intel)

        intel.index_metadata.finished_at = datetime.utcnow()
        return intel

    def _run_summarization(self, intel: CodeIntelligence) -> None:
        """Add LLM-generated (or rule-based) summaries to the intel document.

        Always runs; uses NoOpProvider when llm.enabled is false, which produces
        rule-based summaries without hitting any external API.
        """
        from codeintel.summarizer import (
            get_provider,
            summarize_component,
            summarize_file,
            summarize_project,
        )

        try:
            provider = get_provider(self._config)
        except (ValueError, ImportError) as exc:
            log.warning("Summarization disabled — could not init provider: %s", exc)
            return

        llm_cfg = self._config["llm"]
        temp = llm_cfg.get("temperature", 0.1)
        max_tokens = llm_cfg.get("max_output_tokens", 800)

        # Component-level summaries (one sentence each).
        log.info("Generating summaries for %d components...", len(intel.components))
        component_summaries: dict[str, str] = {}
        for comp in intel.components:
            try:
                summary = summarize_component(
                    comp, provider, temperature=temp, max_tokens=min(max_tokens, 150)
                )
                comp.summary = summary
                component_summaries[comp.component_id] = summary
            except Exception as exc:  # never let summarization crash the pipeline
                log.warning("Component summary failed for %s: %s", comp.component_id, exc)

        # File-level summaries (2-3 sentences each, parsed files only).
        log.info("Generating summaries for parsed files...")
        file_summaries: dict[str, str] = {}
        for frec in intel.files:
            if not frec.parsed:
                continue
            try:
                summary = summarize_file(
                    frec, intel.components, provider,
                    temperature=temp, max_tokens=min(max_tokens, 200),
                )
                frec.summary = summary
                file_summaries[frec.file_id] = summary
            except Exception as exc:
                log.warning("File summary failed for %s: %s", frec.relative_path, exc)

        # Project-level summary (3-5 sentences).
        log.info("Generating project summary...")
        try:
            project_summary = summarize_project(
                intel, provider, temperature=temp, max_tokens=max_tokens
            )
        except Exception as exc:
            log.warning("Project summary failed: %s", exc)
            from codeintel.schema import ProjectSummary
            project_summary = ProjectSummary()

        # Stitch summaries into the intel object.
        intel.summaries.project = project_summary
        intel.summaries.file_summaries = file_summaries
        intel.summaries.component_summaries = component_summaries
        log.info(
            "Summarization done: %d components, %d files, project summary written.",
            len(component_summaries), len(file_summaries),
        )

    # ----------------------------------------------------------- internals
    def _scan_and_classify(
        self, scanner: RepositoryScanner, root: Path
    ) -> tuple[list[ScanResult], list[FileRecord]]:
        scans: list[ScanResult] = []
        files: list[FileRecord] = []
        for scan in scanner.scan(root):
            ftype = classify(scan)
            fid = file_id(scan.relative_path)
            scans.append(scan)
            files.append(
                FileRecord(
                    file_id=fid,
                    relative_path=scan.relative_path,
                    file_name=scan.file_name,
                    extension=scan.extension,
                    file_type=ftype,
                    size_bytes=scan.size_bytes,
                    last_modified=scan.last_modified,
                )
            )
        return scans, files

    def _build_parsers(self) -> dict[FileType, BaseParser]:
        py_cfg = self._config["parsers"]["python"]
        r_cfg = self._config["parsers"].get("r", {})
        nb_cfg = self._config["parsers"].get("notebook", {})
        sql_cfg = self._config["parsers"].get("sql", {})
        config_cfg = self._config["parsers"].get("config", {})
        storage = self._config["storage"]

        py_parser = PythonParser(
            max_snippet_lines=storage["max_snippet_lines"],
            capture_module_constants=py_cfg["capture_module_constants"],
            max_nesting_depth=py_cfg["max_nesting_depth"],
            use_treesitter_fallback=py_cfg["use_treesitter_fallback"],
        )

        from codeintel.parsers.config_parser import ConfigParser as ConfigP
        from codeintel.parsers.notebook_parser import JupyterParser
        from codeintel.parsers.r_parser import RParser
        from codeintel.parsers.rmd_parser import RMarkdownParser
        from codeintel.parsers.sql_parser import SQLParser

        r_parser = RParser(
            max_snippet_lines=storage["max_snippet_lines"],
            extract_pipe_chains=r_cfg.get("extract_pipe_chains", True),
        )
        jupyter_parser = JupyterParser(
            python_parser=py_parser,
            include_outputs=nb_cfg.get("include_outputs", False),
            max_snippet_lines=storage["max_snippet_lines"],
        )
        rmd_parser = RMarkdownParser(
            python_parser=py_parser,
            max_snippet_lines=storage["max_snippet_lines"],
        )
        sql_parser = SQLParser(dialect=sql_cfg.get("dialect", "auto"))
        config_parser = ConfigP(
            sensitive_key_patterns=config_cfg.get("sensitive_key_patterns", []),
        )

        return {
            FileType.PYTHON: py_parser,
            FileType.TEST_PYTHON: py_parser,
            FileType.R: r_parser,
            FileType.TEST_R: r_parser,
            FileType.JUPYTER: jupyter_parser,
            FileType.R_MARKDOWN: rmd_parser,
            FileType.SQL: sql_parser,
            FileType.YAML: config_parser,
            FileType.JSON: config_parser,
            FileType.TOML: config_parser,
            FileType.INI: config_parser,
            FileType.ENV: config_parser,
        }

    @staticmethod
    def _apply_outcome(record: FileRecord, outcome: ParseOutcome, rel_path: str) -> None:
        record.parsed = outcome.parse_error is None
        record.parse_error = outcome.parse_error
        record.line_count = outcome.line_count
        record.imports = outcome.file_imports
        record.component_ids = [c.component_id for c in outcome.components]

    @staticmethod
    def _top_languages(files: list[FileRecord]) -> list[Language]:
        counts: dict[Language, int] = {}
        for f in files:
            lang = _FILE_TYPE_TO_LANG.get(f.file_type, Language.UNKNOWN)
            if lang == Language.UNKNOWN:
                continue
            counts[lang] = counts.get(lang, 0) + 1
        return [lang for lang, _ in sorted(counts.items(), key=lambda kv: -kv[1])][:3]
