# test_document_first_prompt_regeneration.py
"""Regression tests for explicit first-prompt document recovery.

Version: 0.261.055
Implemented in: 0.261.055

These tests cover bounded, authorized recovery evidence and requested DOCX formatting.
"""

import hashlib
import json
import logging
import re
import sys
from copy import deepcopy
from io import BytesIO
from pathlib import Path

import pytest
from docx import Document

APP = Path(__file__).resolve().parents[1] / 'application' / 'single_app'
sys.path.insert(0, str(APP))

from functions_document_source_copy import SourceCopyError, validate_document_typography
from functions_document_source_resolution import (
    DocumentSourceCleanupError,
    DocumentSourceUnavailable,
    MAX_REGENERATION_USER_MESSAGES,
    build_document_regeneration_context,
    document_recovery_choice,
    document_source_missing_reply,
    ensure_document_copy_source_unchanged,
)
from test_generated_document_contract import _document_spec, _load_function
from functions_generated_file_exports import (
    build_generated_file_export,
    get_requested_generated_file_formats,
    parse_model_generated_file_response,
)


def _messages():
    texts = [
        'How can I migrate my JavaScript frontend to React?',
        'Export the original answer to Word with a Bookman body.',
        'Make the title white.',
        'Set the title size to 24 pt.',
        'Use Arial for the numbered headings.',
        'Make the title bold.',
        'RECREATE DOCUMENT',
    ]
    return [
        {
            'id': f'user-{index}', 'conversation_id': 'conversation', 'role': 'user',
            'timestamp': f'2026-01-01T00:00:{index:02}Z', 'content': text,
            'metadata': {'thread_info': {'active_thread': True}},
        }
        for index, text in enumerate(texts)
    ]


def test_first_prompt_and_all_formatting_survive_the_history_window():
    context = build_document_regeneration_context(_messages(), 'conversation', 'user-6')
    assert context['first_prompt'] == 'How can I migrate my JavaScript frontend to React?'
    assert context['subsequent_user_messages'] == [message['content'] for message in _messages()[1:-1]]


@pytest.mark.parametrize('change', ['masked', 'attachment', 'external_usage', 'inactive_current', 'wrong_conversation', 'same_timestamp'])
def test_first_prompt_recovery_rejects_unsafe_or_ambiguous_history(change):
    messages = _messages()
    if change == 'masked':
        messages[0]['metadata']['masked'] = True
    elif change == 'attachment':
        messages[0]['metadata']['workspace_search'] = {'selected_document_ids': ['doc']}
    elif change == 'external_usage':
        messages[0]['metadata']['capability_usage'] = {'workspace': {'used': True}}
    elif change == 'inactive_current':
        messages[-1]['metadata']['thread_info']['active_thread'] = False
    elif change == 'wrong_conversation':
        messages[0]['conversation_id'] = 'other'
    else:
        messages[1]['timestamp'] = messages[0]['timestamp']
    with pytest.raises(DocumentSourceUnavailable):
        build_document_regeneration_context(messages, 'conversation', 'user-6')


@pytest.mark.parametrize('text', [
    'RECREATE DOCUMENT', 'Regenerate the response from the first prompt.',
    'Please regenerate the document using the first question.',
])
def test_explicit_first_prompt_recovery_choices(text):
    assert document_recovery_choice(text) == 'recreate'
    assert document_recovery_choice('Do not regenerate the document') is None


def test_pasted_source_keeps_formatting_even_if_the_first_prompt_used_an_upload():
    messages = _messages()
    messages[0]['metadata']['workspace_search'] = {'selected_document_ids': ['old-upload']}
    messages[-1]['content'] = 'SOURCE: Original response text'
    context = build_document_regeneration_context(
        messages, 'conversation', 'user-6', require_original_context=False,
    )
    assert 'first_prompt' not in context
    assert context['subsequent_user_messages'] == [message['content'] for message in messages[1:-1]]
    assert len(context['source_message_digest']) == 64


def test_overlong_recovery_history_is_rejected():
    messages = _messages() * 20
    with pytest.raises(DocumentSourceUnavailable):
        build_document_regeneration_context(messages, 'conversation', 'user-6')


