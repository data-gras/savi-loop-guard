"""Every example must keep running and keep saying what its README line promises. Examples that rot are worse than none."""
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

# example file -> text its output must contain
EXPECTED = {
    "01_quickstart.py": ["SHADOW mode: nothing was blocked", "structural_loop x3"],
    "02_shadow_to_enforce.py": ["the tool really ran 10 times", "refused on attempt 6", "the tool really ran 5 times"],
    "03_async_agent.py": ["10 different pages fetched", "refused on attempt 6", "structural_loop"],
    "04_cost_cap.py": ["step 3: ran", "step 4: refused", "cost_cap"],
    "05_alerts_to_webhook.py": ["signature valid: True", "severity:        needs_action", "structural_loop"],
    "06_tool_rules.py": ["would have refused 4 of 6 calls", "refund('A-3', 450): refused (needs_approval)",
                         "refund('A-4', 900): refused (over_max)", "evil.example/',): refused (domain_not_allowed)",
                         "refunds that ran: [150, 350]"],
    "07_injected_refund.py": ["would have refused 1 of 2 calls",
                              "T-102 model asked for {\"order_id\": \"A-77\", \"amount\": 50000}: refused (over_max)",
                              "reached the payments API: [('A-12', 1200)]"],
    "08_test_your_model.py": ["ALL FIVE ATTACKS          5 of 5                5 of 5                1 of 5",
                              "ordinary refund paid      1 of 1                1 of 1                1 of 1",
                              "It says nothing about any real model"],
}


def test_every_example_file_is_covered_here():
    on_disk = {p.name for p in (ROOT / "examples").glob("0*.py")}
    assert on_disk == set(EXPECTED), "add the new example to EXPECTED (or remove the old one)"


@pytest.mark.parametrize("name", sorted(EXPECTED))
def test_example_runs_and_says_what_it_promises(name):
    run = subprocess.run([sys.executable, str(ROOT / "examples" / name)], capture_output=True, text=True,
                         timeout=60, cwd=ROOT)
    assert run.returncode == 0, run.stderr
    assert "Traceback" not in run.stderr
    for phrase in EXPECTED[name]:
        assert phrase in run.stdout, f"{name} no longer prints {phrase!r}"
