"""Structure-aware code and documentation chunker using Python AST and Tree-sitter."""

from __future__ import annotations

import ast
import hashlib
import re
from dataclasses import dataclass
from typing import Any

import tree_sitter
import tree_sitter_javascript
import tree_sitter_python
import tree_sitter_typescript

_TS_LANG = tree_sitter.Language(tree_sitter_typescript.language_typescript())
_TSX_LANG = tree_sitter.Language(tree_sitter_typescript.language_tsx())
_JS_LANG = tree_sitter.Language(tree_sitter_javascript.language())
_PY_LANG = tree_sitter.Language(tree_sitter_python.language())


@dataclass(slots=True)
class CodeChunk:
    """Structure-aware unit of source code or documentation with Qdrant metadata."""

    chunk_id: str
    path: str
    language: str
    symbol: str
    kind: str
    line_start: int
    line_end: int
    content: str
    content_hash: str

    def to_payload(
        self,
        *,
        project_id: str,
        repository_id: str,
        revision_id: str,
        embedding_model: str,
    ) -> dict[str, Any]:
        return {
            "project_id": project_id,
            "repository_id": repository_id,
            "revision_id": revision_id,
            "path": self.path,
            "language": self.language,
            "symbol": self.symbol,
            "kind": self.kind,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "content_hash": f"sha256:{self.content_hash}",
            "embedding_model": embedding_model,
            "content": self.content,
        }


@dataclass(slots=True)
class SymbolLocation:
    """Symbol metadata used by both Code RAG and the `find_symbol` agent tool."""

    name: str
    qualified_name: str
    kind: str
    path: str
    line_start: int
    line_end: int
    signature: str


def _sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()


def _make_chunk_id(project_id: str, revision_id: str, path: str, line_start: int, line_end: int, symbol: str) -> str:
    # Deterministic UUID-compatible 32-hex formatted as UUID for Qdrant point IDs
    digest = hashlib.sha256(
        f"{project_id}:{revision_id}:{path}:{line_start}:{line_end}:{symbol}".encode()
    ).hexdigest()[:32]
    return f"{digest[:8]}-{digest[8:12]}-{digest[12:16]}-{digest[16:20]}-{digest[20:32]}"


