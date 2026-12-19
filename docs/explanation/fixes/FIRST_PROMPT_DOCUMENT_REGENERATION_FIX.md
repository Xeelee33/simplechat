# First-prompt document regeneration fix

Fixed in version: **0.261.062.07** (`application/single_app/config.py`).

## Issue and root cause

When an original response fell outside the model's history, a clarification could appear with a Word quick action that exported the clarification rather than the requested response. The previous recovery path also lacked the first prompt needed to regenerate an answer.

## Changes

SimpleChat offers regeneration from the chat's first prompt or resupply of the source. Regeneration requires an explicit choice, reauthorizes the conversation, carries subsequent user formatting instructions, and checks the recovery context again during publication. The resulting document is identified as a regeneration rather than an exact copy. Missing or unsafe history and original uploaded source material prevent regeneration rather than producing an unsupported answer.

Pasted `SOURCE:` text is rendered directly rather than rewritten by the model. The structured DOCX contract supports explicit font weight and RGB color for title, heading, and body text. The Word quick action is suppressed for source clarifications.

## Validation

Regression coverage is in `functional_tests/test_document_first_prompt_regeneration.py`, `functional_tests/test_generated_document_contract.py`, and `ui_tests/test_chat_inline_export_action_buttons.py`. The document contract, first-prompt recovery, structured-output parity, and route-policy suites pass with the pinned Markdown dependency. Documentation inventory and quality checks also pass.

Previously, a source clarification could be exported as the requested Word document. Now it is kept as a clarification, and first-prompt regeneration occurs only after the user chooses it.