def test_unavailable_response_question_is_recognized():
    response = (
        "Which response should I use as the exact source? I don’t have the original response content "
        'available in this thread, so please paste it or identify it by its heading.'
    )
    assert document_source_missing_reply(response)
    assert not document_source_missing_reply('The migration plan is ready for export.')


def test_regenerated_docx_applies_all_requested_typography():
    formatting = {
        'title_font': 'Arial', 'title_size': 24, 'title_weight': 'bold', 'title_color': 'FFFFFF',
        'heading_font': 'Arial', 'heading_size': 14, 'heading_weight': 'bold', 'heading_color': '',
        'body_font': 'Bookman', 'body_size': 12, 'body_weight': 'normal', 'body_color': '',
        'margin_twips': 0, 'line_spacing': '',
    }
    spec = {
        'format': 'docx', 'title': 'A practical migration to React path',
        'columns': [], 'rows': [], 'row_source': 'model', 'source_action': '',
        'formatting': formatting,
        'blocks': [
            {'type': 'heading', 'text': '1. Assess the existing frontend', 'level': 1, 'items': [], 'columns': [], 'rows': []},
            {'type': 'paragraph', 'text': 'Inventory pages and components.', 'level': 0, 'items': [], 'columns': [], 'rows': []},
        ],
    }
    parsed = parse_model_generated_file_response(json.dumps({'chat_response': 'Ready.', 'files': [spec]}))
    assert parsed is not None
    payload = build_generated_file_export('Create a Word document', 'Ready.', structured_file_spec=spec)
    assert payload is not None
    document = Document(BytesIO(payload['file_content']))
    title, heading, body = document.paragraphs[:3]
    assert title.style.font.name == 'Arial'
    assert title.style.font.size.pt == 24
    assert title.style.font.bold is True
    assert str(title.style.font.color.rgb) == 'FFFFFF'
    assert heading.style.font.name == 'Arial'
    assert heading.style.font.size.pt == 14
    assert heading.style.font.bold is True
    assert body.runs[0].font.name == 'Bookman'
    assert body.runs[0].font.size.pt == 12
    assert body.runs[0].font.bold is False


def test_pasted_source_is_rendered_without_model_rewriting():
    spec = _document_spec('docx', blocks=[{
        'type': 'paragraph', 'text': 'A model paraphrase that must not be exported.',
        'level': 0, 'items': [], 'columns': [], 'rows': [],
    }])
    spec['title'] = 'A practical migration to React path'
    source = 'A practical migration path is:\n\n1. Assess the existing frontend\n2. Choose a migration strategy'
    payload = build_generated_file_export(
        f'SOURCE: {source}', 'Ready.', pending_output_format='docx', structured_file_spec=spec,
    )
    assert payload is not None
    document = Document(BytesIO(payload['file_content']))
    text = '\n'.join(paragraph.text for paragraph in document.paragraphs)
    assert 'A practical migration to React path' in text
    assert 'A practical migration path is:' in text
    assert 'Assess the existing frontend' in text
    assert 'Choose a migration strategy' in text
    assert 'A model paraphrase' not in text
    assert payload['passthrough_reason_code'] == 'supplied_source_copy'


def test_pasted_source_preserves_first_line_indentation():
    spec = _document_spec('docx')
    payload = build_generated_file_export(
        'SOURCE:\n    const example = 1;\n    return example;', 'Ready.',
        pending_output_format='docx', structured_file_spec=spec,
    )
    document = Document(BytesIO(payload['file_content']))
    text = '\n'.join(paragraph.text for paragraph in document.paragraphs)
    assert 'const example = 1;' in text
    assert 'return example;' in text
    assert any(run.font.name == 'Consolas' for paragraph in document.paragraphs for run in paragraph.runs)


def test_pasted_source_escapes_document_title_as_text():
    spec = _document_spec('docx')
    spec['title'] = 'Incident <Brief> & résumé'
    payload = build_generated_file_export(
        'SOURCE: Original content.', 'Ready.', pending_output_format='docx', structured_file_spec=spec,
    )
    document = Document(BytesIO(payload['file_content']))
    assert document.paragraphs[0].text == spec['title']
    assert document.paragraphs[1].text == 'Original content.'


