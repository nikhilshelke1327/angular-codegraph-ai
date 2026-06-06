import os
import re
from pathlib import Path
from neo4j import GraphDatabase
from dotenv import load_dotenv
from rich.console import Console
from rich.progress import track

load_dotenv()
console = Console()

class AngularParser:
    def __init__(self):
        self.driver = GraphDatabase.driver(
            os.getenv("NEO4J_URI"),
            auth=(os.getenv("NEO4J_USER"), os.getenv("NEO4J_PASSWORD"))
        )
        self.app_path = Path(os.getenv("ANGULAR_APP_PATH"))
        self.nodes = []
        self.relationships = []

    def clear_graph(self):
        with self.driver.session() as session:
            session.run("MATCH (n) DETACH DELETE n")
        console.print("[yellow]Cleared existing graph[/yellow]")

    def parse_all(self):
        self.clear_graph()
        ts_files = [
            f for f in self.app_path.rglob("*.ts")
            if "spec" not in f.name
            and "node_modules" not in str(f)
            and "dist" not in str(f)
        ]
        console.print(f"[cyan]Found {len(ts_files)} TypeScript files[/cyan]")

        for ts_file in track(ts_files, description="Parsing files..."):
            self.parse_file(ts_file)

        self.write_graph()
        console.print(f"[green]Done! {len(self.nodes)} nodes, {len(self.relationships)} relationships[/green]")

    def parse_file(self, path: Path):
        text = path.read_text(encoding="utf-8", errors="ignore")
        rel_path = str(path.relative_to(self.app_path))

        if "@Injectable" in text and "canActivate" in text:
            self._add_guard(path, text, rel_path)
        elif "@Injectable" in text:
            self._add_service(path, text, rel_path)
        elif "@Component" in text:
            self._add_component(path, text, rel_path)
        elif "@NgModule" in text:
            self._add_module(path, text, rel_path)
        elif "export interface" in text or "export type" in text:
            self._add_model(path, text, rel_path)
        elif "Routes" in text and "path:" in text:
            self._add_routes(path, text, rel_path)
        elif "Interceptor" in text or "intercept(" in text:
            self._add_interceptor(path, text, rel_path)

    # ── Node extractors ───────────────────────────────────────

    def _add_service(self, path, text, rel_path):
        name = self._class_name(text) or path.stem
        node = {"label": "Service", "name": name, "filePath": rel_path}
        self.nodes.append(node)
        self._extract_injections(rel_path, text, "Service")
        self._extract_http_calls(rel_path, text)
        self._extract_model_usage(rel_path, text)

    def _add_component(self, path, text, rel_path):
        name = self._class_name(text) or path.stem
        selector = re.search(r"selector:\s*['\"]([^'\"]+)['\"]", text)
        node = {
            "label": "Component",
            "name": name,
            "filePath": rel_path,
            "selector": selector.group(1) if selector else ""
        }
        self.nodes.append(node)
        self._extract_injections(rel_path, text, "Component")

    def _add_module(self, path, text, rel_path):
        name = self._class_name(text) or path.stem
        self.nodes.append({"label": "Module", "name": name, "filePath": rel_path})

    def _add_guard(self, path, text, rel_path):
        name = self._class_name(text) or path.stem
        self.nodes.append({"label": "Guard", "name": name, "filePath": rel_path})
        self._extract_injections(rel_path, text, "Guard")

    def _add_model(self, path, text, rel_path):
        interfaces = re.findall(r"export interface (\w+)", text)
        for iface in interfaces:
            self.nodes.append({"label": "Model", "name": iface, "filePath": rel_path})

    def _add_routes(self, path, text, rel_path):
        self.nodes.append({"label": "RouteConfig", "name": path.stem, "filePath": rel_path})
        paths = re.findall(r"path:\s*['\"]([^'\"]*)['\"]", text)
        for p in paths:
            if p:
                self.nodes.append({"label": "Route", "name": p, "filePath": rel_path})
        guards = re.findall(r"canActivate:\s*\[([^\]]+)\]", text)
        for guard_block in guards:
            for g in re.findall(r"\b(\w+Guard)\b", guard_block):
                self.relationships.append({
                    "from_path": rel_path,
                    "to_name": g,
                    "type": "PROTECTED_BY"
                })
        lazy = re.findall(r"import\('./([^']+)'\)", text)
        for l in lazy:
            self.relationships.append({
                "from_path": rel_path,
                "to_path": l,
                "type": "LAZY_LOADS"
            })

    def _add_interceptor(self, path, text, rel_path):
        name = self._class_name(text) or path.stem
        self.nodes.append({"label": "Interceptor", "name": name, "filePath": rel_path})
        self._extract_injections(rel_path, text, "Interceptor")

    # ── Relationship extractors ───────────────────────────────

    def _extract_injections(self, from_path, text, source_type):
        pattern = re.compile(
            r"private\s+\w+:\s*(\w+(?:Service|Guard|Interceptor|Repository))"
        )
        for match in pattern.finditer(text):
            self.relationships.append({
                "from_path": from_path,
                "to_name": match.group(1),
                "type": "INJECTS"
            })
        router = re.search(r"private\s+\w+:\s*Router\b", text)
        if router:
            self.relationships.append({
                "from_path": from_path,
                "to_name": "Router",
                "type": "INJECTS"
            })

    def _extract_http_calls(self, from_path, text):
        pattern = re.compile(
            r"this\.\w+\.(get|post|put|delete|patch)\(['\"]([^'\"]+)['\"]"
        )
        for match in pattern.finditer(text):
            endpoint = match.group(2)
            method = match.group(1).upper()
            self.nodes.append({
                "label": "API",
                "name": endpoint,
                "filePath": endpoint,
                "method": method
            })
            self.relationships.append({
                "from_path": from_path,
                "to_name": endpoint,
                "type": "CALLS_API"
            })

    def _extract_model_usage(self, from_path, text):
        imports = re.findall(r"import\s*\{([^}]+)\}\s*from\s*['\"]([^'\"]+model[^'\"]*)['\"]", text)
        for names, _ in imports:
            for name in names.split(","):
                name = name.strip()
                if name:
                    self.relationships.append({
                        "from_path": from_path,
                        "to_name": name,
                        "type": "USES_MODEL"
                    })

    # ── Graph writer ─────────────────────────────────────────

    def write_graph(self):
        with self.driver.session() as session:
            for node in track(self.nodes, description="Writing nodes..."):
                label = node.pop("label")
                file_path = node.get("filePath", "")
                session.run(
                    f"""
                    MERGE (n:{label} {{filePath: $filePath}})
                    SET n += $props, n.label = '{label}'
                    """,
                    filePath=file_path,
                    props=node
                )

            for rel in track(self.relationships, description="Writing relationships..."):
                if "to_name" in rel:
                    session.run("""
                        MATCH (a {filePath: $from_path})
                        MATCH (b) WHERE b.name = $to_name OR b.filePath CONTAINS $to_name
                        MERGE (a)-[r:""" + rel["type"] + """]->(b)
                    """, from_path=rel["from_path"], to_name=rel["to_name"])
                elif "to_path" in rel:
                    session.run("""
                        MATCH (a {filePath: $from_path})
                        MATCH (b) WHERE b.filePath CONTAINS $to_path
                        MERGE (a)-[r:""" + rel["type"] + """]->(b)
                    """, from_path=rel["from_path"], to_path=rel["to_path"])

    # ── Helpers ──────────────────────────────────────────────

    def _class_name(self, text):
        match = re.search(r"export class (\w+)", text)
        return match.group(1) if match else None

    def close(self):
        self.driver.close()


if __name__ == "__main__":
    parser = AngularParser()
    parser.parse_all()
    parser.close()
