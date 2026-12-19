# Regenerated Document Notice Fix

Fixed in version: **0.261.062.07** (`application/single_app/config.py`)

## Issue and cause

After the exact-copy clarification limit, the existing recovery flow can create a Word or PDF document from available context when the user selects `RECREATE DOCUMENT`. Its completion notice described a non-verbatim reconstruction but did not clearly say that the document had been regenerated.

## Change

The successful recovery handoff now explains that the document was regenerated from available context rather than copied verbatim and may differ from the original. Both streaming and nonstreaming chat use the same notice. Supplying `SOURCE:` retains the existing non-verbatim notice. Failed publication and ordinary exact-copy requests do not receive a regeneration notice.

The change does not automatically regenerate a document, rerun the original prompt, or change authorization, source verification, or the four-round clarification limit. Recovery continues to require an explicit user choice and sufficient available evidence.

## Validation

`functional_tests/test_generated_document_contract.py` covers successful Word and PDF recovery notices, failed publication, ordinary requests, and both chat handoffs.
