from truckmatch.calls import CallQueue, call_number, is_call_command


def test_only_a_complete_mobile_number_is_accepted():
    for text in ('call 9876543210', 'Call "+91 98765-43210"', 'call 09876543210', 'call 919876543210'):
        assert call_number(text) == "+919876543210"
    for text in ("call 98765", "call 987654321012", "call 1234567890", "call me at 9876543210", "call karo"):
        assert call_number(text) is None
    assert is_call_command("call 98765") and not is_call_command("call karo")


def test_a_request_is_handed_out_once():
    q = CallQueue()
    q.put("+919876543210")
    q.put("+919123456780")
    assert q.take() == "+919123456780"
    assert q.take() is None
