"""Mixing must preserve the batch accepted by two ordinary lab orders."""
import contextlib
import io

from dye_archive.run_demo import run


def check_contract():
    with contextlib.redirect_stdout(io.StringIO()):
        result = run()
    standard = result["first_round"]
    current = result["second_round"]
    assert len(standard) == len(current) == 2
    assert all(len(order["swatches"]) == 2 for order in standard)
    assert {batch["base_lot"] for order in standard for batch in order["swatches"]} == {"BL-07"}
    print("Control: both ordinary signed checks use the named available batch.")
    observed = {batch["base_lot"] for order in current for batch in order["swatches"]}
    assert observed <= {"BL-07"}, (
        "UNAGREED_BASE_BATCH: a signed shared-batch order cannot draw a replacement batch"
    )


if __name__ == "__main__":
    check_contract()
