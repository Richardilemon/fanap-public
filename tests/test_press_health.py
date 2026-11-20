"""
The press-conference job must fail loudly when it stores nothing.

From 2026-09-11 every Claude call failed ("credit balance is too low"), each
failure was swallowed as a warning, and the job reported success for 11 weeks
with "Total signals stored: 0". Network-free: the Anthropic client is faked.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import services.press_conferences as pc


def _service(create):
    svc = pc.PressConferenceService.__new__(pc.PressConferenceService)
    svc.anthropic = type('A', (), {'messages': type('M', (), {'create': staticmethod(create)})()})()
    return svc


def _ok(**_):
    msg = type('Msg', (), {})()
    msg.content = [type('C', (), {'text': '[]'})()]
    return msg


def _credit_error(**_):
    raise RuntimeError('Your credit balance is too low to access the Anthropic API.')


def test_counts_extraction_calls_and_failures():
    svc = _service(_credit_error)
    svc._extract_with_claude(['a'])
    svc._extract_with_claude(['b'])
    assert (svc.extraction_calls, svc.extraction_failures) == (2, 2)


def test_successful_call_is_not_a_failure():
    svc = _service(_ok)
    svc._extract_with_claude(['a'])
    assert (svc.extraction_calls, svc.extraction_failures) == (1, 0)


def test_empty_texts_do_not_count_as_a_call():
    svc = _service(_credit_error)
    svc._extract_with_claude([])
    assert svc.extraction_calls == 0


def test_every_extraction_failing_is_unhealthy():
    problem = pc.health_problem(total_stored=0, calls=9, failures=9)
    assert problem and 'all 9' in problem


def test_nothing_stored_is_unhealthy_even_without_errors():
    # Sources returned nothing or Claude found nothing: a normal week stores ~100.
    assert pc.health_problem(total_stored=0, calls=0, failures=0)


def test_partial_failure_with_signals_stored_is_healthy():
    assert pc.health_problem(total_stored=40, calls=9, failures=3) is None


def test_normal_run_is_healthy():
    assert pc.health_problem(total_stored=104, calls=9, failures=0) is None
