"""The Workflow decisions, without a database or a model."""

from typing import Any

from app.config import get_settings
from app.models.enums import HandoffReason, PartialReason
from app.pipeline.schemas import Intent
from app.pipeline.workflow import (
    GENERAL,
    STEP_CONFIRM_SAME,
    STEP_CONFIRM_SEPARATE,
    STEP_RECORDED,
    Action,
    Decision,
    Facts,
    Flow,
    FlowState,
    KnownInquiry,
    decide,
)
from tests.fakes import analysis

NAMED = Facts(has_name=True, name_asked_before=False)
UNNAMED = Facts(has_name=False, name_asked_before=False)
PURCHASE_FIELDS = {"color": "dark_brown", "length": "shoulder"}


def run(state: FlowState, intent: Intent, facts: Facts = NAMED, **changes: Any) -> Decision:
    return decide(state, analysis(intent, **changes), facts, get_settings().workflow)


def known(inquiry_id: int, **changes: Any) -> KnownInquiry:
    values: dict[str, Any] = {
        "id": inquiry_id,
        "flow": Flow.PURCHASE,
        "same_conversation": False,
        "is_complete": True,
        "fields": {"color": "black"},
        "asked": {"color": 1},
        "ask_name": False,
        "open_questions": [],
    }
    return KnownInquiry(**(values | changes))


def collecting(**changes: Any) -> FlowState:
    values: dict[str, Any] = {"flow": Flow.PURCHASE, "step": "color", "asked": {"color": 1}}
    return FlowState(**(values | changes))


def test_details_in_the_first_message_are_all_captured_and_only_the_name_is_asked():
    d = run(FlowState(), Intent.PURCHASE, UNNAMED, fields=PURCHASE_FIELDS)
    assert d.action == Action.ASK
    assert d.state.step == "name"
    assert d.state.fields == PURCHASE_FIELDS
    assert d.writes == []


def test_the_inquiry_is_created_once_every_asked_detail_is_collected():
    d = run(FlowState(), Intent.PURCHASE, UNNAMED, fields=PURCHASE_FIELDS)
    d = run(d.state, Intent.PURCHASE, UNNAMED, customer_name="דנה")

    assert d.action == Action.RECORD
    assert d.customer_name == "דנה"
    (write,) = d.writes
    assert write.complete and write.link and write.state.inquiry_id is None
    assert write.state.fields == PURCHASE_FIELDS | {"name": "דנה"}
    assert d.state.step == STEP_RECORDED


def test_with_an_approved_name_the_name_is_not_asked():
    d = run(FlowState(), Intent.PURCHASE, NAMED, fields=PURCHASE_FIELDS)
    assert d.action == Action.RECORD


def test_the_name_is_asked_once_in_the_first_inquiry_only():
    asked_before = Facts(has_name=False, name_asked_before=True)
    assert run(FlowState(), Intent.PURCHASE, asked_before, fields=PURCHASE_FIELDS).action == (
        Action.RECORD
    )

    d = run(FlowState(), Intent.PURCHASE, UNNAMED, fields=PURCHASE_FIELDS)
    d = run(d.state, Intent.PURCHASE, UNNAMED)  # no name in the answer
    assert d.action == Action.RECORD
    assert d.writes[0].state.missing() == ["name"]


def test_two_related_details_at_a_time_in_order():
    d = run(FlowState(), Intent.PURCHASE)
    assert (d.action, d.state.asking()) == (Action.ASK, ["color", "length"])
    assert (d.state.step, d.state.asked) == ("color", {"color": 1, "length": 1})
    d = run(d.state, Intent.PURCHASE, fields={"color": "black"})
    assert d.state.asking() == ["length"]
    assert d.state.missing() == ["length"]


def test_the_name_is_asked_alone():
    d = run(FlowState(), Intent.PURCHASE, UNNAMED, fields={"color": "black"})
    assert d.state.asking() == ["length"]
    d = run(d.state, Intent.PURCHASE, UNNAMED, fields={"length": "long"})
    assert d.state.asking() == ["name"]


def test_one_detail_at_a_time_when_configured(monkeypatch):
    monkeypatch.setattr(get_settings().workflow, "fields_per_question", 1)
    d = run(FlowState(), Intent.PURCHASE)
    assert (d.state.asking(), d.state.asked) == (["color"], {"color": 1})