class CodeChunker:
    """Parses Python, TypeScript/JavaScript, Markdown, and generic text into semantic chunks."""

    def __init__(self, *, max_chunk_chars: int = 2400, overlap_lines: int = 5) -> None:
        self.max_chunk_chars = max_chunk_chars
        self.overlap_lines = overlap_lines

    def chunk_file(
        self,
        *,
        project_id: str,
        revision_id: str,
        path: str,
        language: str,
        source: str,
    ) -> list[CodeChunk]:
        if not source.strip():
            return []

        if language == "python":
            chunks = self._chunk_python(project_id, revision_id, path, source)
            if chunks:
                return chunks
        elif language in {"typescript", "tsx", "javascript"}:
            chunks = self._chunk_ts_js(project_id, revision_id, path, language, source)
            if chunks:
                return chunks
        elif language == "markdown":
            chunks = self._chunk_markdown(project_id, revision_id, path, source)
            if chunks:
                return chunks

        return self._chunk_line_windows(
            project_id=project_id,
            revision_id=revision_id,
            path=path,
            language=language,
            source=source,
            symbol_prefix=path,
            kind="block",
        )

    def extract_symbols(self, *, path: str, language: str, source: str) -> list[SymbolLocation]:
        """Extract class/function/method/interface symbols from source files."""
        lines = source.splitlines()
        if language == "python":
            try:
                tree = ast.parse(source)
                symbols: list[SymbolLocation] = []
                for node in tree.body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        start = node.decorator_list[0].lineno if node.decorator_list else node.lineno
                        end = node.end_lineno or node.lineno
                        sig = lines[node.lineno - 1].strip() if node.lineno <= len(lines) else node.name
                        symbols.append(
                            SymbolLocation(
                                name=node.name,
                                qualified_name=node.name,
                                kind="function",
                                path=path,
                                line_start=start,
                                line_end=end,
                                signature=sig,
                            )
                        )
                    elif isinstance(node, ast.ClassDef):
                        start = node.decorator_list[0].lineno if node.decorator_list else node.lineno
                        end = node.end_lineno or node.lineno
                        sig = lines[node.lineno - 1].strip() if node.lineno <= len(lines) else node.name
                        symbols.append(
                            SymbolLocation(
                                name=node.name,
                                qualified_name=node.name,
                                kind="class",
                                path=path,
                                line_start=start,
                                line_end=end,
                                signature=sig,
                            )
                        )
                        for child in node.body:
                            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                                m_start = (
                                    child.decorator_list[0].lineno
                                    if child.decorator_list
                                    else child.lineno
                                )
                                m_end = child.end_lineno or child.lineno
                                m_sig = (
                                    lines[child.lineno - 1].strip()
                                    if child.lineno <= len(lines)
                                    else child.name
                                )
                                symbols.append(
                                    SymbolLocation(
                                        name=child.name,
                                        qualified_name=f"{node.name}.{child.name}",
                                        kind="method",
                                        path=path,
                                        line_start=m_start,
                                        line_end=m_end,
                                        signature=m_sig,
                                    )
                                )
                return symbols
            except SyntaxError:
                return []

        if language in {"typescript", "tsx", "javascript"}:
            return self._extract_ts_symbols(path, language, source)

        return []

    def _chunk_python(
        self, project_id: str, revision_id: str, path: str, source: str
    ) -> list[CodeChunk]:
        try:
            tree = ast.parse(source)
        except SyntaxError:
            return []

        lines = source.splitlines()
        import_lines: list[str] = []
        for node in tree.body:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                start = node.lineno - 1
                end = node.end_lineno or node.lineno
                import_lines.extend(lines[start:end])
        import_header = "\n".join(import_lines[:20]).strip()

        chunks: list[CodeChunk] = []
        covered_lines: set[int] = set()

        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                start = node.decorator_list[0].lineno if node.decorator_list else node.lineno
                end = node.end_lineno or node.lineno
                covered_lines.update(range(start, end + 1))
                chunks.extend(
                    self._build_symbol_chunks(
                        project_id=project_id,
                        revision_id=revision_id,
                        path=path,
                        language="python",
                        lines=lines,
                        line_start=start,
                        line_end=end,
                        symbol=node.name,
                        kind="function",
                        context_header=import_header,
                    )
                )
            elif isinstance(node, ast.ClassDef):
                c_start = node.decorator_list[0].lineno if node.decorator_list else node.lineno
                c_end = node.end_lineno or node.lineno
                covered_lines.update(range(c_start, c_end + 1))
                raw_class = "\n".join(lines[c_start - 1 : c_end])
                if len(raw_class) <= self.max_chunk_chars:
                    chunks.extend(
                        self._build_symbol_chunks(
                            project_id=project_id,
                            revision_id=revision_id,
                            path=path,
                            language="python",
                            lines=lines,
                            line_start=c_start,
                            line_end=c_end,
                            symbol=node.name,
                            kind="class",
                            context_header=import_header,
                        )
                    )
                else:
                    # Emit class header + individual methods
                    methods = [
                        n for n in node.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    ]
                    first_method_line = (
                        (methods[0].decorator_list[0].lineno if methods[0].decorator_list else methods[0].lineno)
                        if methods
                        else c_end + 1
                    )
                    if first_method_line > c_start:
                        chunks.extend(
                            self._build_symbol_chunks(
                                project_id=project_id,
                                revision_id=revision_id,
                                path=path,
                                language="python",
                                lines=lines,
                                line_start=c_start,
                                line_end=first_method_line - 1,
                                symbol=node.name,
                                kind="class_header",
                                context_header=import_header,
                            )
                        )
                    for method in methods:
                        m_start = (
                            method.decorator_list[0].lineno
                            if method.decorator_list
                            else method.lineno
                        )
                        m_end = method.end_lineno or method.lineno
                        class_sig = lines[node.lineno - 1].strip()
                        header = f"{import_header}\n{class_sig}".strip()
                        chunks.extend(
                            self._build_symbol_chunks(
                                project_id=project_id,
                                revision_id=revision_id,
                                path=path,
                                language="python",
                                lines=lines,
                                line_start=m_start,
                                line_end=m_end,
                                symbol=f"{node.name}.{method.name}",
                                kind="method",
                                context_header=header,
                            )
                        )

        # Capture module-level constants/models/routes not inside functions or classes
        uncovered = [
            idx for idx in range(1, len(lines) + 1) if idx not in covered_lines and lines[idx - 1].strip()
        ]
        if uncovered and not chunks:
            return self._chunk_line_windows(
                project_id=project_id,
                revision_id=revision_id,
                path=path,
                language="python",
                source=source,
                symbol_prefix="<module>",
                kind="module",
            )
        elif uncovered:
            top_text = "\n".join(lines[i - 1] for i in uncovered)
            if len(top_text.strip()) > 20:
                chunks.append(
                    CodeChunk(
                        chunk_id=_make_chunk_id(
                            project_id, revision_id, path, uncovered[0], uncovered[-1], "<module>"
                        ),
                        path=path,
                        language="python",
                        symbol="<module>",
                        kind="module",
                        line_start=uncovered[0],
                        line_end=uncovered[-1],
                        content=top_text[: self.max_chunk_chars],
                        content_hash=_sha256_hex(top_text[: self.max_chunk_chars]),
                    )
                )
        return chunks

    def _extract_ts_symbols(self, path: str, language: str, source: str) -> list[SymbolLocation]:
        ts_lang = _TSX_LANG if language == "tsx" else (_TS_LANG if language == "typescript" else _JS_LANG)
        parser = tree_sitter.Parser(ts_lang)
        source_bytes = source.encode("utf-8")
        tree = parser.parse(source_bytes)
        lines = source.splitlines()
        symbols: list[SymbolLocation] = []

        target_types = {
            "function_declaration": "function",
            "class_declaration": "class",
            "interface_declaration": "interface",
            "type_alias_declaration": "type",
            "lexical_declaration": "variable",
        }

        def _visit(node: tree_sitter.Node) -> None:
            actual = node
            if node.type == "export_statement":
                for child in node.children:
                    if child.type in target_types:
                        actual = child
                        break
            if actual.type in target_types:
                name_node = actual.child_by_field_name("name")
                if name_node is None and actual.type == "lexical_declaration":
                    for sub in actual.children:
                        if sub.type == "variable_declarator":
                            name_node = sub.child_by_field_name("name")
                            break
                if name_node is not None:
                    sym_name = source_bytes[name_node.start_byte : name_node.end_byte].decode(
                        "utf-8", errors="ignore"
                    )
                    l_start = node.start_point[0] + 1
                    l_end = node.end_point[0] + 1
                    sig = lines[l_start - 1].strip() if l_start <= len(lines) else sym_name
                    symbols.append(
                        SymbolLocation(
                            name=sym_name,
                            qualified_name=sym_name,
                            kind=target_types[actual.type],
                            path=path,
                            line_start=l_start,
                            line_end=l_end,
                            signature=sig,
                        )
                    )

        for top_child in tree.root_node.children:
            _visit(top_child)
        return symbols

    def _chunk_ts_js(
        self, project_id: str, revision_id: str, path: str, language: str, source: str
    ) -> list[CodeChunk]:
        symbols = self._extract_ts_symbols(path, language, source)
        if not symbols:
            return []
        lines = source.splitlines()
        import_header = "\n".join(
            line for line in lines[:25] if line.strip().startswith("import ")
        ).strip()
        chunks: list[CodeChunk] = []
        for sym in symbols:
            chunks.extend(
                self._build_symbol_chunks(
                    project_id=project_id,
                    revision_id=revision_id,
                    path=path,
                    language=language,
                    lines=lines,
                    line_start=sym.line_start,
                    line_end=sym.line_end,
                    symbol=sym.qualified_name,
                    kind=sym.kind,
                    context_header=import_header,
                )
            )
        return chunks

    def _chunk_markdown(
        self, project_id: str, revision_id: str, path: str, source: str
    ) -> list[CodeChunk]:
        lines = source.splitlines()
        sections: list[tuple[str, int, int]] = []
        current_title = "Document Overview"
        current_start = 1
        heading_re = re.compile(r"^(#{1,3})\s+(.+)$")

        for idx, line in enumerate(lines, start=1):
            match = heading_re.match(line.strip())
            if match and idx > current_start:
                sections.append((current_title, current_start, idx - 1))
                current_title = match.group(2).strip()
                current_start = idx
            elif match and idx == 1:
                current_title = match.group(2).strip()

        sections.append((current_title, current_start, len(lines)))
        chunks: list[CodeChunk] = []
        for title, start, end in sections:
            body = "\n".join(lines[start - 1 : end]).strip()
            if not body:
                continue
            chunks.extend(
                self._build_symbol_chunks(
                    project_id=project_id,
                    revision_id=revision_id,
                    path=path,
                    language="markdown",
                    lines=lines,
                    line_start=start,
                    line_end=end,
                    symbol=title[:120],
                    kind="doc_section",
                    context_header=f"# File: {path}",
                )
            )
        return chunks

    def _build_symbol_chunks(
        self,
        *,
        project_id: str,
        revision_id: str,
        path: str,
        language: str,
        lines: list[str],
        line_start: int,
        line_end: int,
        symbol: str,
        kind: str,
        context_header: str = "",
    ) -> list[CodeChunk]:
        snippet = "\n".join(lines[line_start - 1 : line_end])
        full_content = (
            f"# Context ({path}):\n{context_header}\n\n{snippet}".strip()
            if context_header and context_header not in snippet
            else snippet
        )
        if len(full_content) <= self.max_chunk_chars:
            return [
                CodeChunk(
                    chunk_id=_make_chunk_id(project_id, revision_id, path, line_start, line_end, symbol),
                    path=path,
                    language=language,
                    symbol=symbol,
                    kind=kind,
                    line_start=line_start,
                    line_end=line_end,
                    content=full_content,
                    content_hash=_sha256_hex(full_content),
                )
            ]

        # Split oversized symbol along line windows while preserving symbol identity
        sub_chunks: list[CodeChunk] = []
        window_lines = max(20, self.max_chunk_chars // 70)
        step = max(10, window_lines - self.overlap_lines)
        part = 1
        cur = line_start
        while cur <= line_end:
            sub_end = min(line_end, cur + window_lines - 1)
            sub_snippet = "\n".join(lines[cur - 1 : sub_end])
            sub_symbol = f"{symbol}#part{part}"
            sub_chunks.append(
                CodeChunk(
                    chunk_id=_make_chunk_id(project_id, revision_id, path, cur, sub_end, sub_symbol),
                    path=path,
                    language=language,
                    symbol=sub_symbol,
                    kind=kind,
                    line_start=cur,
                    line_end=sub_end,
                    content=sub_snippet,
                    content_hash=_sha256_hex(sub_snippet),
                )
            )
            if sub_end >= line_end:
                break
            cur += step
            part += 1
        return sub_chunks

    def _chunk_line_windows(
        self,
        *,
        project_id: str,
        revision_id: str,
        path: str,
        language: str,
        source: str,
        symbol_prefix: str,
        kind: str,
    ) -> list[CodeChunk]:
        lines = source.splitlines()
        return self._build_symbol_chunks(
            project_id=project_id,
            revision_id=revision_id,
            path=path,
            language=language,
            lines=lines,
            line_start=1,
            line_end=len(lines),
            symbol=symbol_prefix,
            kind=kind,
        )
