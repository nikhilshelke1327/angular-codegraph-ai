import os
import json
from neo4j import GraphDatabase
from dotenv import load_dotenv
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.syntax import Syntax
import ollama

load_dotenv()
console = Console()

QUERIES = {
    "impact_analysis": {
        "description": "What breaks if a node changes",
        "cypher": """
            MATCH (target)
            WHERE target.name = $name
            MATCH (target)<-[r*1..5]-(dependent)
            RETURN DISTINCT
                dependent.name AS name,
                labels(dependent)[0] AS type,
                dependent.filePath AS path
            ORDER BY type
        """
    },
    "all_relationships": {
        "description": "Show all relationships in the graph",
        "cypher": """
            MATCH (a)-[r]->(b)
            RETURN a.name AS from, type(r) AS relationship, b.name AS to
            ORDER BY relationship
        """
    },
    "unused_services": {
        "description": "Services nobody injects",
        "cypher": """
            MATCH (s:Service)
            WHERE NOT (s)<-[:INJECTS]-()
            RETURN s.name AS name, s.filePath AS path
        """
    },
    "api_calls": {
        "description": "All API endpoints being called",
        "cypher": """
            MATCH (caller)-[:CALLS_API]->(api:API)
            RETURN caller.name AS caller, api.name AS endpoint, api.method AS method
            ORDER BY caller
        """
    },
    "service_dependencies": {
        "description": "Full dependency chain for a service",
        "cypher": """
            MATCH (s)
            WHERE s.name = $name
            MATCH path = (s)-[:INJECTS*1..5]->(dep)
            RETURN DISTINCT
                dep.name AS dependency,
                labels(dep)[0] AS type,
                dep.filePath AS path
        """
    },
    "auth_flow": {
        "description": "Trace the complete auth dependency chain",
        "cypher": """
            MATCH (g:Guard)-[:INJECTS]->(s:Service)
            MATCH (s)-[:INJECTS]->(dep)
            RETURN
                g.name AS guard,
                s.name AS service,
                dep.name AS depends_on,
                labels(dep)[0] AS dep_type
            ORDER BY guard, service
        """
    },
    "module_overview": {
        "description": "What each module lazy-loads",
        "cypher": """
            MATCH (r:RouteConfig)-[:LAZY_LOADS]->(m:Module)
            RETURN r.name AS route_config, collect(m.name) AS modules
        """
    },
    "interceptor_chain": {
        "description": "What interceptors inject",
        "cypher": """
            MATCH (i:Interceptor)-[:INJECTS]->(dep)
            RETURN i.name AS interceptor, dep.name AS injects, labels(dep)[0] AS type
        """
    },
    "model_usage": {
        "description": "Which services use which models",
        "cypher": """
            MATCH (s)-[:USES_MODEL]->(m:Model)
            RETURN s.name AS service, m.name AS model, labels(s)[0] AS service_type
            ORDER BY service
        """
    },
    "full_graph": {
        "description": "All nodes and their types",
        "cypher": """
            MATCH (n)
            RETURN n.name AS name, labels(n)[0] AS type, n.filePath AS path
            ORDER BY type, name
        """
    }
}

PLANNER_PROMPT = """You are an expert Angular architecture analyst with deep Neo4j knowledge.

You have a knowledge graph of an Angular application with these node types:
- Component, Service, Module, Guard, Model, Route, RouteConfig, Interceptor, API

And these relationship types:
- INJECTS, LAZY_LOADS, PROTECTED_BY, CALLS_API, USES_MODEL

Available named queries (prefer these when they fit):
{query_list}

Given a user question, respond with ONLY a JSON object like this:
{{
  "query_key": "name of query from the list above, or null if using custom",
  "params": {{"name": "NodeName"}},
  "custom_cypher": "only if no named query fits",
  "reasoning": "one sentence explaining your choice"
}}

Rules:
- Use query_key when a named query fits. Only use custom_cypher as fallback.
- For impact/dependency questions, always use impact_analysis.
- params is only needed for queries that use $name.
- Respond with ONLY valid JSON. No markdown, no extra text, no code fences."""

EXPLAINER_PROMPT = """You are a senior Angular architect explaining code analysis results.

Given graph query results, write a clear explanation in markdown:
1. A direct answer to the question (1-2 sentences)
2. What the results mean for the codebase (bullet points with specific names)
3. One concrete recommendation

Be specific — use actual names from the results. Keep it concise."""