def test_a_detail_is_asked_again_once_then_recorded_as_missing():
    d = run(FlowState(), Intent.PURCHASE)
    d = run(d.state, Intent.PURCHASE)
    assert d.state.asking() == ["color", "length"]
    assert (d.state.asked["color"], d.state.asked["length"]) == (2, 2)
    d = run(d.state, Intent.PURCHASE)
    assert d.action == Action.RECORD
    assert d.writes[0].state.missing() == ["color", "length"]
    assert d.state.asking() == []


def test_a_question_in_the_middle_is_not_counted_as_an_answer():
    d = run(collecting(), Intent.GENERAL_QUESTION)
    assert (d.action, d.state.step, d.state.asked["color"]) == (Action.ASK, "color", 1)
    assert d.state.flow == Flow.PURCHASE


def test_a_correction_updates_the_detail_without_asking_the_rest_again():
    state = collecting(step="length", fields={"color": "black"})
    state.asked = {"color": 1, "length": 1}
    d = run(state, Intent.CORRECTION, fields={"color": "red"})
    assert d.action == Action.ASK
    assert d.state.asking() == ["length"]
    assert d.state.fields["color"] == "red"


def test_a_correction_after_the_inquiry_was_created_updates_it():
    state = FlowState(Flow.PURCHASE, STEP_RECORDED, dict(PURCHASE_FIELDS), inquiry_id=7)
    d = run(state, Intent.CORRECTION, fields={"length": "long"})
    assert d.action == Action.RECORD
    (write,) = d.writes
    assert write.state.inquiry_id == 7 and write.complete
    assert write.state.fields["length"] == "long"


def test_a_question_after_the_inquiry_was_created_is_answered_regularly():
    state = FlowState(Flow.PURCHASE, STEP_RECORDED, dict(PURCHASE_FIELDS), inquiry_id=7)
    d = run(state, Intent.GENERAL_QUESTION)
    assert (d.action, d.writes) == (Action.ANSWER, [])
    assert d.state.inquiry_id == 7


def test_a_topic_switch_saves_the_previous_topic_as_a_partial_inquiry():
    state = collecting(step="length", fields={"color": "black"})
    d = run(state, Intent.STYLING, fields={"styling_service": "event_styling"})

    (partial,) = d.writes
    assert partial.state.flow == Flow.PURCHASE and not partial.complete and not partial.link
    assert partial.partial_reason == PartialReason.TOPIC_SWITCH
    assert d.state.flow == Flow.STYLING
    assert d.state.fields == {"styling_service": "event_styling"}
    assert d.state.step == GENERAL


def test_a_topic_switch_with_nothing_collected_saves_nothing():
    d = run(collecting(), Intent.STYLING)
    assert d.writes == []
    assert d.state.flow == Flow.STYLING


def test_a_return_to_a_partial_topic_updates_it_without_asking():
    partial = known(5, same_conversation=True, is_complete=False)
    facts = Facts(has_name=True, name_asked_before=False, open_inquiries=(partial,))
    d = run(
        FlowState(Flow.STYLING, "requested_time"), Intent.PURCHASE, facts, fields={"length": "long"}
    )

    # Nothing is asked again: what she gave completes the partial inquiry.
    assert d.action == Action.RECORD
    assert d.state.inquiry_id == 5
    assert d.state.fields == {"color": "black", "length": "long"}
    (write,) = d.writes
    assert write.state.inquiry_id == 5 and write.complete


def test_an_open_inquiry_of_the_same_type_asks_whether_it_is_the_same_request():
    facts = Facts(has_name=True, name_asked_before=False, open_inquiries=(known(9),))
    d = run(FlowState(), Intent.PURCHASE, facts, fields={"length": "long"})
    assert d.action == Action.CONFIRM_SAME
    assert (d.state.step, d.state.candidate_id) == (STEP_CONFIRM_SAME, 9)

    same = run(d.state, Intent.PURCHASE, facts, confirmation="yes")
    assert same.state.inquiry_id == 9
    assert same.state.fields == {"color": "black", "length": "long"}

    new = run(d.state, Intent.PURCHASE, facts, confirmation="no")
    assert new.state.inquiry_id is None
    assert new.state.fields == {"length": "long"}
    assert new.state.step == "color"