def test_pasted_source_rejects_a_multiline_document_title():
    spec = _document_spec('docx')
    spec['title'] = 'Title\nInjected heading'
    with pytest.raises(SourceCopyError):
        build_generated_file_export(
            'SOURCE: Original content.', 'Ready.', pending_output_format='docx', structured_file_spec=spec,
        )


def test_invalid_font_color_is_rejected():
    formatting = {
        'title_font': '', 'title_size': 0, 'heading_font': '', 'heading_size': 0,
        'body_font': '', 'body_size': 0, 'title_color': 'not-a-color',
    }
    with pytest.raises(SourceCopyError):
        validate_document_typography(formatting)


@pytest.mark.parametrize('nearest_is_original', [False, True])
def test_exact_original_request_does_not_export_a_later_acknowledgement(nearest_is_original):
    first = {
        'id': 'first-answer', 'role': 'assistant', 'conversation_id': 'conversation',
        'timestamp': '2026-01-01T00:00:01Z', 'metadata': {},
    }
    nearest = first if nearest_is_original else {
        **first, 'id': 'format-acknowledgement', 'timestamp': '2026-01-01T00:00:10Z',
    }

    class Container:
        def query_items(self, query, parameters, partition_key):
            assert partition_key == 'conversation'
            return [deepcopy(first)]

    namespace = {
        're': re,
        'cosmos_messages_container': Container(),
        '_load_chat_document_copy_source': lambda *args: nearest,
        '_read_chat_pending_document_copy': lambda *args: None,
        '_chat_has_unverified_document_reference': lambda *args: False,
        'get_requested_generated_file_formats': get_requested_generated_file_formats,
        'document_recovery_choice': document_recovery_choice,
        'DocumentSourceUnavailable': DocumentSourceUnavailable,
        '_unverified_document_reference_notice': lambda: 'Choose a source or regenerate.',
        'log_event': lambda *args, **kwargs: None,
        'logging': logging,
    }
    _load_function(APP / 'route_backend_chats.py', '_original_response_is_nearest_source', namespace)
    guard = _load_function(APP / 'route_backend_chats.py', '_document_recovery_publication_error', namespace)
    spec = _document_spec('docx', row_source='prior_assistant')
    result = guard('Export the exact original response to a Word document.', [spec], 'user', 'conversation', 'current')
    if nearest_is_original:
        assert result is None
    else:
        assert 'No files were published' in result


def test_unavailable_source_creates_recovery_state_and_offers_choices():
    tracking = {}
    namespace = {'document_source_missing_reply': document_source_missing_reply}
    helper = _load_function(APP / 'route_backend_chats.py', '_build_chat_pending_document_copy', namespace)
    result = helper(
        {'file_specs': [], 'pending_copy_source': 'none'}, ['docx'],
        'user', 'conversation', 'user-5', tracking,
        'Which response should I use as the exact source? Please paste it.',
        'Export the exact original response to Word.',
    )
    assert result is None
    assert tracking['recovery'] == {'source_mode': 'unavailable', 'formats': ['docx']}
    assert 'RECREATE DOCUMENT' in tracking['notice']
    assert 'first prompt' in tracking['notice']
    assert 'may differ' in tracking['notice']
    assert 'SOURCE:' in tracking['notice']
    assert 'upload' in tracking['notice']