class AngularCodeAgent:
    def __init__(self, model: str = "llama3.2"):
        self.driver = GraphDatabase.driver(
            os.getenv("NEO4J_URI"),
            auth=(os.getenv("NEO4J_USER"), os.getenv("NEO4J_PASSWORD"))
        )
        self.model = model
        console.print(f"[dim]Using local model: {model}[/dim]")

    def _chat(self, system: str, user: str) -> str:
        response = ollama.chat(
            model=self.model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": user}
            ]
        )
        return response["message"]["content"].strip()

    def _plan_query(self, question: str) -> dict:
        query_list = "\n".join(
            f"- {key}: {val['description']}"
            for key, val in QUERIES.items()
        )
        raw = self._chat(
            PLANNER_PROMPT.format(query_list=query_list),
            question
        )

        # Strip markdown code fences if the model adds them anyway
        raw = raw.strip()
        if raw.startswith("```"):
            raw = raw.split("```")[1]
            if raw.startswith("json"):
                raw = raw[4:]
        raw = raw.strip()

        return json.loads(raw)

    def _execute_query(self, plan: dict) -> list[dict]:
        with self.driver.session() as session:
            if plan.get("query_key") and plan["query_key"] in QUERIES:
                cypher = QUERIES[plan["query_key"]]["cypher"]
                key = plan["query_key"]
            elif plan.get("custom_cypher"):
                cypher = plan["custom_cypher"]
                key = "custom"
            else:
                return []

            params = plan.get("params") or {}
            result = session.run(cypher, **params)
            return [dict(r) for r in result]

    def _explain_results(self, question: str, results: list[dict]) -> str:
        return self._chat(
            EXPLAINER_PROMPT,
            f"Question: {question}\n\nGraph results:\n{json.dumps(results, indent=2)}"
        )

    def ask(self, question: str) -> None:
        console.print(f"\n[bold cyan]Q: {question}[/bold cyan]")

        # Step 1: Plan
        console.print("[dim]Planning query...[/dim]")
        try:
            plan = self._plan_query(question)
        except json.JSONDecodeError as e:
            console.print(f"[red]Could not parse query plan: {e}[/red]")
            return
        console.print(f"[dim]Strategy: {plan.get('reasoning', '')}[/dim]")

        # Step 2: Execute
        results = self._execute_query(plan)
        if not results:
            console.print("[yellow]No results found in graph.[/yellow]")
            return

        # Step 3: Show Cypher used
        used_key = plan.get("query_key") or "custom"
        cypher_shown = (
            QUERIES[used_key]["cypher"]
            if used_key in QUERIES
            else plan.get("custom_cypher", "")
        )
        console.print(Panel(
            Syntax(cypher_shown.strip(), "cypher", theme="monokai", word_wrap=True),
            title=f"[dim]Cypher — {used_key}[/dim]",
            border_style="dim"
        ))
        console.print(f"[dim]Returned {len(results)} records[/dim]")

        # Step 4: Explain
        console.print("[dim]Generating explanation...[/dim]")
        explanation = self._explain_results(question, results)
        console.print(Panel(
            Markdown(explanation),
            title="[bold green]Analysis[/bold green]",
            border_style="green"
        ))

    def close(self):
        self.driver.close()


def main():
    agent = AngularCodeAgent(model="llama3.2")
    console.print(Panel(
        "[bold]Angular CodeGraph AI[/bold] [dim](powered by Ollama — free & local)[/dim]\n"
        "[dim]Ask anything about your Angular codebase.\n"
        "Type [bold]exit[/bold] to quit, [bold]demo[/bold] to run all demo queries.[/dim]",
        border_style="cyan"
    ))

    demo_questions = [
        "What breaks if I change AuthService?",
        "Show me all API endpoints being called",
        "Which services are unused?",
        "Trace the complete auth flow",
        "Which services use which models?",
    ]

    while True:
        try:
            question = console.input("\n[bold cyan]Ask > [/bold cyan]").strip()
            if not question:
                continue
            if question.lower() == "exit":
                break
            if question.lower() == "demo":
                for q in demo_questions:
                    agent.ask(q)
                    console.print("\n" + "─" * 60)
            else:
                agent.ask(question)
        except KeyboardInterrupt:
            break

    agent.close()
    console.print("\n[dim]Goodbye.[/dim]")


if __name__ == "__main__":
    main()
