# Angular CodeGraph AI

> AI-powered code intelligence for Angular applications using Neo4j graph traversal — no vector embeddings required.

![Stack](https://img.shields.io/badge/Neo4j-5.18-blue) ![Python](https://img.shields.io/badge/Python-3.14-green) ![Ollama](https://img.shields.io/badge/LLM-llama3.2-orange) ![FastAPI](https://img.shields.io/badge/API-FastAPI-teal)

## What it does

Ingests an Angular TypeScript codebase, constructs a knowledge graph in Neo4j, and enables plain-English queries over your architecture.

Ask questions like:
- *"What breaks if I change AuthService?"*
- *"Trace the complete auth flow"*
- *"Which services are unused?"*
- *"Show me all API endpoints being called"*

## Why Neo4j instead of vector embeddings

Code has explicit, typed relationships — `INJECTS`, `CALLS`, `PROTECTED_BY`, `USES_MODEL`. These are graph traversal problems, not similarity search problems. A vector database tells you two services *sound* alike. The knowledge graph tells you exactly what breaks if you change one of them.

## Architecture

Angular TypeScript files
↓
Python AST Parser (regex + tree-sitter)
↓
Neo4j Knowledge Graph (28 nodes, 17 relationship types)
↓
Vectorless RAG (Cypher traversal, no embeddings)
↓
Local LLM via Ollama (llama3.2 — free, runs offline)
↓
FastAPI + Web UI (chat + live graph visualization)

## Stack

| Layer | Technology |
|---|---|
| Graph database | Neo4j 5.18 |
| LLM | Ollama + llama3.2 (local, free) |
| Backend | FastAPI + Python |
| Graph visualization | vis-network |
| Parser | Python + regex |

## Quick start

### Prerequisites
- Docker Desktop
- Python 3.10+
- Ollama

### 1 — Start Neo4j
```bash
docker run --name neo4j-codegraph \
  -p 7474:7474 -p 7687:7687 \
  -e NEO4J_AUTH=neo4j/codegraph123 \
  -d neo4j:5.18
```

### 2 — Start Ollama
```bash
ollama pull llama3.2
ollama serve
```

### 3 — Install Python dependencies
```bash
python3 -m venv venv
source venv/bin/activate
pip install neo4j python-dotenv rich fastapi uvicorn ollama
```

### 4 — Configure environment
```bash
cp .env.example .env
# Edit .env with your paths and credentials
```

### 5 — Parse your Angular app
```bash
python parser/angular_parser.py
```

### 6 — Start the web UI
```bash
venv/bin/python -m uvicorn main:app --reload --port 8000
```

Open **http://localhost:8000**

## Graph schema

**Node types:**
`Component` · `Service` · `Module` · `Guard` · `Model` · `Route` · `RouteConfig` · `Interceptor` · `API`

**Relationship types:**
`INJECTS` · `LAZY_LOADS` · `PROTECTED_BY` · `CALLS_API` · `USES_MODEL`

## Features

| Feature | Description |
|---|---|
| Impact analysis | What breaks if this service changes? |
| Auth flow tracer | End-to-end authentication dependency chain |
| Dead code detection | Services and components nobody references |
| API surface map | All HTTP endpoints and their callers |
| Model usage | Which services depend on which data models |
| Natural language Q&A | Ask anything in plain English |

## Demo

1. Click **Impact analysis** → see what breaks if AuthService changes
2. Click **Auth flow** → trace the full authentication chain
3. Click **Unused services** → find dead code instantly
4. Click **View Cypher** on any answer → inspect the exact graph query
5. Type any freeform question in the chat input

## Technical decisions

**Why graph over vectors?**
Code structure is explicit and typed. Cypher traversal preserves relationship direction and cardinality. Embeddings would lose the very thing that makes code analysis useful.

**Why local LLM?**
Zero cost, zero data leaving the machine. Swap in Claude or GPT-4 by changing one line for production use.

**Why FastAPI?**
Lightweight, async-ready, auto-generates API docs at `/docs`.

## Project structure