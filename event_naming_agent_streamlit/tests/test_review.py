from unittest import TestCase
from unittest.mock import patch

import pandas as pd

from src.review import REVIEW_PROMPT, generate_reviewed_result
from src.prompts import build_risk_revision_prompt


DRAFT = {"events": [{
    "requirement_id": "1", "event_name": "credits_application_view",
    "product": "credits", "screen": "application", "action": "view",
    "trigger": "Пользователь увидел экран после загрузки.", "check": "OK",
}]}
PASS = dict(coverage=25, naming=25, triggers=20, duplicates=10, risks=10,
            blockers=[], feedback=[])
FAIL = dict(PASS, coverage=24, feedback=["Уточнить сценарий 1"])


class ReviewWorkflowTests(TestCase):
    def run_workflow(self, responses, *, prompt="БТ", product=None):
        with patch("src.openrouter_client.call_openrouter", side_effect=responses) as call:
            result, reviews = generate_reviewed_result(
                api_key="test", model="writer", review_model="judge", prompt=prompt,
                catalog=pd.DataFrame({"Event name": []}), on_stage=lambda _: None, product=product,
            )
        return result, reviews, call.call_args_list

    def test_revision_and_exact_threshold(self):
        result, reviews, calls = self.run_workflow([DRAFT, FAIL, DRAFT, PASS])
        self.assertIsNotNone(result)
        self.assertEqual([r.score for r in reviews], [89, 90])
        self.assertEqual(calls[1].kwargs["model"], "judge")
        self.assertEqual(calls[1].kwargs["system_prompt"], REVIEW_PROMPT)
        self.assertIn("Уточнить сценарий 1", calls[2].kwargs["user_prompt"])

    def test_critical_defect_blocks_download_after_three_attempts(self):
        result, reviews, calls = self.run_workflow(
            [DRAFT, dict(PASS, blockers=["Критический дефект"])] * 3
        )
        self.assertIsNone(result)
        self.assertEqual(len(reviews), 3)
        self.assertEqual(len(calls), 6)

    def test_revision_decision_reaches_writer_and_judge_and_updates_event(self):
        decision = "После успешного сохранения формы"
        prompt = build_risk_revision_prompt("БТ", DRAFT["events"], [
            {"requirement_id": "1", "question": "Когда отправлять?", "decision": decision},
        ])
        wrong = {"events": [dict(DRAFT["events"][0], product="cards")]}
        revised = {"events": [dict(DRAFT["events"][0], trigger=decision)]}
        result, _, calls = self.run_workflow([wrong, revised, PASS], prompt=prompt, product="credits")
        self.assertEqual([call.kwargs["model"] for call in calls], ["writer", "writer", "judge"])
        self.assertTrue(all(decision in call.kwargs["user_prompt"] for call in calls))
        self.assertEqual(result.events[0].trigger, decision)
