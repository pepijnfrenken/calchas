---
name: port-provider
description: Port one provider adapter from a named legacy script while preserving endpoint, parameters, and typed failures.
---
Read the named legacy script and AGENTS.md.
Preserve endpoints, query parameters, headers, and response field names.
Never copy silent except fallbacks or empty defaults.
Return typed SourceResult records that record source name, URL, fetched_at, status, and payload.
Add a fixture-based test for the adapter using an injected fake HTTP client.
Report the ported fields and any endpoint that could not be verified.