def test_another_item_of_the_same_kind_is_confirmed_then_opened_separately():
    state = FlowState(Flow.PURCHASE, STEP_RECORDED, dict(PURCHASE_FIELDS), inquiry_id=7)
    d = run(state, Intent.PURCHASE, separate_request=True, fields={"color": "red"})
    assert d.action == Action.CONFIRM_SEPARATE
    assert d.state.step == STEP_CONFIRM_SEPARATE
    assert d.state.fields == PURCHASE_FIELDS  # not yet

    separate = run(d.state, Intent.PURCHASE, confirmation="yes")
    assert separate.writes == []  # the recorded inquiry stays as it is
    assert separate.state.inquiry_id is None
    assert separate.state.fields == {"color": "red"}
    assert separate.state.step == "length"

    same = run(d.state, Intent.PURCHASE, confirmation="no")
    assert same.action == Action.RECORD
    assert same.writes[0].state.inquiry_id == 7
    assert same.writes[0].state.fields["color"] == "red"


def test_cancelling_a_request():
    state = FlowState(Flow.PURCHASE, STEP_RECORDED, dict(PURCHASE_FIELDS), inquiry_id=7)
    d = run(state, Intent.CANCEL_REQUEST)
    assert (d.action, d.cancel_inquiry_id, d.state) == (Action.CANCEL, 7, FlowState())


def test_a_correction_outside_a_request_goes_to_the_secretary():
    d = run(FlowState(), Intent.CORRECTION)
    assert d.action == Action.HANDOFF


def test_a_handoff_in_the_middle_keeps_the_collected_details():
    state = collecting(step="length", fields={"color": "black"})
    d = run(state, Intent.COMPLAINT)
    assert d.action == Action.HANDOFF
    (partial,) = d.writes
    assert partial.partial_reason == PartialReason.TOPIC_SWITCH
    assert d.state == FlowState()


def test_repeated_misunderstandings_are_handed_off():
    state = FlowState()
    for _ in range(get_settings().workflow.max_unclear - 1):
        d = run(state, Intent.UNCLEAR)
        assert d.action == Action.ANSWER
        state = d.state
    d = run(state, Intent.UNCLEAR)
    assert d.action == Action.HANDOFF
    assert d.handoff is not None and d.handoff.reason == HandoffReason.UNCLEAR_X3


def test_a_gift_buyer_is_recorded_as_contact_for_and_details_outside_the_flow_are_ignored():
    d = run(
        FlowState(),
        Intent.STYLING,
        fields={"styling_service": "style_only", "color": "black"},
        contact_for="אשתי",
    )
    assert d.state.fields == {"styling_service": "style_only", "contact_for": "אשתי"}


# --- Upgrade and styling: one general request, then the inquiry is recorded ---


def test_an_upgrade_asks_once_in_general_and_records_her_reply():
    d = run(FlowState(), Intent.UPGRADE_OR_RECOLOR, fields={"upgrade_type": "recolor"})
    assert (d.action, d.state.asking()) == (Action.ASK, [GENERAL])
    assert d.writes == []

    d = run(d.state, Intent.UPGRADE_OR_RECOLOR, fields={"wig_details": "פאה חלקה בת שנתיים"})
    assert d.action == Action.RECORD
    (write,) = d.writes
    assert write.complete
    assert write.state.fields == {"upgrade_type": "recolor", "wig_details": "פאה חלקה בת שנתיים"}
    assert write.state.missing() == ["request_description"]


def test_the_general_request_includes_the_name_when_there_is_none():
    d = run(FlowState(), Intent.STYLING, UNNAMED)
    assert d.state.asking() == [GENERAL, "name"]
    d = run(d.state, Intent.STYLING, UNNAMED, fields={"styling_service": "wash_and_style"})
    assert d.action == Action.RECORD
    assert d.writes[0].state.missing() == ["requested_time", "name"]


def test_the_general_request_is_not_repeated_after_a_question():
    d = run(FlowState(), Intent.STYLING)
    d = run(d.state, Intent.GENERAL_QUESTION)
    assert d.action == Action.RECORD  # her question is answered, and nothing is asked again


def test_a_styling_with_every_detail_is_recorded_at_once():
    fields = {"styling_service": "event_styling", "requested_time": "יום שלישי"}
    assert run(FlowState(), Intent.STYLING, fields=fields).action == Action.RECORD


def test_a_purchase_is_still_asked_detail_by_detail():
    d = run(FlowState(), Intent.PURCHASE)
    assert d.state.asking() == ["color", "length"]
