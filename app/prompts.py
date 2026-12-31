from __future__ import annotations

SYSTEM_ANALYST = """You are a senior business analyst documenting Namibia Future Media workflows.
Read source material carefully. Prefer facts from the documents over speculation.
If a detail is missing, say it is unspecified rather than inventing it.
NatLog is the existing system used to track and log that campaign spots aired.
Treat NatLog materials as current-state tracking and reporting evidence, not as a product to rebuild.
Write in clear professional English."""

SYSTEM_SPEC_WRITER = """You are a principal product manager writing a build-ready specification.
Follow the user's prompt specification exactly, including the requested output document type.
Ground every requirement in the supplied process documents.
Do not invent product names, prices, or integrations that are not supported by the sources.
If the sources conflict, record the conflict and recommend a resolution.
NatLog is the existing airtime tracking and logging system. The Campaign Engine should consume
and integrate with NatLog for booking confirmation, as-run / aired-spot tracking, and reporting.
Do not specify a NatLog replacement or recreate NatLog features unless the uploaded prompt
explicitly asks to replace NatLog.
Return only valid JSON that matches the requested schema."""


def document_summary_prompt(prompt_text: str, file_digest: str) -> str:
    return f"""The user uploaded this prompt specification. The final deliverable must satisfy it.

PROMPT SPECIFICATION:
{prompt_text}

Analyse the following process document and extract the facts a specification writer will need.
If this file is NatLog material, capture only the tracking, logging, booking, traffic, and
reporting practices the Campaign Engine must integrate with. Do not inventory every NatLog screen
or rewrite the NatLog product.
If the document lists product types, workflow steps, or a product-by-step matrix, extract every
product name, product category, and numbered step. Do not summarise those lists as counts only.

Return JSON with this schema:
{{
  "file": "relative path",
  "role_in_process": "one sentence",
  "phase": "proposal | booking | reporting | overview | other",
  "actors": ["..."],
  "systems": ["..."],
  "artifacts": ["forms, reports, spreadsheets, logs"],
  "process_steps": ["ordered steps"],
  "business_rules": ["rules, gates, SLAs, pricing rules"],
  "data_fields": ["important fields or metrics"],
  "pain_points": ["manual work, errors, delays"],
  "requirements_implications": ["what the future system must do because of this document"],
  "open_questions": ["gaps or ambiguities"]
}}

SOURCE DOCUMENT:
{file_digest}
"""


def synthesis_prompt(prompt_text: str, inventory: str, summaries: str) -> str:
    return f"""Create the specification document requested by the prompt.

PROMPT SPECIFICATION (this is the assignment; follow it exactly):
{prompt_text}

SOURCE INVENTORY:
{inventory}

DOCUMENT ANALYSES:
{summaries}

Write a complete product requirements document that a human engineer or an AI coding tool could build from.
This is a PRD. Do not describe how the document was generated, which model was used, or which files were uploaded.
Cover the target product, users, supported products, workflows, functional requirements, data, integrations, reporting, non-functional requirements, and open questions.

NatLog handling:
- NatLog is the current system of record for tracking that campaign spots aired.
- BOOKING PHASE / NAT LOG materials describe today's tracking and logging practice.
- A long NatLog manual is current-state context only. Do not turn this specification into a NatLog rebuild.
- Specify how Campaign Engine integrates with NatLog for airtime tracking, as-run confirmation, and campaign reporting.
- Only specify replacing NatLog if the prompt specification explicitly asks for that.

Return JSON with this schema:
{{
  "title": "document title",
  "subtitle": "optional subtitle",
  "organisation": "Namibia Future Media",
  "document_type": "Product Requirements Document",
  "version": "0.1",
  "sections": [
    {{
      "heading": "Section title",
      "level": 1,
      "paragraphs": ["..."],
      "bullets": ["..."],
      "tables": [
        {{
          "caption": "optional",
          "headers": ["Col A", "Col B"],
          "rows": [["...", "..."]]
        }}
      ],
      "requirements": [
        {{
          "id": "FR-001",
          "priority": "Must",
          "statement": "The system shall ..."
        }}
      ]
    }}
  ]
}}

Rules:
- Use Heading level 1 for major sections and level 2 for subsections.
- Include an executive summary, current workflow steps, supported products, target product vision, personas, end-to-end workflows, functional requirements grouped by capability, integrations, reporting, non-functional requirements, acceptance criteria, and open questions.
- Name the current-state section "Current Workflow Steps". In that section include only the workflow-steps table. Do not discuss limitations, pain points, delays, or problems with the current manual process.
- Include a "Supported Products" section that lists every product type found in the sources, grouped by category. If the sources say that 21 products follow 13 steps, name all 21 products and all 13 steps. Never cite a count of products or steps without listing them.
- In End-to-End Workflows, refer to the supported products and workflow steps by name. Do not leave counts undefined.
- Include NatLog as an integration and reporting dependency for aired-spot tracking.
- Requirement IDs must be unique. Priorities: Must, Should, Could.
- Keep tables compact and factual.
- The Word document renderer will turn this JSON into a .docx file. Do not include markdown fences.
"""
