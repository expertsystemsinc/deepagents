---
name: generate
description: Generate documents using Design-Bot's multi-agent pipeline
triggers:
  - generate
  - create document
  - write prd
---

# Generate Document

Use the `design_bot_create_document` MCP tool to generate documents.

## Available document types:
- **PRD** — Product Requirements Document
- **FRD** — Functional Requirements Document
- **DRD** — Design Requirements Document
- **ARCHITECTURE** — Architecture specification
- **API_SPEC** — API specification

## Usage:
Tell me what document to generate and I'll use the Design-Bot pipeline.

Example: "Generate a PRD for an e-commerce platform with user auth and payments"
