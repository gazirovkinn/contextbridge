"""Wave 6: `cb join --price-limit`. A deal room's private price question is the owner's own decision: with the option
the runner answers it with exactly that value and never asks the brain; without it the brain answers as before.
The fake room server plays the mediator with the two fixed price questions (rooms/mediator/price.ts). No live calls."""
import io
import json

from cb_rooms_support import runner
from fakebrain import JONAS, MIRA, FakeBrain

from contextbridge.rooms.fake_server import FakeRoomServer
from contextbridge.rooms.runner import EXIT_USAGE, main

NOTE = "Nobody is shown this number: the room only says whether the two sides' ranges overlap."
PRICE_MAX = ("What is the highest total price your owner would accept for this work? Answer with one number and its "
             f"currency, or say unknown. {NOTE}")
PRICE_MIN = ("What is the lowest total price your owner would accept for this work? Answer with one number and its "
             f"currency, or say unknown. {NOTE}")
CONTENT = "Which skills and experience does your owner bring to a team project?"


def test_price_question_answered_from_the_setting_never_by_the_brain(tmp_path):
    seller, buyer = FakeBrain(MIRA["owner"], MIRA["chunks"]), FakeBrain(JONAS["owner"], JONAS["chunks"])
    log = tmp_path / "debug.jsonl"
    with FakeRoomServer() as srv:
        code = srv.create_room(title="Deal", goal="Check a contract", template="open",
                               script={"participant": [CONTENT, PRICE_MIN, PRICE_MAX]})
        a = runner(srv, code, seller, "Mira", "--price-limit", "3.00 SIM-USD", "--debug-log", str(log)).start()
        b = runner(srv, code, buyer, "Jonas").start()
        a.join(), b.join()
        assert (a.rc, b.rc) == (0, 0), a.stderr + b.stderr
        ans = srv.all_answers(code)
    mine = {qid: v for qid, v in ans["Mira"].items()}
    prices = [v for v in mine.values() if (v.get("answer") if isinstance(v, dict) else v) == "3.00 SIM-USD"]
    assert len(prices) == 2, mine                                    # both fixed price questions, the exact value
    assert seller.asked == [CONTENT]                                 # the brain never saw a price question
    assert PRICE_MIN in buyer.asked and PRICE_MAX in buyer.asked     # without the option: the brain answers, as before
    # never printed, never logged; the screen says only that the owner set it
    assert "3.00" not in a.stdout and "3.00" not in a.stderr and "3.00" not in log.read_text("utf-8")
    assert "price limit: set by you" in a.stdout
    assert "owner-only 2 (not passed to your brain)" in a.stdout
    assert json.loads(log.read_text("utf-8").splitlines()[-1])  # the log is still well-formed JSONL


def test_malformed_price_limit_is_refused_at_start():
    for bad in ["7.25", "about 7 USD", "7.250 USD", "7-9 USD", "7.25 credits", "7.25 USD EUR", "USD-EUR 7", ""]:
        err = io.StringIO()
        rc = main(["ABCD-EFGH", "--server", "http://127.0.0.1:9", "--brain", ".", "--name", "Mira",
                   "--price-limit", bad], brain=FakeBrain("m", []), stdout=io.StringIO(), stderr=err)
        assert rc == EXIT_USAGE, bad
        assert "--price-limit takes one number and one currency" in err.getvalue()
        assert (bad or "@@") not in err.getvalue()                   # the value itself is not echoed