def test_first_prompt_is_loaded_only_after_explicit_recovery_choice():
    records = _messages()
    reads = []
    authorizations = []
    uploads = []

    class Container:
        def read_item(self, item, partition_key):
            reads.append(('read', item, partition_key))
            return deepcopy(next(message for message in records if message['id'] == item))

        def query_items(self, query, parameters, partition_key):
            role = next(item['value'] for item in parameters if item['name'] == '@role')
            reads.append(('query', partition_key, role))
            assert partition_key == 'conversation'
            return deepcopy(records) if role == 'user' else deepcopy(uploads)

    namespace = {
        'cosmos_messages_container': Container(),
        '_authorize_personal_conversation_access': lambda user, conversation: authorizations.append((user, conversation)),
        'MAX_REGENERATION_USER_MESSAGES': MAX_REGENERATION_USER_MESSAGES,
        'build_document_regeneration_context': build_document_regeneration_context,
        'DocumentSourceUnavailable': DocumentSourceUnavailable,
        'log_event': lambda *args, **kwargs: None,
        'logging': logging,
        're': re,
        'get_requested_generated_file_formats': get_requested_generated_file_formats,
        '_read_chat_pending_document_copy': lambda *args: {'source_mode': 'unavailable', 'formats': ['docx']},
        'document_recovery_choice': document_recovery_choice,
    }
    _load_function(APP / 'route_backend_chats.py', '_is_document_reference_continuation', namespace)
    _load_function(APP / 'route_backend_chats.py', '_is_new_uploaded_document_request', namespace)
    _load_function(APP / 'route_backend_chats.py', '_load_chat_document_regeneration_context', namespace)
    append_hint = _load_function(APP / 'route_backend_chats.py', '_append_chat_document_copy_source_hint', namespace)
    messages = [{'role': 'user', 'content': 'RECREATE DOCUMENT'}]
    context = append_hint(messages, ['docx'], 'user', 'conversation', 'user-6')
    assert authorizations == [('user', 'conversation')]
    assert reads == [
        ('read', 'user-6', 'conversation'), ('query', 'conversation', 'user'), ('query', 'conversation', 'file'),
    ]
    assert context['first_prompt'] == records[0]['content']
    assert json.loads(messages[-2]['content']) == context
    assert 'not a verbatim copy' in messages[-3]['content']
    reads.clear()
    messages = [{'role': 'user', 'content': 'No, thanks.'}]
    result = append_hint(messages, ['docx'], 'user', 'conversation', 'user-6')
    assert result is None
    assert reads == []
    uploads.append({'id': 'original-upload'})
    messages = [{'role': 'user', 'content': 'RECREATE DOCUMENT'}]
    result = append_hint(messages, ['docx'], 'user', 'conversation', 'user-6')
    assert result is None
    assert 'source material is unavailable' in messages[0]['content']
    assert not any(message.get('role') == 'user' and 'first_prompt' in message.get('content', '') for message in messages)


def test_unavailable_source_followup_retains_choices_without_regenerating():
    pending = {'source_mode': 'unavailable', 'formats': ['docx']}
    namespace = {
        're': re,
        'get_requested_generated_file_formats': get_requested_generated_file_formats,
        '_read_chat_pending_document_copy': lambda *args: pending,
        'document_recovery_choice': document_recovery_choice,
    }
    _load_function(APP / 'route_backend_chats.py', '_is_document_reference_continuation', namespace)
    _load_function(APP / 'route_backend_chats.py', '_is_new_uploaded_document_request', namespace)
    formats = _load_function(APP / 'route_backend_chats.py', '_resolve_pending_generated_file_formats', namespace)
    append_hint = _load_function(APP / 'route_backend_chats.py', '_append_chat_document_copy_source_hint', namespace)
    user_question = 'I want the response to the original question about React.'
    assert formats(user_question, 'conversation', 'user') == ['docx']
    messages = [{'role': 'user', 'content': user_question}]
    result = append_hint(messages, ['docx'], 'user', 'conversation', 'current')
    assert result is None
    assert 'Do not create a file' in messages[0]['content']
    assert 'RECREATE DOCUMENT' in messages[0]['content']
    assert formats('What is the weather?', 'conversation', 'user') == []


def test_fresh_uploaded_source_request_does_not_remain_trapped_in_recovery():
    namespace = {
        're': re,
        'get_requested_generated_file_formats': get_requested_generated_file_formats,
        '_read_chat_pending_document_copy': lambda *args: {'source_mode': 'unavailable', 'formats': ['docx']},
        'document_recovery_choice': document_recovery_choice,
    }
    _load_function(APP / 'route_backend_chats.py', '_is_new_uploaded_document_request', namespace)
    guard = _load_function(APP / 'route_backend_chats.py', '_document_recovery_publication_error', namespace)
    result = guard('Create a Word document from the uploaded source document.', [_document_spec()], 'user', 'conversation', 'current')
    assert result is None
    result = guard('Create the original Word document.', [_document_spec()], 'user', 'conversation', 'current')
    assert result is not None


