import os
import json
import re
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel
from neo4j import GraphDatabase
from dotenv import load_dotenv
import ollama

load_dotenv()

app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

driver = GraphDatabase.driver(
    os.getenv("NEO4J_URI"),
    auth=(os.getenv("NEO4J_USER"), os.getenv("NEO4J_PASSWORD"))
)

QUERIES = {
    "impact_analysis": {
        "label": "Impact analysis",
        "cypher": """
            MATCH (target) WHERE target.name = $name
            MATCH (target)<-[r*1..5]-(dependent)
            RETURN DISTINCT dependent.name AS name,
                labels(dependent)[0] AS type,
                dependent.filePath AS path
            ORDER BY type
        """
    },
    "api_calls": {
        "label": "API calls",
        "cypher": """
            MATCH (caller)-[:CALLS_API]->(api:API)
            RETURN caller.name AS caller,
                api.name AS endpoint,
                api.method AS method
            ORDER BY caller
        """
    },
    "unused_services": {
        "label": "Unused services",
        "cypher": """
            MATCH (s:Service)
            WHERE NOT (s)<-[:INJECTS]-()
            RETURN s.name AS name, s.filePath AS path
        """
    },
    "auth_flow": {
        "label": "Auth flow",
        "cypher": """
            MATCH (g:Guard)-[:INJECTS]->(s:Service)
            MATCH (s)-[:INJECTS]->(dep)
            RETURN g.name AS guard, s.name AS service,
                dep.name AS depends_on,
                labels(dep)[0] AS dep_type
            ORDER BY guard, service
        """
    },
    "model_usage": {
        "label": "Model usage",
        "cypher": """
            MATCH (s)-[:USES_MODEL]->(m:Model)
            RETURN s.name AS service, m.name AS model,
                labels(s)[0] AS service_type
            ORDER BY service
        """
    },
    "all_relationships": {
        "label": "All relationships",
        "cypher": """
            MATCH (a)-[r]->(b)
            RETURN a.name AS from, type(r) AS relationship, b.name AS to
            ORDER BY relationship
        """
    },
    "module_overview": {
        "label": "Module overview",
        "cypher": """
            MATCH (r:RouteConfig)-[:LAZY_LOADS]->(m:Module)
            RETURN r.name AS route_config, collect(m.name) AS modules
        """
    },
    "interceptor_chain": {
        "label": "Interceptor chain",
        "cypher": """
            MATCH (i:Interceptor)-[:INJECTS]->(dep)
            RETURN i.name AS interceptor,
                dep.name AS injects,
                labels(dep)[0] AS type
        """
    },
}

PLANNER_PROMPT = """You are an Angular codebase analyst. Pick the best query for the user question.

Available queries:
{query_list}

Respond with ONLY a JSON object. No markdown. No extra text.
Format:
{{"query_key": "query_name_here", "params": {{}}, "reasoning": "one short sentence"}}

If question mentions a specific name add it: {{"params": {{"name": "AuthService"}}}}
query_key must be exactly one of the listed names."""

EXPLAINER_PROMPT = """You are a senior Angular architect. Explain graph query results in markdown.
1. Direct answer (1-2 sentences)
2. Key findings as bullet points using actual names from data
3. One actionable recommendation
Be specific and concise."""


def extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        candidate = match.group(0)
        candidate = candidate.replace("\u201c", '"').replace("\u201d", '"')
        return json.loads(candidate)
    raise ValueError("No JSON found")


def chat(system: str, user: str) -> str:
    response = ollama.chat(
        model="llama3.2",
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user}
        ]
    )
    return response["message"]["content"].strip()


def get_full_graph():
    with driver.session() as session:
        nodes_result = session.run("""
            MATCH (n)
            RETURN id(n) AS id, n.name AS name,
                labels(n)[0] AS type, n.filePath AS path
        """)
        nodes = [dict(r) for r in nodes_result]
        edges_result = session.run("""
            MATCH (a)-[r]->(b)
            RETURN id(a) AS from, id(b) AS to, type(r) AS label
        """)
        edges = [dict(r) for r in edges_result]
    return {"nodes": nodes, "edges": edges}


class QuestionRequest(BaseModel):
    question: str


@app.get("/api/graph")
def graph():
    return get_full_graph()


@app.get("/api/queries")
def list_queries():
    return [{"key": k, "label": v["label"]} for k, v in QUERIES.items()]


@app.post("/api/ask")
def ask(req: QuestionRequest):
    question = req.question
    query_list = "\n".join(f"- {k}: {v['label']}" for k, v in QUERIES.items())
    try:
        raw = chat(PLANNER_PROMPT.format(query_list=query_list), question)
        plan = extract_json(raw)
    except Exception as e:
        return {"error": f"Planning failed: {e}"}

    key = plan.get("query_key", "")
    params = plan.get("params") or {}

    if key not in QUERIES:
        return {"error": f"Unknown query key: {key}"}

    cypher = QUERIES[key]["cypher"]
    with driver.session() as session:
        result = session.run(cypher, **params)
        records = [dict(r) for r in result]

    if not records:
        return {
            "question": question,
            "query_key": key,
            "cypher": cypher.strip(),
            "records": [],
            "explanation": "No results found in the graph for this query.",
            "highlighted_nodes": []
        }

    explanation = chat(
        EXPLAINER_PROMPT,
        f"Question: {question}\n\nResults:\n{json.dumps(records, indent=2)}"
    )

    highlighted = list({
        r.get("name") or r.get("from") or r.get("caller") or
        r.get("service") or r.get("guard") or r.get("interceptor") or ""
        for r in records
    } - {""})

    return {
        "question": question,
        "query_key": key,
        "cypher": cypher.strip(),
        "records": records,
        "explanation": explanation,
        "highlighted_nodes": highlighted
    }


@app.get("/")
def root():
    return FileResponse("static/index.html")


app.mount("/static", StaticFiles(directory="static"), name="static")
