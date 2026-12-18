# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Stack

Plain HTML/CSS/JavaScript served by the existing Python server.

## Users

The developer working on the Alcovia take-home, who wants to verify the API
tools locally without constructing HTTP requests by hand.

## Product Purpose

Provide a small local browser console for choosing a caller and tool, invoking
the API, inspecting the JSON response, and resetting the synthetic data.

## Operating Context

The console is used locally with the Python service at
`http://127.0.0.1:8502`. The underlying dataset is synthetic. The eight tool
endpoints, `GET /tools`, and `POST /reset` remain the product being tested.

## Capabilities and Constraints

- The console is a developer verification aid, not a user-facing Alcovia app.
- It must use the existing API and request/response format.
- Action tools only record actions locally; they do not contact families or
  coaches.
- No real student data or model integration is in scope.

## Product Principles

- Make each request and response easy to inspect.
- Keep the API's actual behavior visible; do not mock successful results.
- Make reset explicit and distinguish it from ordinary tool calls.
- Keep the console simple enough to explain and use without setup dependencies.

## Evidence on Hand

- `ASSIGNMENT.md` defines the API contract.
- `data/` contains the synthetic dataset and example calls.
- There are no supplied logos, brand assets, or product UI references.