def test_first_prompt_recovery_requires_conversation_authorization():
    reads = []

    class Container:
        def read_item(self, *args, **kwargs):
            reads.append(True)

    def deny(*args):
        raise PermissionError('denied')

    namespace = {
        'cosmos_messages_container': Container(),
        '_authorize_personal_conversation_access': deny,
        'DocumentSourceUnavailable': DocumentSourceUnavailable,
        'log_event': lambda *args, **kwargs: None,
        'logging': logging,
    }
    helper = _load_function(APP / 'route_backend_chats.py', '_load_chat_document_regeneration_context', namespace)
    with pytest.raises(DocumentSourceUnavailable):
        helper('other-user', 'conversation', 'user-6')
    assert reads == []


def test_pasted_source_keeps_its_authorized_message_identity():
    context = {'subsequent_user_messages': [], 'source_message_digest': 'not-the-current-source'}
    created, failures = [], []
    namespace = {
        '_document_recovery_publication_error': lambda *args: None,
        '_resolve_generated_file_guidance_formats': lambda *args: ['docx'],
        'generated_file_specs_match_request': lambda *args: True,
        'get_current_user_id': lambda: 'user',
        'document_recovery_choice': document_recovery_choice,
        '_load_chat_document_regeneration_context': lambda *args, **kwargs: context,
        'ensure_document_copy_source_unchanged': ensure_document_copy_source_unchanged,
        'hashlib': hashlib,
        'maybe_create_generated_file_output': lambda **kwargs: created.append(True),
        'log_event': lambda *args, **kwargs: None,
        'logging': logging,
        'SourceCopyError': SourceCopyError,
        'DocumentSourceUnavailable': DocumentSourceUnavailable,
        'DocumentSourceCleanupError': DocumentSourceCleanupError,
    }
    helper = _load_function(APP / 'route_backend_chats.py', 'maybe_create_generated_file_outputs', namespace)
    outputs = helper(
        'SOURCE: original', 'Ready.', 'conversation', [_document_spec('docx')],
        current_user_message_id='user-6', failure_messages=failures,
        document_recovery_enabled=True, document_regeneration_context=context,
    )
    assert outputs == []
    assert not created
    assert failures


@pytest.mark.parametrize('changed', [False, True])
def test_regeneration_rechecks_first_prompt_before_and_after_publication(changed):
    context = build_document_regeneration_context(_messages(), 'conversation', 'user-6')
    reads, rolled_back, failures = [], [], []

    def load_context(*args, **kwargs):
        reads.append((args, kwargs))
        if changed and len(reads) == 3:
            return {**context, 'first_prompt': 'A different prompt'}
        return deepcopy(context)

    namespace = {
        '_document_recovery_publication_error': lambda *args: None,
        '_resolve_generated_file_guidance_formats': lambda *args: ['docx'],
        'generated_file_specs_match_request': lambda *args: True,
        'get_current_user_id': lambda: 'user',
        '_read_chat_pending_document_copy': lambda *args: {'source_mode': 'unavailable', 'formats': ['docx']},
        'document_recovery_choice': document_recovery_choice,
        '_load_chat_document_regeneration_context': load_context,
        'ensure_document_copy_source_unchanged': ensure_document_copy_source_unchanged,
        'deepcopy': deepcopy,
        'has_generated_file_output': lambda outputs, fmt: any(item['output_format'] == fmt for item in outputs),
        'maybe_create_generated_file_output': lambda **kwargs: {'output_format': 'docx', 'artifact_message_id': 'id'},
        '_rollback_mixed_source_chat_publication': lambda *args: (
            rolled_back.append(args[2]) or {'rollback_failure_count': 0}
        ),
        'log_event': lambda *args, **kwargs: None,
        'logging': logging,
        'SourceCopyError': SourceCopyError,
        'DocumentSourceUnavailable': DocumentSourceUnavailable,
        'DocumentSourceCleanupError': DocumentSourceCleanupError,
    }
    helper = _load_function(APP / 'route_backend_chats.py', 'maybe_create_generated_file_outputs', namespace)
    outputs = helper(
        'RECREATE DOCUMENT', 'Ready.', 'conversation', [_document_spec('docx')],
        current_user_message_id='user-6', failure_messages=failures,
        document_recovery_enabled=True, document_regeneration_context=context,
    )
    assert len(reads) == 3
    if changed:
        assert outputs == []
        assert rolled_back
        assert failures
    else:
        assert len(outputs) == 1
        assert not rolled_back
        assert not failures
