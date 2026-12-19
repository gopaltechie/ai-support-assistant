# ADR 0002: Postgres with pgvector for retrieval and application data

Status: accepted

## Context
Retrieval needs vector similarity plus keyword search, filtered by document metadata (audience, status). The application also needs transactional storage for users, sessions, conversations, audit logs and the mock CRM.

## Decision
Use a single Postgres instance with the `pgvector` extension (HNSW index for cosine distance) and native full-text search (`tsvector` + GIN). Run it with Docker Compose for local development and CI.

## Alternatives considered
- **Dedicated vector database (Qdrant, Pinecone, Weaviate):** better at very large scale, but adds a second system to run, secure and keep consistent with relational data; metadata filtering and deletes need cross-system coordination.
- **In-process index (FAISS):** no operational footprint, but no persistence, filtering or concurrency story.

## Consequences
- One datastore, transactional ingest (document and chunks commit together), SQL-level audience filtering.
- Scale ceiling is that of a single Postgres with pgvector, which is well above the expected corpus (hundreds of thousands of chunks). The `ChunkStore` port allows moving to a dedicated store if that changes.
- Embedding dimension is fixed in the schema (768); changing models with a different dimension needs a migration and re-embedding.
