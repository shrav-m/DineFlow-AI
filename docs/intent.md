# Project Intent

## Purpose

DineFlow AI is an educational restaurant-management application for one fine-dining restaurant. It demonstrates how a conventional, trustworthy application can be extended with AI assistance without delegating authoritative business decisions to a language model.

## Learning objectives

- Practice an AI-native SDLC: requirements, small milestones, tests, tracing, and evaluation.
- Build a simple Python system with FastAPI, Streamlit, and SQLite.
- Learn LangChain, LangGraph, LangFlow, Ollama, and LangSmith through concrete, bounded use cases.
- Learn to distinguish conversational assistance from deterministic business operations.

## Target users

- Restaurant administrator: manages menu, orders, reservations, inventory, payments, analytics, and feedback.
- Restaurant staff: records waiter-assisted and phone orders.
- Customers: browse the menu and place QR-based orders as guests or registered customers.
- Learner/developer: observes agent orchestration, tracing, and evaluation in a contained project.

## Scope

The initial scope is one restaurant, one administrative role, local development, and simulated payments. The agreed six-feature roadmap is intelligent table reservations, AI food recommendations, kitchen management, a multi-agent restaurant assistant, an intelligent admin dashboard, and AI observability/evaluation. Inventory, payments, feedback, and authentication remain supporting concerns rather than replacement roadmap features.

## Constraints

- Python 3.11 with a simple modular application structure.
- SQLite is the initial system of record.
- Prices, totals, validation, inventory changes, and database transactions are deterministic.
- An LLM cannot invent menu items, prices, availability, order records, or payment outcomes.
- A customer or staff member must explicitly confirm an order before it is submitted.
- No microservices, containers, Kubernetes, production payment integration, or vector database in the initial design.
- Secrets remain outside version control.

## Success criteria

- Each planned capability is delivered in small, independently testable increments.
- Core menu and order workflows work correctly without an LLM or network access.
- AI workflows use narrow, deterministic read/write tools and produce traceable outcomes.
- Documentation explains the design decisions and setup well enough for a new learner to follow.
