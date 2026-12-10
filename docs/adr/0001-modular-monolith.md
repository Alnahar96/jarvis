# ADR 0001 — Modular monolith: FastAPI + SQLite + plain JavaScript

Status: accepted (2026-12-10)

## Context
Single owner, low-performance Windows laptop, must work offline (NFR-02), must be understandable.

## Decision
One Python process (FastAPI on uvicorn, single worker) serving the API and a static HTML/CSS/JS UI.
SQLite in WAL mode with `PRAGMA user_version` migrations, a new connection per unit of work and explicit
`BEGIN IMMEDIATE` transactions for writes. Runtime dependencies: fastapi, uvicorn, pydantic,
pydantic-settings, tzdata. No Docker, Redis, vector DB, LangGraph or build tooling.

## Consequences
+ Fast startup, small memory footprint, one command to run, easy to read.
+ Components (providers, tools, policy) are separate modules and replaceable.
− Single-process assumptions (in-memory rate limiter). Revisit only with measured need (blueprint 07).
