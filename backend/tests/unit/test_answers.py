from app.services.llm_service import NOT_IN_DOCUMENTS, ChatTurn, build_messages, parse_answer


def test_parse_structured_answer_keeps_only_valid_citations():
    raw = '{"answer": "Leave is 24 days [1] and sick leave 12 days [3][9].", "used_context": true, "citations": [1, 3, 9]}'
    answer = parse_answer(raw, passage_count=3)
    assert answer.citations == [1, 3]
    assert answer.text == "Leave is 24 days [1] and sick leave 12 days [3]."  # [9] does not exist
    assert answer.used_context


def test_parse_refusal_has_no_context_or_citations():
    raw = '{"answer": "' + NOT_IN_DOCUMENTS + '", "used_context": false, "citations": []}'
    answer = parse_answer(raw, passage_count=5)
    assert not answer.used_context and answer.citations == []


def test_parse_plain_text_recovers_citations_from_markers():
    answer = parse_answer("The SLA is 99.9% [2].", passage_count=2)
    assert answer.citations == [2] and answer.used_context


def test_parse_greeting_without_passages():
    answer = parse_answer('{"answer": "Hello! How can I help?", "used_context": false, "citations": []}', 0)
    assert answer.text == "Hello! How can I help?" and not answer.used_context


def test_build_messages_numbers_passages_and_includes_history():
    history = [ChatTurn("user", "What is the Atlas X7?"), ChatTurn("assistant", "A robot arm [1].")]
    messages = build_messages("And its payload?", ["Payload 12 kg", "Reach 1300 mm"], history, "Ops", 8)
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]
    assert "'Ops' workspace (8 documents)" in messages[0]["content"]
    assert "[1] Payload 12 kg" in messages[-1]["content"] and "[2] Reach 1300 mm" in messages[-1]["content"]
    assert messages[-1]["content"].endswith("Question: And its payload?")


def test_build_messages_without_passages_says_so():
    messages = build_messages("Who is the CEO?", [], [], "Ops", 8)
    assert messages[-1]["content"].startswith("No passages were retrieved")
